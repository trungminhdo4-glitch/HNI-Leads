"""
DDG Category Discovery Crawler — Branchenbasierte Impressum-Suche.
Durchsucht DuckDuckGo nach Impressum-Seiten in einer Branche+Region.
Extrahiert Firmenname, Telefon, E-Mail direkt aus dem Impressum.
100x-Hebel: Findet Unternehmen die NICHT im Handelsregister auftauchen.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Optional

import requests
from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict, Field

from legal_osint_tracker.sources.http_retry import with_retry

logger = logging.getLogger(__name__)

_TIMEOUT_SEC = 20
_REQUEST_DELAY_SEC = 4.0
_MAX_RESULTS_PER_CATEGORY = 30

_DDG_SEARCH_URL = "https://html.duckduckgo.com/html/"
_DDG_DELAY = 5.0

_PHONE_RE = re.compile(
    r"(?:(?:Tel|Telefon|Fon|Phone|Rufnummer)[\.:\s]*)([+\d][\d\s\-/()]{6,25})",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
_COMPANY_RE = re.compile(
    r"(?:Betreiber|Diensteanbieter|Anbieter|Verantwortlich|Herausgeber)[:\s]*\n?\s*([^\n<]+(?:GmbH|AG|KG|GbR|e\.K\.|UG|OHG|PartG|GbR)[^\n<]*)",
    re.IGNORECASE,
)
_NAME_RE = re.compile(
    r"(?:Geschäftsführer|Geschäftsführerin|Inhaber|Inhaberin|Vertretungsberechtigt)[:\s]*\n?\s*([A-ZÄÖÜ][a-zäöüß\s\-]+(?:\s+[A-ZÄÖÜ][a-zäöüß\s\-]+){1,3})",
    re.IGNORECASE,
)


_BLOCKED_DOMAINS = (
    "facebook.com",
    "twitter.com",
    "x.com",
    "instagram.com",
    "linkedin.com",
    "youtube.com",
    "wikipedia.org",
    "wikimedia.org",
    "handelsregister.de",
    "gelbeseiten.de",
    "dastelefonbuch.de",
    "firmenwissen.de",
    "creditreform.de",
    "companyhouse.de",
    "dnb.com",
    "northdata.de",
)


CATEGORIES_BERLIN = [
    "Immobilienmakler Berlin",
    "Immobilienverwaltung Berlin",
    "Immobilien Projektentwicklung Berlin",
    "Immobilienfonds Berlin",
    "Immobilien Investment Berlin",
    "Immobilien Holding Berlin",
    "Bauträger Berlin",
    "Grundstücksentwicklung Berlin",
    "Immobilien Consulting Berlin",
    "Immobilien Asset Management Berlin",
    "Gewerbeimmobilien Berlin",
    "Immobilien Management Berlin",
    "Immobilien Portfolio Berlin",
    "Immobilien Treuhand Berlin",
    "Immobilien GmbH Berlin",
]


class DiscoveredCompany(BaseModel):
    model_config = ConfigDict(frozen=False)

    firmenname: str = ""
    telefon: str = ""
    email: str = ""
    website: str = ""
    impressum_url: str = ""
    ansprechpartner: str = ""
    ansprechpartner_hash: str = ""
    category: str = ""
    source_url: str = ""
    found_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class DDGCategoryDiscovery:
    """Findet Impressum-Seiten via DDG-Branchensuche und extrahiert Kontaktdaten."""

    def __init__(self) -> None:
        self._session: Optional[requests.Session] = None

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update(
                {
                    "User-Agent": "Mozilla/5.0 (compatible; LegalOSINT-Discovery/1.0)",
                    "Accept": "text/html",
                    "Accept-Language": "de-DE,de;q=0.9",
                }
            )
        return self._session

    @with_retry(max_attempts=2, base_delay_s=3.0, max_delay_s=30.0)
    def discover_categories(
        self,
        categories: list[str] | None = None,
        max_per_category: int = _MAX_RESULTS_PER_CATEGORY,
    ) -> list[DiscoveredCompany]:
        """
        Durchsucht DDG nach Impressum-Seiten fuer jede Kategorie.
        Extrahiert Kontaktdaten direkt.
        """
        cats = categories or CATEGORIES_BERLIN
        all_companies: list[DiscoveredCompany] = []
        seen_urls: set[str] = set()

        for category in cats:
            logger.info("DDG-Discovery: Suche '%s'...", category)
            query = f"Impressum {category}"
            urls = self._ddg_search_urls(query, max_results=max_per_category)

            for url in urls:
                if url in seen_urls:
                    continue
                if any(b in url.lower() for b in _BLOCKED_DOMAINS):
                    continue
                seen_urls.add(url)

                company = self._scrape_impressum(url, category)
                if company and (company.telefon or company.email):
                    all_companies.append(company)
                    logger.info(
                        "DDG-Discovery: %s | Tel=%s | Email=%s",
                        company.firmenname or url[:50],
                        company.telefon[:20] if company.telefon else "-",
                        company.email[:25] if company.email else "-",
                    )

            time.sleep(_REQUEST_DELAY_SEC)

        logger.info(
            "DDG-Discovery: %d Unternehmen mit Kontaktdaten aus %d Kategorien gefunden.",
            len(all_companies),
            len(cats),
        )
        return all_companies

    def _ddg_search_urls(self, query: str, max_results: int = 30) -> list[str]:
        """DDG HTML-Suche: Extrahiert Website-URLs aus Suchresultaten."""
        urls: list[str] = []
        try:
            encoded = urllib.parse.quote(query)
            resp = self.session.get(
                f"{_DDG_SEARCH_URL}?q={encoded}",
                timeout=_TIMEOUT_SEC,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.warning("DDG-Suche fehlgeschlagen: %s", exc)
            return urls

        soup = BeautifulSoup(resp.text, "html.parser")
        for a in soup.select("a.result__a, a.result__url, a[class*=result]"):
            href = a.get("href", "")
            if not href:
                continue
            # DDG redirects: extract real URL from uddg parameter
            target = self._resolve_ddg_url(href)
            if target and target.startswith("https://") and target not in urls:
                urls.append(target)

        # Fallback: any external link
        if not urls:
            for a in soup.find_all("a", href=True):
                target = self._resolve_ddg_url(a["href"])
                if target and target.startswith("https://") and target not in urls:
                    urls.append(target)

        return urls[:max_results]

    @staticmethod
    def _resolve_ddg_url(href: str) -> str:
        """Extrahiert echte URL aus DDG-Weiterleitungs-Link."""
        if not href:
            return ""
        h = href.strip()
        if h.startswith("//"):
            h = "https:" + h
        if h.startswith("/l/?kh=-1&uddg="):
            import urllib.parse as _up

            parsed = _up.urlparse(h)
            qs = _up.parse_qs(parsed.query)
            for key in ("uddg", "u"):
                if key in qs:
                    return _up.unquote(qs[key][0])
        if h.startswith("https://") and "duckduckgo.com" not in h:
            return h
        return ""

    def _scrape_impressum(self, url: str, category: str) -> Optional[DiscoveredCompany]:
        """Scraped eine Website nach Impressum-Daten."""
        base = url.rstrip("/")

        for impressum_path in (
            "/impressum",
            "/imprint",
            "/kontakt",
            "/rechtliches",
            "/legal",
            "/de/impressum",
        ):
            try:
                target = (
                    f"{base}{impressum_path}"
                    if not base.endswith(impressum_path)
                    else base
                )
                resp = self.session.get(target, timeout=_TIMEOUT_SEC)
                if resp.status_code != 200:
                    continue

                text = resp.text
                soup = BeautifulSoup(text, "html.parser")

                # Clean: remove script/style
                for tag in soup(
                    ["script", "style", "noscript", "nav", "footer", "header"]
                ):
                    tag.decompose()
                clean = soup.get_text("\n", strip=True)

                # Extract phone
                telefon = ""
                phone_match = _PHONE_RE.search(clean)
                if phone_match:
                    raw = phone_match.group(1).strip()
                    if len(raw) >= 7:
                        telefon = raw

                # Extract email
                email = ""
                email_match = _EMAIL_RE.search(clean)
                if email_match:
                    email = email_match.group(0).strip().lower()
                    if any(
                        skip in email
                        for skip in ("example", "test@", "noreply", "no-reply")
                    ):
                        email = ""

                # Extract company name
                firmenname = ""
                company_match = _COMPANY_RE.search(clean)
                if company_match:
                    firmenname = company_match.group(1).strip()[:120]

                # Extract GF name
                ansprechpartner = ""
                name_match = _NAME_RE.search(clean)
                if name_match:
                    ansprechpartner = name_match.group(1).strip()[:60]

                # Hash personal fields
                ansprechpartner_hash = ""
                if ansprechpartner:
                    ansprechpartner_hash = hashlib.sha256(
                        ansprechpartner.encode("utf-8")
                    ).hexdigest()

                if not firmenname:
                    # Try to get name from page title or first h1
                    title = soup.title.string if soup.title else ""
                    h1 = soup.find("h1")
                    h1_text = h1.get_text().strip() if h1 else ""
                    firmenname = (h1_text or title)[:120]

                if firmenname and (telefon or email):
                    return DiscoveredCompany(
                        firmenname=firmenname,
                        telefon=telefon,
                        email=email,
                        website=base,
                        impressum_url=target,
                        ansprechpartner=ansprechpartner,
                        ansprechpartner_hash=ansprechpartner_hash,
                        category=category,
                        source_url=target,
                    )
            except Exception:
                continue

        return None
