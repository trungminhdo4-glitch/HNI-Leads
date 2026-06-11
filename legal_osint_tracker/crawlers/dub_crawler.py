from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from legal_osint_tracker.crawlers.base_scraper import BaseScraper
from legal_osint_tracker.crawlers.bundesanzeiger import parse_german_number
from legal_osint_tracker.models.entities import MAListingRecord

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[2]


class DUBCrawler(BaseScraper):
    """Scraped M&A-Listings von DUB.de als Kaufintent-Signal."""

    DUB_URL = "https://www.dub.de/unternehmen-kaufen/"
    DUB_BERLIN_URL = "https://www.dub.de/unternehmensnachfolge/unternehmensnachfolge-berlin/"
    NEXXT_URL = "https://www.nexxt-change.org/"

    def __init__(
        self,
        delay_seconds: float = 3.0,
        max_retries: int = 3,
        headless: bool = True,
        *,
        debug_dub: bool | None = None,
        artifacts_dir: Path | None = None,
    ):
        super().__init__(delay_seconds=delay_seconds, max_retries=max_retries, timeout_seconds=35)
        self.headless = headless
        if debug_dub is None:
            self.debug_dub = os.environ.get("DEBUG_DUB") == "1"
        else:
            self.debug_dub = bool(debug_dub)
        self._artifacts_dir = artifacts_dir if artifacts_dir is not None else (_REPO_ROOT / "artifacts")

    def _load_dynamic_html(self, url: str, wait_selectors: list[str]) -> str:
        with sync_playwright() as p:
            browser = self.launch_browser(p, headless=self.headless)
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=90000)
            try:
                page.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass
            html = page.content()
            is_dom_ready = any(page.locator(sel).count() > 0 for sel in wait_selectors)
            if not is_dom_ready:
                for sel in wait_selectors:
                    try:
                        page.wait_for_selector(sel, timeout=20000)
                        is_dom_ready = True
                        break
                    except Exception:
                        continue
                html = page.content()
            browser.close()
        if not is_dom_ready:
            logger.warning("DUB DOM nicht erkannt (CSR/Schutz) - fallback wird genutzt.")
        return html

    def _dump_dub_debug(self) -> None:
        """Schreibt HTML + Screenshot je DUB-URL (nur bei debug_dub)."""
        self._artifacts_dir.mkdir(parents=True, exist_ok=True)
        wait_selectors = ["article", ".listing-item", ".search-result", ".offer-item"]
        with sync_playwright() as p:
            browser = self.launch_browser(p, headless=self.headless)
            page = browser.new_page()
            try:
                for url in (self.DUB_URL, self.DUB_BERLIN_URL):
                    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%f")
                    dump_path = self._artifacts_dir / f"dub_dump_{ts}.html"
                    shot_path = self._artifacts_dir / f"dub_screenshot_{ts}.png"
                    page.goto(url, wait_until="domcontentloaded", timeout=90000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=20000)
                    except Exception:
                        pass
                    for sel in wait_selectors:
                        try:
                            page.wait_for_selector(sel, timeout=5000)
                        except Exception:
                            pass
                    dump_path.write_text(page.content(), encoding="utf-8")
                    page.screenshot(path=str(shot_path))
            finally:
                browser.close()

    @staticmethod
    def _price_range(text: str) -> tuple[float | None, float | None]:
        vals = re.findall(r"-?\d[\d.\s]*,?\d*", text or "")
        nums = [parse_german_number(v) for v in vals if parse_german_number(v) is not None]
        if not nums:
            return None, None
        if len(nums) == 1:
            return nums[0], nums[0]
        return min(nums), max(nums)

    def parse_dub_html(self, html: str) -> list[MAListingRecord]:
        soup = BeautifulSoup(html, "html.parser")
        cards = soup.select("article, .listing-item, .search-result, .offer-item")
        out: list[MAListingRecord] = []
        for c in cards:
            txt = c.get_text(" ", strip=True)
            a = c.select_one("a[href]")
            if not a:
                continue
            titel = a.get_text(" ", strip=True)[:300]
            url = urljoin(self.DUB_URL, a.get("href") or "")
            if not titel or not url:
                continue
            standort_m = re.search(r"(Berlin|Brandenburg|Potsdam|Charlottenburg|Mitte)", txt, re.IGNORECASE)
            standort = standort_m.group(1) if standort_m else ""
            if standort and standort.lower() not in ("berlin", "brandenburg", "potsdam", "charlottenburg", "mitte"):
                continue
            km = re.search(r"(Kaufpreis[^\\n]*?EUR)", txt, re.IGNORECASE)
            k_src = km.group(1) if km else txt
            kmin, kmax = self._price_range(k_src)
            if (kmax or 0) < 500_000:
                continue
            m = re.search(r"(\d+)\s*Mitarbeiter", txt, re.IGNORECASE)
            listing_typ = "Nachfolge" if "nachfolge" in txt.lower() else "Verkauf"
            out.append(
                MAListingRecord(
                    titel=titel,
                    branche="",
                    standort=standort or "Berlin/Brandenburg",
                    kaufpreis_min=kmin,
                    kaufpreis_max=kmax,
                    umsatz=self._price_range(re.search(r"(Umsatz[^\\n]*)", txt, re.IGNORECASE).group(1) if re.search(r"(Umsatz[^\\n]*)", txt, re.IGNORECASE) else "")[1],
                    mitarbeiter=int(m.group(1)) if m else None,
                    listing_typ=listing_typ,
                    quelle_url=url,
                    erfasst_am=date.today(),
                )
            )
        return out

    def parse_nexxt_html(self, html: str) -> list[MAListingRecord]:
        soup = BeautifulSoup(html, "html.parser")
        rows = soup.select("article, .c-search-result__item, .result-item, tr")
        out: list[MAListingRecord] = []
        for r in rows:
            a = r.select_one("a[href]")
            if not a:
                continue
            text = r.get_text(" ", strip=True)
            if "berlin" not in text.lower() and "brandenburg" not in text.lower():
                continue
            kmin, kmax = self._price_range(text)
            if (kmax or 0) < 500_000:
                continue
            out.append(
                MAListingRecord(
                    titel=a.get_text(" ", strip=True)[:300] or "M&A Listing",
                    branche="",
                    standort="Berlin/Brandenburg",
                    kaufpreis_min=kmin,
                    kaufpreis_max=kmax,
                    umsatz=None,
                    mitarbeiter=None,
                    listing_typ="Nachfolge" if "nachfolge" in text.lower() else "Verkauf",
                    quelle_url=urljoin(self.NEXXT_URL, a.get("href") or ""),
                    erfasst_am=date.today(),
                )
            )
        return out

    def crawl(self) -> list[MAListingRecord]:
        """
        DUB-Livecrawl:
        - Primär: /unternehmen-kaufen/
        - Zusatz: Berlin-spezifische Nachfolge-Seite
        """
        records: list[MAListingRecord] = []
        seen_urls: set[str] = set()
        for url in (self.DUB_URL, self.DUB_BERLIN_URL):
            html = self._load_dynamic_html(
                url,
                wait_selectors=["article", ".listing-item", ".search-result", ".offer-item"],
            )
            for rec in self.parse_dub_html(html):
                if rec.quelle_url in seen_urls:
                    continue
                seen_urls.add(rec.quelle_url)
                records.append(rec)
        if len(records) == 0:
            logger.warning(
                "DUB crawl produced 0 listings at %s",
                datetime.now(timezone.utc).isoformat(),
            )
            if self.debug_dub:
                self._dump_dub_debug()
        return records


def listing_id(rec: MAListingRecord) -> str:
    raw = f"{rec.titel}|{rec.quelle_url}|{rec.erfasst_am.isoformat()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
