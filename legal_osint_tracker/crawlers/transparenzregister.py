"""
Transparenzregister UBO-Crawler (Playwright Stealth).
Quelle: https://www.transparenzregister.de
Extrahiert wirtschaftlich Berechtigte via Playwright mit SPA-Navigation.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone
from typing import Optional

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
from pydantic import BaseModel, ConfigDict, Field

from legal_osint_tracker.sources.http_retry import with_retry

logger = logging.getLogger(__name__)

_TR_BASE_URL = "https://www.transparenzregister.de"
_TIMEOUT_MS = 60000
_NAV_TIMEOUT_MS = 30000
_DELAY_SEC = 5.0


class UBORecord(BaseModel):
    model_config = ConfigDict(frozen=True)
    company_name: str
    register_nr: str = ""
    ubo_name: str
    ubo_share: str = ""
    ubo_residence_city: str = ""
    ubo_nationality: str = ""
    source_url: str = ""
    found_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TransparenzregisterCrawler:
    """Stealth-Playwright Crawler fuer Transparenzregister UBO-Suche."""

    def __init__(self) -> None:
        self._playwright = None
        self._browser = None

    def _ensure_browser(self):
        if self._browser is None:
            self._playwright = sync_playwright().start()
            self._browser = self._playwright.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-gpu",
                    "--disable-blink-features=AutomationControlled",
                    "--disable-infobars",
                    "--window-size=1920,1080",
                ],
            )
        return self._browser

    def close(self) -> None:
        if self._browser:
            try:
                self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._playwright:
            try:
                self._playwright.stop()
            except Exception:
                pass
            self._playwright = None

    @with_retry(max_attempts=1, base_delay_s=3.0, max_delay_s=15.0)
    def search_ubo(self, register_nr: str, company_name: str = "") -> list[UBORecord]:
        reg = (register_nr or "").strip()
        name = (company_name or "").strip()
        query = reg or name
        if not query:
            return []

        context = None
        try:
            browser = self._ensure_browser()
            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1920, "height": 1080},
                locale="de-DE",
                timezone_id="Europe/Berlin",
            )
            page = context.new_page()
            page.set_default_timeout(_TIMEOUT_MS)

            # Hide automation
            page.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
                Object.defineProperty(navigator, 'languages', {get: () => ['de-DE', 'de', 'en-US', 'en']});
            """)

            # Navigate to homepage with networkidle (SPA fully loaded)
            page.goto(_TR_BASE_URL, wait_until="networkidle", timeout=_NAV_TIMEOUT_MS)
            page.wait_for_timeout(3000)

            # Dismiss cookie banner
            self._dismiss_cookies(page)

            # Find and click search trigger
            search_triggered = self._click_search_trigger(page)
            if not search_triggered:
                logger.debug("TR: Could not find search trigger for %s", query)
                return []

            page.wait_for_timeout(2000)

            # Fill search field
            filled = self._fill_search(page, query)
            if not filled:
                logger.debug("TR: Could not fill search for %s", query)
                return []

            # Submit
            self._submit_search(page)
            page.wait_for_timeout(5000)

            # Parse results
            html = page.content()
            source_url = page.url
            records = self._parse_results(html, reg, name or query, source_url)

            if records:
                logger.info(
                    "TR: %d UBO(s) fuer %s: %s",
                    len(records),
                    query,
                    ", ".join(r.ubo_name for r in records[:3]),
                )
            else:
                logger.debug("TR: Keine UBOs fuer %s", query)

            context.close()
            time.sleep(_DELAY_SEC)
            return records

        except Exception as exc:
            logger.warning("TR Playwright failed for '%s': %s", query, exc)
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
            return []

    def _dismiss_cookies(self, page) -> None:
        for text in (
            "Alle akzeptieren",
            "Akzeptieren",
            "OK",
            "Zustimmen",
            "Einverstanden",
        ):
            try:
                btn = page.locator(
                    f'button:has-text("{text}"), a:has-text("{text}")'
                ).first
                if btn.is_visible(timeout=2000):
                    btn.click(timeout=3000)
                    page.wait_for_timeout(1000)
                    return
            except Exception:
                continue

    def _click_search_trigger(self, page) -> bool:
        """Findet und klickt den Such-Button/Trigger in der SPA."""
        selectors = [
            'text="Suche"',
            'text="Zur Suche"',
            'text="Jetzt suchen"',
            'text="Suchen"',
            'text="Recherche"',
            'a:has-text("Suche")',
            'button:has-text("Suche")',
            '[aria-label*="Suche"]',
            '[aria-label*="suchen"]',
            '[data-testid*="search"]',
            '[class*="search"]',
            '[class*="suche"]',
            'a[href*="ergebnis"]',
            'a[href*="suche"]',
            'a[href*="search"]',
        ]
        for selector in selectors:
            try:
                el = page.locator(selector).first
                if el.is_visible(timeout=2000):
                    el.click(timeout=3000)
                    page.wait_for_timeout(2000)
                    logger.debug("TR: Clicked search trigger: %s", selector)
                    return True
            except Exception:
                continue
        return False

    def _fill_search(self, page, query: str) -> bool:
        """Befuellt das Suchfeld."""
        selectors = [
            'input[type="search"]',
            'input[type="text"]',
            'input[name="search"]',
            'input[name="q"]',
            'input[name="query"]',
            'input[id*="search"]',
            'input[id*="suche"]',
            'input[placeholder*="Suche"]',
            'input[placeholder*="suchen"]',
            'input[placeholder*="Suchen"]',
            'input[aria-label*="Suche"]',
            'input:not([type="hidden"]):not([type="submit"])',
        ]
        for selector in selectors:
            try:
                inp = page.locator(selector).first
                if inp.is_visible(timeout=2000):
                    inp.click(timeout=2000)
                    inp.fill("", timeout=2000)
                    inp.fill(query, timeout=3000)
                    page.wait_for_timeout(500)
                    logger.debug("TR: Filled search input: %s", selector)
                    return True
            except Exception:
                continue
        return False

    def _submit_search(self, page) -> None:
        """Sendet die Suche ab."""
        submit_selectors = [
            'button[type="submit"]',
            'input[type="submit"]',
            'button:has-text("Suchen")',
            'button:has-text("Suche")',
            '[aria-label*="Suchen"]',
        ]
        for selector in submit_selectors:
            try:
                btn = page.locator(selector).first
                if btn.is_visible(timeout=2000):
                    btn.click(timeout=5000)
                    page.wait_for_timeout(3000)
                    return
            except Exception:
                continue
        # Fallback: Enter
        page.keyboard.press("Enter")
        page.wait_for_timeout(3000)

    def _parse_results(
        self, html: str, register_nr: str, company_name: str, source_url: str = ""
    ) -> list[UBORecord]:
        results: list[UBORecord] = []

        # Clean HTML
        import re as _re_mod
        from html import unescape as _unescape

        clean = _re_mod.sub(
            r"<style[^>]*>.*?</style>",
            "",
            html,
            flags=_re_mod.DOTALL | _re_mod.IGNORECASE,
        )
        clean = _re_mod.sub(
            r"<script[^>]*>.*?</script>",
            "",
            clean,
            flags=_re_mod.DOTALL | _re_mod.IGNORECASE,
        )
        clean = _re_mod.sub(r"<[^>]+>", " ", clean)
        clean = _unescape(clean)
        clean = _re_mod.sub(r"\s+", " ", clean).strip()

        # Indicators that results exist
        if not any(
            kw in clean.lower()
            for kw in (
                "ergebnis",
                "berechnigter",
                "wirtschaftlich",
                "natürliche person",
                "anteil",
                "beteiligung",
                "wohnort",
            )
        ):
            return results

        # Extract UBO names
        name_patterns = [
            r"Natürliche Person[:\s]*([A-ZÄÖÜ][a-zäöüß\-\s]+(?:\s+[A-ZÄÖÜ][a-zäöüß\-\s]+){1,4})",
            r"Wirtschaftlich Berechtigte[rn]?[:\s]*([A-ZÄÖÜ][a-zäöüß\-\s]+(?:\s+[A-ZÄÖÜ][a-zäöüß\-\s]+){1,4})",
            r"Berechtigte[rn]?[:\s]*([A-ZÄÖÜ][a-zäöüß\-\s]+(?:\s+[A-ZÄÖÜ][a-zäöüß\-\s]+){1,4})",
        ]
        ubo_names: list[str] = []
        for pat in name_patterns:
            for m in _re_mod.finditer(pat, clean):
                name = m.group(1).strip()
                skip = (
                    "cookie",
                    "datenschutz",
                    "impressum",
                    "suche",
                    "suchen",
                    "login",
                    "registrieren",
                    "information",
                    "bundesanzeiger",
                    "anmelden",
                    "barrierefrei",
                    "english",
                    "space",
                    "text",
                    "color",
                    "font",
                )
                if name and len(name) >= 3 and not any(s in name.lower() for s in skip):
                    ubo_names.append(name)

        share_pattern = _re_mod.compile(
            r"(?:Anteil|Beteiligung|Stimmrecht|Umfang)[:\s]*([\d.,]+\s*%?)",
            _re_mod.IGNORECASE,
        )
        ubo_shares = share_pattern.findall(clean)

        for i, name in enumerate(ubo_names[:20]):
            share = ubo_shares[i] if i < len(ubo_shares) else ""
            results.append(
                UBORecord(
                    company_name=company_name,
                    register_nr=register_nr,
                    ubo_name=name,
                    ubo_share=share.strip(),
                    source_url=source_url,
                )
            )

        return results
