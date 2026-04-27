"""
Legal Compliance Header:
This crawler accesses publicly available data from the Handelsregister (handelsregister.de) 
for the sole purpose of tracking commercial real estate investments.
Pursuant to GDPR Art. 6(1)(f) (Legitimate Interests), we process organizational data 
and omit the ingestion of names of natural persons (such as CEOs or proxies).
Data source: https://www.handelsregister.de
"""
import logging
import time
import urllib.robotparser
from datetime import datetime, date, UTC
from typing import Optional, List
import requests
from playwright.sync_api import sync_playwright
import re
import os
import sys

# Ensure relative imports work
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
try:
    from models.entities import CompanyRecord
except ImportError:
    from .models.entities import CompanyRecord

logger = logging.getLogger(__name__)

class HandelsregisterCrawler:
    BASE_URL = "https://www.handelsregister.de"
    SEARCH_URL = f"{BASE_URL}/rp_web/erweitertesuche/welcome.xhtml"
    WELCOME_URL = f"{BASE_URL}/rp_web/welcome.xhtml"
    ROBOTS_TXT_URL = f"{BASE_URL}/robots.txt"

    def __init__(self, delay_seconds: float = 3.0, headless: bool = True):
        self.delay_seconds = delay_seconds
        self.headless = headless
        self.user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
        
        # Internal state
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._view_state: Optional[str] = None
        self._session_init_time: float = 0.0
        
        # Robots.txt (GET once)
        self.rp = urllib.robotparser.RobotFileParser()
        self.rp.set_url(self.ROBOTS_TXT_URL)
        self._robots_loaded = False
        try:
            resp = requests.get(self.ROBOTS_TXT_URL, timeout=10, headers={"User-Agent": self.user_agent})
            if resp.status_code == 200:
                self.rp.parse(resp.text.splitlines())
                self._robots_loaded = True
        except Exception as e:
            logger.warning(f"Could not read robots.txt: {e}. Defaulting to permissive mode.")

    def _start_browser(self):
        """Lazily initialize Playwright if not already started."""
        if self._playwright is not None:
            return

        logger.info("Starting Playwright browser...")
        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=self.headless)
        self._context = self._browser.new_context(
            user_agent=self.user_agent,
            extra_http_headers={"Accept-Language": "de-DE,de;q=0.9"},
            java_script_enabled=True,
            viewport={"width": 1280, "height": 900},
        )
        self._page = self._context.new_page()
        self._page.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )
        
        # Initial session setup
        self._init_session()

    def close(self):
        if self._browser:
            self._browser.close()
        if self._playwright:
            self._playwright.stop()
        self._playwright = None
        self._browser = None

    def __enter__(self):
        self._start_browser()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def _is_session_valid(self) -> bool:
        """Check if ViewState is present and < 8 minutes old."""
        if not self._view_state or not self._session_init_time:
            return False
        return (time.time() - self._session_init_time) < 480

    def _ensure_session(self) -> None:
        self._start_browser() # Lazy start
        if not self._is_session_valid():
            self._init_session()

    def _init_session(self) -> None:
        """Playwright sequence to establish session via menu navigation."""
        logger.info("Initializing session logic via menu navigation...")
        try:
            # 1. Start at welcome page
            self._page.goto(self.WELCOME_URL, wait_until="networkidle", timeout=30000)
            time.sleep(self.delay_seconds)
            
            # Klick auf 'Erweiterte Suche' via stabiler ID: naviForm:erweiterteSucheLink
            # WICHTIG: Es gibt zwei 'Erweiterte Suche' Links:
            # 1. headerForm-Link: öffnet AJAX-Sidebar, navigiert NICHT
            # 2. naviForm:erweiterteSucheLink: navigiert zu erweitertesuche/welcome.xhtml
            navi_link = self._page.locator("#naviForm\\:erweiterteSucheLink")
            if navi_link.count() > 0 and navi_link.first.is_visible():
                navi_link.first.click()
            else:
                # Fallback: zweiter Link in der Menüliste
                self._page.evaluate("""
                    () => {
                        const links = [...document.querySelectorAll('a.ui-menuitem-link')];
                        const el = links.find(e => /erweiterte suche/i.test(e.textContent.trim()));
                        if (el) el.click();
                    }
                """)
            self._page.wait_for_load_state("networkidle", timeout=30000)

            # --- COOKIE BANNER DISMISSAL ---
            try:
                cookie_btn = self._page.locator("text=Verstanden")
                if cookie_btn.is_visible(timeout=3000):
                    cookie_btn.click()
                    logger.info("Cookie banner dismissed.")
                    time.sleep(0.5)
            except Exception:
                pass 
            # -------------------------------
            
            # 3. Extract ViewState
            # WICHTIG: ViewState ist ein hidden input (type="hidden") — niemals visible.
            # wait_for_selector mit is_visible() schlägt immer fehl.
            # Stattdessen: JS-Extraktion nach networkidle.
            self._view_state = self._page.evaluate("""
                () => {
                    const el = document.querySelector('[name="javax.faces.ViewState"]');
                    return el ? el.value : null;
                }
            """)
            
            if self._view_state:
                self._session_init_time = time.time()
                logger.info("Session state established.")
            else:
                logger.warning("Session page loaded but ViewState missing.")
            
            time.sleep(self.delay_seconds)
        except Exception as e:
            logger.error(f"Session init failed: {e}")

    def fetch_by_register_nr(self, register_nr: str, bundesland: str) -> Optional[CompanyRecord]:
        results = self.search_by_name(register_nr, bundesland, max_results=1)
        return results[0] if results else None

    def search_by_name(self, name: str, bundesland: str, max_results: int = 5) -> List[CompanyRecord]:
        try:
            self._ensure_session()
            
            if self._robots_loaded and not self.rp.can_fetch(self.user_agent, self.SEARCH_URL):
                logger.error("robots.txt violation.")
                return []

            logger.info(f"Searching for '{name}'...")
            
            # Navigate to search if needed
            if self._page.url != self.SEARCH_URL:
                # Suchseite erfordert Session-Navigation via Menü-Link
                # Direkte goto() liefert 404 — PrimeFaces braucht ViewState
                navi_link = self._page.locator("#naviForm\\:erweiterteSucheLink")
                if navi_link.count() > 0 and navi_link.first.is_visible():
                    navi_link.first.click()
                    self._page.wait_for_load_state("networkidle", timeout=15000)
                else:
                    # Fallback: Welcome-Seite neu laden und dann navigieren
                    self._page.goto(self.WELCOME_URL, wait_until="networkidle", timeout=30000)
                    self._page.locator("#naviForm\\:erweiterteSucheLink").first.click()
                    self._page.wait_for_load_state("networkidle", timeout=15000)

            # --- DEBUG BLOCK START ---
            # 1. Screenshot before filling
            self._page.screenshot(path="debug_before_fill.png")

            # --- DEBUG BLOCK START (REFINED) ---
            # 2. Log all input fields
            inputs = self._page.locator("input, select, textarea").all()
            for inp in inputs:
                logger.debug(f"Field: id={inp.get_attribute('id')} name={inp.get_attribute('name')}")

            # 3. Fill search field
            self._page.locator('[id="form:schlagwoerter"]').fill(name)

            # Cookie-Banner wegklicken (einmalig pro Session)
            try:
                cookie_btn = self._page.locator("text=Verstanden")
                if cookie_btn.is_visible(timeout=3000):
                    cookie_btn.click()
                    time.sleep(0.5)
            except Exception:
                pass

            # Bundesland via JavaScript setzen (PrimeFaces-sicher)
            self._page.evaluate("""
                () => {
                    const items = document.querySelectorAll(
                        '#form\\\\:bundeslaender .ui-selectmanycheckbox li'
                    );
                    for (const item of items) {
                        if (item.textContent.trim() === 'Berlin') {
                            const cb = item.querySelector('input[type=checkbox]');
                            if (cb && !cb.checked) cb.click();
                            break;
                        }
                    }
                }
            """)
            time.sleep(1)  # AJAX abwarten

            # 6. Submit
            logger.info("Clicking Suchen...")
            self._page.locator('[id="form:suchenBtn"]').click()
            
            # Wait for results or 'no results' message
            try:
                self._page.wait_for_load_state("networkidle", timeout=20000)
                self._page.wait_for_selector(".ergebniszeile, [id*='selectedSuchErgebnisFormTable'], :text('Suchergebnis vorhanden')", timeout=15000)
            except Exception as e:
                logger.warning(f"Wait for results timed out/failed: {e}")

            # --- DEBUG LOGS ---
            logger.info(f"After submit — URL: {self._page.url}")
            # ------------------

            # 4. Extract HTML and Parse
            html = self._page.content()
            records = self._parse_result_table(html)
            
            if not records:
                logger.info("No records found in result table.")
            else:
                logger.info(f"Found {len(records)} records.")
            
            return records[:max_results]
        
        except Exception as e:
            logger.error(f"Search failed: {e}")
            return []

    def _parse_date(self, date_str: str) -> Optional[date]:
        try:
            match = re.search(r'\d{2}\.\d{2}\.\d{4}', date_str)
            if match:
                return datetime.strptime(match.group(0), "%d.%m.%Y").date()
        except Exception: pass
        return None

    def _determine_status(self, text: str) -> str:
        text_lower = text.lower()
        if "gelöscht" in text_lower or "geloescht" in text_lower: return "geloescht"
        if "insolvenz" in text_lower or "insolvent" in text_lower: return "insolvent"
        return "aktiv"

    def _parse_result_table(self, html: str) -> List[CompanyRecord]:
        """UNMODIFIED PARSING LOGIC."""
        from bs4 import BeautifulSoup
        try:
            soup = BeautifulSoup(html, "html.parser")
            rows = soup.find_all("tr", class_="ergebniszeile")
            if not rows:
                rows = [tr for tr in soup.find_all("tr") if len(tr.find_all("td")) >= 5]
            
            records = []
            for row in rows:
                cells = row.find_all("td")
                if len(cells) < 5: continue
                
                ger, nr, nam, sit = [c.get_text(separator=" ", strip=True) for c in cells[:4]]
                sta_raw = cells[-1].get_text(separator=" ", strip=True)
                
                if not nr and not nam: continue
                
                rf = "unbekannt"
                if "GMBH" in nam.upper(): rf = "GmbH"
                elif "UG" in nam.upper(): rf = "UG"
                elif "AG" in nam.upper(): rf = "AG"
                
                records.append(CompanyRecord(
                    firmenname=nam, register_nr=nr, rechtsform=rf, sitz=sit,
                    registergericht=ger, status=self._determine_status(sta_raw),
                    letzte_eintragung_datum=self._parse_date(sta_raw),
                    quelle_url=self.SEARCH_URL, abfrage_timestamp=datetime.now(UTC)
                ))
            return records
        except Exception as e:
            logger.error(f"Parse error: {e}")
            return []
