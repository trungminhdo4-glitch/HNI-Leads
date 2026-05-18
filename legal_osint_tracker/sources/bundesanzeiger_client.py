"""
Bundesanzeiger: Level 1 ``deutschland`` → Level 2 Playwright (crawler) → Level 3 HTTP-GET.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, date, datetime
from typing import Any, Optional
from urllib.parse import quote_plus

import requests
from bs4 import BeautifulSoup

from legal_osint_tracker.models.entities import AnnouncementRecord

logger = logging.getLogger(__name__)

BA_HTTP_TIMEOUT_SEC = 30
BA_PLAYWRIGHT_TIMEOUT_MS = 30000

_BA_CAPTCHA_KEYWORDS: tuple[str, ...] = (
    "captcha",
    "recaptcha",
    "g-recaptcha",
    "hcaptcha",
    "cloudflare",
    "cf-challenge",
    "access denied",
    "bot-detection",
    "are you a robot",
    "verify you are human",
    "sicherheitsabfrage",
)

FALLBACK_SELECTORS: tuple[str, ...] = (
    ".result_container",
    ".publikation_container",
    "table.result_table td.text",
    "div.entry",
    "div.publication",
)


def extract_betrag(volltext: str) -> Optional[float]:
    """
    Extrahiert den höchsten gefundenen EUR-Betrag aus Fließtext (deutsche Schreibweise).
    Muster u. a. „2.500.000,00 EUR“, „EUR 2.500.000“.
    """
    if not volltext:
        return None
    pattern = re.compile(
        r"(?P<a>\d{1,3}(?:\.\d{3})*(?:,\d{2})?)\s*EUR"
        r"|EUR\s*(?P<b>\d{1,3}(?:\.\d{3})*(?:,\d{2})?|\d{1,3}(?:\.\d{3})*)",
        re.IGNORECASE,
    )
    amounts: list[float] = []
    for m in pattern.finditer(volltext):
        raw = (m.group("a") or m.group("b") or "").strip()
        val = _parse_de_amount(raw)
        if val is not None:
            amounts.append(val)
    return max(amounts) if amounts else None


def _parse_de_amount(raw: str) -> Optional[float]:
    s = (raw or "").strip().replace("\xa0", " ")
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def _snippet(text: Optional[str], limit: int = 500) -> Optional[str]:
    if not text:
        return None
    t = text.strip()
    if len(t) <= limit:
        return t
    return t[:limit]


class BundesanzeigerClient:
    """
    Level 1: PyPI ``deutschland``. Level 2: Playwright ``BundesanzeigerCrawler.search_by_company``.
    Level 3: statischer HTTP-Fallback (oft leer bei AJAX).
    """

    def __init__(self, *, page_limit: int = 1) -> None:
        self._page_limit = page_limit

    def get_reports(self, firmenname: str) -> list[AnnouncementRecord]:
        base_url = (
            "https://www.bundesanzeiger.de/pub/de/suche?"
            f"fulltext={quote_plus(firmenname)}"
        )
        now = datetime.now(UTC)
        out: list[AnnouncementRecord] = []

        try:
            from deutschland.bundesanzeiger import Bundesanzeiger

            ba = Bundesanzeiger()
            raw: dict[str, Any] = ba.get_reports(
                firmenname, page_limit=self._page_limit
            )

            for report_id, payload in raw.items():
                if not isinstance(payload, dict):
                    continue
                report_text = payload.get("report") or ""
                title = str(payload.get("name") or "")
                company = str(payload.get("company") or firmenname)
                blob = f"{title}\n{report_text}"

                kat = self._classify_by_keywords(blob)
                betrag = extract_betrag(report_text)
                betrag_roh = None

                dt_raw = payload.get("date")
                pub: Optional[date] = None
                if hasattr(dt_raw, "date"):
                    pub = dt_raw.date()  # type: ignore[union-attr]
                elif isinstance(dt_raw, date):
                    pub = dt_raw

                snip = _snippet(report_text, 500)

                out.append(
                    AnnouncementRecord(
                        firmen_id=str(report_id),
                        firmenname=company,
                        publikationsdatum=pub,
                        kategorie=kat,
                        betrag_eur=betrag,
                        betrag_roh=betrag_roh,
                        volltext_snippet=snip,
                        quelle_url=base_url,
                        abfrage_timestamp=now,
                    )
                )

        except ImportError:
            logger.error(
                "deutschland-Package fehlt. Installieren: pip install deutschland\n"
                "Fallback: Playwright-Crawler wird versucht."
            )
        except (AttributeError, KeyError, TypeError) as exc:
            logger.warning(
                "BundesanzeigerClient: deutschland-API fehlgeschlagen "
                "für '%s' (wahrscheinlich DOM-Änderung): %s",
                firmenname,
                exc,
            )
        except Exception as exc:
            logger.error(
                "BundesanzeigerClient: unerwarteter Fehler für '%s': %s",
                firmenname,
                exc,
            )

        if not out:
            pw_texts = self._fetch_via_playwright(firmenname)
            out = self._texts_to_announcement_records(
                pw_texts, firmenname, base_url, now, "pw"
            )
        if not out:
            http_texts = self._fetch_via_http(firmenname)
            out = self._texts_to_announcement_records(
                http_texts, firmenname, base_url, now, "http-fallback"
            )
        if not out:
            logger.warning(
                "BundesanzeigerClient: keine Meldungen für '%s' (alle Quellen leer).",
                firmenname,
            )
        return out

    def _detect_captcha(self, html: str | None) -> bool:
        """True wenn die Antwort auf ein CAPTCHA / Bot-Protection hindeutet."""
        if not html:
            return False
        low = html.lower()
        return any(kw in low for kw in _BA_CAPTCHA_KEYWORDS)

    def _fetch_via_playwright(self, company_name: str) -> list[str]:
        """
        Level 2: Playwright-Crawler für die gerenderte BA-Suche (JavaScript).
        Gibt Rohtext-Snippets zurück (kein festes API — siehe ``BundesanzeigerCrawler.search_by_company``).
        """
        try:
            from legal_osint_tracker.crawlers.bundesanzeiger import (
                BundesanzeigerCrawler,
            )
            from legal_osint_tracker.config.config_loader import get_settings

            s = get_settings()
            ba = (s.get("sources") or {}).get("bundesanzeiger") or {}
            sc = s.get("scraping") or {}
            delay = float(
                ba.get("request_delay_seconds", sc.get("default_delay_seconds", 3.0))
            )
            retries = int(ba.get("max_retries", sc.get("max_retries", 3)))
            headless = bool(ba.get("playwright_headless", True))
            raw_solve = ba.get("solve_captcha", True)
            if isinstance(raw_solve, bool):
                do_captcha = raw_solve
            else:
                do_captcha = str(raw_solve).lower() in ("1", "true", "yes", "on")
            wmodel = (ba.get("whisper_model") or "small").strip() or "small"
            crawler = BundesanzeigerCrawler(
                delay_seconds=delay,
                max_retries=retries,
                headless=headless,
                solve_captcha=do_captcha,
                whisper_model=wmodel,
            )
            n = max(5, int(self._page_limit) * 5)
            texts = crawler.search_by_company(company_name, max_results=min(n, 25))
            for t in texts:
                if self._detect_captcha(t):
                    logger.warning(
                        "BA CAPTCHA/Bot-Protection in Playwright-Fetch erkannt — ueberspringe %s.",
                        company_name,
                    )
                    return []
            return texts
        except Exception as exc:
            msg = str(exc).lower()
            if any(
                kw in msg for kw in ("captcha", "timeout", "recaptcha", "cloudflare")
            ):
                logger.warning(
                    "BA Playwright-Fallback: CAPTCHA/Timeout bei '%s' — ueberspringe.",
                    company_name,
                )
            else:
                logger.warning("BA Playwright-Fallback fehlgeschlagen: %s", exc)
            return []

    def _fetch_via_http(self, company_name: str) -> list[str]:
        """Level 3: Direkter HTTP-Request (statisch, oft ohne AJAX-Inhalt)."""
        url = (
            "https://www.bundesanzeiger.de/pub/de/suchergebnis"
            f"?fulltext={quote_plus(company_name)}&kategorie=&zeitraum="
        )
        session = requests.Session()
        session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "de-DE,de;q=0.9",
                "Accept": "text/html,application/xhtml+xml",
            }
        )
        try:
            resp = session.get(url, timeout=BA_HTTP_TIMEOUT_SEC)
            resp.raise_for_status()
            if self._detect_captcha(resp.text):
                logger.warning(
                    "BA HTTP-Fallback: CAPTCHA/Bot-Protection bei '%s' — ueberspringe.",
                    company_name,
                )
                return []
            soup = BeautifulSoup(resp.text, "html.parser")
            return self._extract_texts(soup)
        except Exception as exc:
            logger.warning("BA HTTP-Fallback fehlgeschlagen: %s", exc)
            return []

    def _extract_texts(self, soup: BeautifulSoup) -> list[str]:
        for selector in FALLBACK_SELECTORS:
            elements = soup.select(selector)
            if elements:
                return [
                    e.get_text(separator=" ", strip=True)
                    for e in elements
                    if e.get_text(strip=True)
                ]
        return []

    def _texts_to_announcement_records(
        self,
        texts: list[str],
        firmenname: str,
        base_url: str,
        now: datetime,
        id_prefix: str,
    ) -> list[AnnouncementRecord]:
        out: list[AnnouncementRecord] = []
        today = date.today()
        for i, t in enumerate(texts):
            kat = self._classify_by_keywords(t)
            betrag = extract_betrag(t)
            out.append(
                AnnouncementRecord(
                    firmen_id=f"{id_prefix}-{i}",
                    firmenname=firmenname,
                    publikationsdatum=today,
                    kategorie=kat,
                    betrag_eur=betrag,
                    betrag_roh=None,
                    volltext_snippet=_snippet(t, 500),
                    quelle_url=base_url,
                    abfrage_timestamp=now,
                )
            )
        return out

    def _classify_by_keywords(self, volltext: str) -> str:
        """
        Gibt zurück: Kapitalerhöhung, Gesellschafterwechsel, Liquidation,
        Jahresabschluss, oder Sonstige.
        """
        t = (volltext or "").lower()
        kap = ("kapitalerhöhung", "stammkapital erhöht", "kapitalerhöhun")
        if any(k in t for k in kap):
            return "Kapitalerhöhung"
        gew = ("gesellschafterwechsel", "geschäftsanteile", "abtretung")
        if any(k in t for k in gew):
            return "Gesellschafterwechsel"
        liq = ("liquidation", "auflösung", "abwicklung")
        if any(k in t for k in liq):
            return "Liquidation"
        ja = ("jahresabschluss", "konzernabschluss", "lagebericht")
        if any(k in t for k in ja):
            return "Jahresabschluss"
        return "Sonstige"
