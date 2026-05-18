"""
Impressum-/Kontaktdaten per HTTP + Regex (ohne Playwright).

optional: DuckDuckGo HTML-Suche für Firmen ohne bekannte Website.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from typing import Optional
from urllib.parse import parse_qs, quote_plus, unquote, urljoin, urlparse

import phonenumbers
import requests
from bs4 import BeautifulSoup
from phonenumbers import PhoneNumberFormat

from legal_osint_tracker.models.entities import ImpressumData

logger = logging.getLogger(__name__)


def hash_personal_field(value: str) -> str | None:
    """SHA-256-Hex für personenbezogene Freitextfelder vor Persistenz (siehe PRIVACY.md)."""
    v = (value or "").strip()
    if not v:
        return None
    return hashlib.sha256(v.encode("utf-8")).hexdigest()


def impressum_for_persistence(imp: ImpressumData) -> ImpressumData:
    """Setzt ``ansprechpartner`` auf None und füllt ``ansprechpartner_hash`` für DB/Kùzu."""
    raw = (imp.ansprechpartner or "").strip()
    if not raw:
        return imp.model_copy(update={"ansprechpartner": None})
    h = hash_personal_field(raw)
    return imp.model_copy(update={"ansprechpartner": None, "ansprechpartner_hash": h})


PHONE_PATTERNS: list[str] = [
    r"\+49[\s\-]?[\d\s\-]{8,}",
    r"0[\d]{2,4}[\s\/\-]*[\d\s\/\-]{4,}",
    r"Tel\.?:?\s*[\+\d][\d\s\-\/]{7,}",
    r"Telefon:?\s*[\+\d][\d\s\-\/]{7,}",
    r"Fon:?\s*[\+\d][\d\s\-\/]{7,}",
]


def extract_phone_robust(html: str) -> Optional[str]:
    """Extrahiert und normalisiert eine Telefonnummer aus HTML (phonenumbers, Region DE)."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text("\n", strip=True)
    fallback: Optional[str] = None
    for pat in PHONE_PATTERNS:
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            raw = m.group(0).strip()
            if len(raw) < 6:
                continue
            cleaned = re.sub(r"\s+", " ", raw).strip()
            try:
                n = phonenumbers.parse(cleaned, "DE")
                if phonenumbers.is_possible_number(n):
                    return phonenumbers.format_number(
                        n, PhoneNumberFormat.INTERNATIONAL
                    )
            except Exception:
                pass
            digits = re.sub(r"[^\d+]", "", cleaned)
            if len(digits) >= 8:
                fallback = cleaned[:45]
    return fallback


REQUEST_TIMEOUT_SEC = 30
REQUEST_PAUSE_SEC = 1.0
MAX_IMPRESSUM_PATH_TRIES = 3

_CAPTCHA_KEYWORDS: tuple[str, ...] = (
    "captcha",
    "recaptcha",
    "g-recaptcha",
    "hcaptcha",
    "bot-detection",
    "verify you are human",
    "verify that you are human",
    "are you a robot",
    "please prove you are human",
    "bitte bestätigen sie",
    "sicherheitsabfrage",
    "cloudflare",
    "cf-challenge",
    "cf-please-wait",
    "ddos-guard",
    "access denied",
    "blocked",
)

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; HNI-Leads-Research/1.0)",
    "Accept-Language": "de-DE,de;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

_BLOCKED_HOST_SUBSTRINGS = (
    "facebook.com",
    "twitter.com",
    "x.com",
    "instagram.com",
    "linkedin.com",
    "tiktok.com",
    "youtube.com",
    "wikipedia.org",
    "wikimedia.org",
    "handelsregister.de",
)


class ImpressumScraper:
    IMPRESSUM_PATHS = [
        "/impressum",
        "/imprint",
        "/kontakt",
        "/about/legal",
        "/rechtliches",
        "/legal",
        "/de/impressum",
        "/unternehmen/impressum",
    ]

    TELEFON_PATTERNS = [
        r"(?:Tel\.?|Telefon|Phone|Fon)\s*:?\s*([+\d\s\-/()\[\]]{7,25})",
        r"(\+49[\d\s\-/()]{5,20})",
        r"(0\d{2,5}[\s/\-]\d{3,}[\d\s\-]*)",
    ]

    EMAIL_PATTERN = r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}"

    GF_KEYWORDS = [
        "Geschäftsführer",
        "Geschäftsführerin",
        "Inhaber",
        "Inhaberin",
        "Vertreten durch",
        "Vertretungsberechtigter",
        "CEO",
        "Managing Director",
    ]

    def __init__(self) -> None:
        self._session = requests.Session()
        self._session.headers.update(DEFAULT_HEADERS)

    def _sleep(self) -> None:
        time.sleep(REQUEST_PAUSE_SEC)

    def _get(self, url: str) -> tuple[Optional[requests.Response], Optional[str]]:
        if not url.startswith("https://"):
            return None, "Kein https-URL"
        try:
            self._sleep()
            r = self._session.get(
                url, timeout=REQUEST_TIMEOUT_SEC, allow_redirects=True
            )
            return r, None
        except requests.Timeout:
            return None, "Timeout"
        except requests.RequestException as e:
            logger.debug("Request-Fehler %s: %s", url, e)
            return None, str(e)[:200]

    def _normalize_website(self, website: Optional[str]) -> Optional[str]:
        if not website or not str(website).strip():
            return None
        w = str(website).strip()
        if w.startswith("//"):
            w = "https:" + w
        if not re.match(r"^https?://", w, re.I):
            w = "https://" + w
        if not w.startswith("https://"):
            return None
        return w.rstrip("/")

    def _blocked_url(self, url: str) -> bool:
        low = url.lower()
        return any(b in low for b in _BLOCKED_HOST_SUBSTRINGS)

    def _resolve_ddg_href(self, href: str) -> Optional[str]:
        if not href:
            return None
        h = href.strip()
        if h.startswith("//"):
            h = "https:" + h
        if h.startswith("/"):
            h = urljoin("https://html.duckduckgo.com/", h)
        if not h.startswith("http"):
            return None
        pu = urlparse(h)
        if "duckduckgo.com" in pu.netloc:
            qs = parse_qs(pu.query)
            for key in ("uddg", "u"):
                if key in qs:
                    tgt = unquote(qs[key][0])
                    if tgt.startswith("https://"):
                        return tgt
                    if tgt.startswith("http://"):
                        return tgt.replace("http://", "https://", 1)
            return None
        return h if h.startswith("https://") else None

    def _pick_email(self, text: str) -> Optional[str]:
        emails = re.findall(self.EMAIL_PATTERN, text, flags=re.IGNORECASE)
        if not emails:
            return None
        generic = {"info@", "kontakt@", "noreply@", "no-reply@"}
        preferred = [
            e for e in emails if not any(e.lower().startswith(g) for g in generic)
        ]
        pool = preferred if preferred else emails
        return pool[0].strip()

    def _normalize_phone_digits(self, raw: str) -> str:
        return re.sub(r"\D", "", raw)

    def _pick_telefon(self, text: str) -> Optional[str]:
        for pat in self.TELEFON_PATTERNS:
            m = re.search(pat, text, flags=re.IGNORECASE)
            if not m:
                continue
            chunk = m.group(1).strip()
            digits = self._normalize_phone_digits(chunk)
            if 7 <= len(digits) <= 20:
                return re.sub(r"\s+", " ", chunk).strip()[:40]
        return None

    def _ansprechpartner(self, text: str) -> Optional[str]:
        lines = [ln.strip() for ln in text.replace("\r", "").split("\n") if ln.strip()]
        blob = "\n".join(lines)
        for kw in self.GF_KEYWORDS:
            if kw not in blob:
                continue
            for i, ln in enumerate(lines):
                if kw not in ln:
                    continue
                if ":" in ln:
                    rest = ln.split(":", 1)[1].strip()
                    if len(rest) >= 3 and not rest.lower().startswith("http"):
                        return rest[:300]
                if i + 1 < len(lines):
                    nxt = lines[i + 1].strip()
                    if len(nxt) >= 3:
                        return nxt[:300]
        return None

    def _extract_fields(
        self, html: str, page_url: str
    ) -> tuple[Optional[str], Optional[str], Optional[str]]:
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        text = soup.get_text("\n", strip=True)
        tel = extract_phone_robust(html) or self._pick_telefon(text)
        mail = self._pick_email(text)
        ap = self._ansprechpartner(text)
        return tel, mail, ap

    def _discover_base_from_ddg(
        self, firmenname: str
    ) -> tuple[Optional[str], Optional[str]]:
        q = quote_plus(f"{firmenname} Impressum")
        url = f"https://html.duckduckgo.com/html/?q={q}"
        r, err = self._get(url)
        if err or r is None:
            return None, err or "DDG keine Antwort"
        if r.status_code != 200:
            return None, f"DDG HTTP {r.status_code}"
        soup = BeautifulSoup(r.text, "html.parser")
        candidates: list[str] = []
        for a in soup.select("a.result__a"):
            raw = a.get("href") or ""
            resolved = self._resolve_ddg_href(raw) or raw
            if resolved:
                candidates.append(resolved)
        if not candidates:
            for a in soup.find_all("a", href=True):
                candidates.append(a["href"])
        for href in candidates:
            resolved = self._resolve_ddg_href(href) if href else None
            target = resolved or href
            if target.startswith("http://"):
                target = "https://" + target[7:]
            if not target or not target.startswith("https://"):
                continue
            if self._blocked_url(target):
                continue
            parsed = urlparse(target)
            root = f"{parsed.scheme}://{parsed.netloc}"
            return root, None
        return None, "DDG: kein geeigneter Link"

    def _try_impressum_paths(
        self, base: str
    ) -> tuple[Optional[str], Optional[str], Optional[str]]:
        """Bis zu MAX_IMPRESSUM_PATH_TRIES Pfade; Rückgabe (url, html | None, fehler_suffix | None)."""
        tries = 0
        last_err = None
        for path in self.IMPRESSUM_PATHS:
            if tries >= MAX_IMPRESSUM_PATH_TRIES:
                break
            tries += 1
            candidate = urljoin(base.rstrip("/") + "/", path.lstrip("/"))
            if not candidate.startswith("https://"):
                last_err = "Pfad kein https"
                continue
            resp, err = self._get(candidate)
            if err:
                last_err = err
                continue
            if resp is None:
                continue
            if resp.status_code != 200:
                last_err = f"HTTP {resp.status_code}"
                continue
            ctype = resp.headers.get("Content-Type", "")
            if "html" not in ctype.lower() and "text" not in ctype.lower():
                last_err = "Kein HTML"
                continue
            return candidate, resp.text, None
        return None, None, last_err or "Kein Impressum unter den probierten Pfaden"

    def _detect_captcha(self, html: str | None) -> bool:
        """True wenn die HTML-Antwort auf ein CAPTCHA / Bot-Protection hindeutet."""
        if not html:
            return False
        low = html.lower()
        return any(kw in low for kw in _CAPTCHA_KEYWORDS)

    def find_and_scrape(
        self, firmenname: str, website: Optional[str] = None
    ) -> ImpressumData:
        name = (firmenname or "").strip() or "Unbekannt"
        base_err: Optional[str] = None
        site = self._normalize_website(website)

        if site:
            chosen_base = site
            impressum_seed = site
        else:
            chosen_base, base_err = self._discover_base_from_ddg(name)
            impressum_seed = chosen_base
            if not chosen_base:
                return ImpressumData(
                    firmenname=name,
                    scrape_erfolgreich=False,
                    fehler=base_err or "Keine Website gefunden",
                )

        impressum_url, html, path_err = self._try_impressum_paths(chosen_base)
        if not html or not impressum_url:
            return ImpressumData(
                firmenname=name,
                website=impressum_seed,
                scrape_erfolgreich=False,
                fehler=path_err or base_err or "Impressum nicht erreichbar",
            )

        if self._detect_captcha(html):
            logger.warning(
                "CAPTCHA/Bot-Protection erkannt bei %s (%s) — Telefon auf UNRESOLVED.",
                name,
                impressum_url,
            )
            return ImpressumData(
                firmenname=name,
                website=impressum_seed,
                impressum_url=impressum_url,
                telefon="UNRESOLVED",
                email=None,
                ansprechpartner=None,
                scrape_erfolgreich=False,
                fehler="CAPTCHA/Bot-Protection — Telefon nicht extrahierbar.",
            )

        tel, mail, ap = self._extract_fields(html, impressum_url)
        if not tel:
            logger.warning(
                "Impressum-Scraper: Kein Telefon in %s für %s — Spalte bleibt leer.",
                impressum_url,
                name,
            )
        return ImpressumData(
            firmenname=name,
            website=impressum_seed,
            impressum_url=impressum_url,
            telefon=tel,
            email=mail,
            ansprechpartner=ap,
            scrape_erfolgreich=True,
            fehler=None,
        )


# ---------------------------------------------------------------------------
# Telefon-Fallback: Gelbe Seiten, Das Telefonbuch, Firmenwissen
# ---------------------------------------------------------------------------
_FALLBACK_SOURCES = (
    (
        "gelbeseiten",
        "https://www.gelbeseiten.de/Suche/{query}",
        "https://www.gelbeseiten.de",
    ),
    (
        "dastelefonbuch",
        "https://www.dastelefonbuch.de/Suche/{query}",
        "https://www.dastelefonbuch.de",
    ),
    (
        "firmenwissen",
        "https://www.firmenwissen.de/az/firmeneintrag/search.html?searchterm={query}",
        "https://www.firmenwissen.de",
    ),
)

_FALLBACK_TIMEOUT = 20
_FALLBACK_DELAY = 3.0
_fallback_session: Optional[requests.Session] = None


def fallback_telefon(firmenname: str, sitz: str = "") -> str:
    """Durchsucht Gelbe Seiten / Telefonbuch / Firmenwissen nach Telefonnummer.
    Gibt erste gefundene gueltige deutsche Nummer zurueck, sonst ''.
    """
    global _fallback_session
    import urllib.parse

    query = urllib.parse.quote_plus(f"{firmenname} {sitz}".strip())
    if not query:
        return ""
    if _fallback_session is None:
        _fallback_session = requests.Session()
        _fallback_session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (compatible; HNI-PhoneBackfill/1.0)",
                "Accept-Language": "de-DE,de;q=0.9",
                "Accept": "text/html,application/xhtml+xml",
            }
        )

    for source_name, url_tpl, _referer in _FALLBACK_SOURCES:
        try:
            url = url_tpl.format(query=query)
            resp = _fallback_session.get(
                url, timeout=_FALLBACK_TIMEOUT, allow_redirects=True
            )
            if resp.status_code != 200:
                continue
            phone = extract_phone_robust(resp.text)
            if phone:
                logger.info(
                    "Telefon-Fallback [%s]: %s gefunden fuer %s",
                    source_name,
                    phone,
                    firmenname,
                )
                return phone
        except Exception:
            logger.debug(
                "Telefon-Fallback [%s] fehlgeschlagen fuer %s", source_name, firmenname
            )
        time.sleep(_FALLBACK_DELAY)
    return ""
