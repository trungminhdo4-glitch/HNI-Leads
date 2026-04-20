"""
Legal Compliance Header:
This crawler accesses publicly available data from the Bundesanzeiger (bundesanzeiger.de)
for mandatory corporate publications. Under GDPR Art. 6(1)(f), we process 
organizational data and anonymize any names of natural persons found in snippets 
using Named Entity Recognition (NER).
Data source: https://www.bundesanzeiger.de
"""
import logging
import time
import urllib.robotparser
from datetime import datetime, date, UTC
from typing import List, Optional
import hashlib
import re
from playwright.sync_api import sync_playwright
import os
import sys

# Ensure relative imports work
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from models.entities import AnnouncementRecord
from models.nlp_singleton import get_nlp_model

logger = logging.getLogger(__name__)

class BundesanzeigerCrawler:
    BASE_URL = "https://www.bundesanzeiger.de"
    SEARCH_URL = f"{BASE_URL}/pub/de/suche"
    ROBOTS_TXT_URL = f"{BASE_URL}/robots.txt"

    def __init__(self, delay_seconds: float = 4.0, headless: bool = True):
        self.delay_seconds = delay_seconds
        self.headless = headless
        self.user_agent = "LegalOSINT-Research/1.0 (contact: deine@email.de)"
        
        # Initialize spaCy for NER anonymization via singleton
        try:
            self.nlp = get_nlp_model()
        except Exception as e:
            logger.warning(f"Failed to load spaCy model via singleton for anonymization: {e}")
            self.nlp = None

        # Robots.txt cache
        self.rp = urllib.robotparser.RobotFileParser()
        self.rp.set_url(self.ROBOTS_TXT_URL)
        try:
            self.rp.read()
        except Exception as e:
            logger.warning(f"Could not read robots.txt: {e}")

    def _anonymize_snippet(self, text: str) -> str:
        """
        Replaces names of natural persons (PER entities) with [PERSON].
        """
        if not self.nlp or not text:
            return text
        
        doc = self.nlp(text)
        anonymized = text
        # Process in reverse to maintain offsets
        for ent in sorted(doc.ents, key=lambda x: x.start_char, reverse=True):
            if ent.label_ == "PER":
                anonymized = anonymized[:ent.start_char] + "[PERSON]" + anonymized[ent.end_char:]
        
        return anonymized[:500] # Cap at 500 characters

    def search_company(
        self, 
        firmenname: str, 
        register_nr: Optional[str] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        categories: Optional[List[str]] = None
    ) -> List[AnnouncementRecord]:
        
        if not self.rp.can_fetch(self.user_agent, self.SEARCH_URL):
            logger.error("robots.txt prevents crawling Bundesanzeiger search.")
            return []

        results = []
        
        # Use sync playwright with context manager as requested
        with sync_playwright() as p:
            # Respect PLAYWRIGHT_BROWSERS_PATH if set
            browser_path = os.getenv("PLAYWRIGHT_BROWSERS_PATH")
            
            browser = p.chromium.launch(headless=self.headless)
            context = browser.new_context(user_agent=self.user_agent)
            page = context.new_page()
            
            try:
                # 1. Initial GET to establish session and potentially CSRF
                logger.info(f"Establishing session at {self.SEARCH_URL}")
                page.goto(self.SEARCH_URL, wait_until="networkidle", timeout=15000)
                time.sleep(self.delay_seconds)

                # 2. Fill search form
                # Note: Exact selectors for Bundesanzeiger might vary and need refinement
                # We assume standard search input for the main query
                page.fill('input[name="fulltext"]', firmenname)
                
                # If we have specific category filters, we'd check them here
                # (Conceptual implementation of form interaction)
                
                # 3. Submit
                page.click('button[type="submit"]')
                page.wait_for_load_state("networkidle", timeout=15000)
                
                # 4. Parse results from current page content
                html_content = page.content()
                results = self._parse_announcements(html_content, firmenname, register_nr)
                
            except Exception as e:
                logger.error(f"Error during Bundesanzeiger crawl for {firmenname}: {e}")
            finally:
                browser.close()
                
        return results

    def _parse_announcements(self, html: str, firmenname: str, register_nr: Optional[str]) -> List[AnnouncementRecord]:
        """
        Parses search result HTML into AnnouncementRecord objects.
        This is a structural draft; real selectors may change.
        """
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        
        # Bundesanzeiger search results are often in <div> or <tr> blocks with specific classes
        records = []
        
        # Typical pattern: list-item or similar
        items = soup.find_all("div", class_="result-item") or soup.find_all("tr", class_="result")
        
        for item in items:
            try:
                # Example extraction logic
                title_elem = item.find("a")
                if not title_elem: continue
                
                title = title_elem.get_text(strip=True)
                url = self.BASE_URL + title_elem['href']
                
                info_text = item.get_text(separator=" ", strip=True)
                
                # Extract date (e.g. 20.02.2026)
                date_match = re.search(r'(\d{2}\.\d{2}\.\d{4})', info_text)
                pub_date = datetime.strptime(date_match.group(1), "%d.%m.%Y").date() if date_match else date.today()
                
                # Category heuristic
                cat = "Bekanntmachung"
                if "Kapitalerhöhung" in title or "Kapitalerhöhung" in info_text:
                    cat = "Kapitalerhöhung"
                elif "Gesellschafter" in title or "Gesellschafterliste" in info_text:
                    cat = "Gesellschafterliste"

                # Snippet (anonymized)
                snippet = self._anonymize_snippet(info_text[:600])

                # Generate IDs
                fid = register_nr if register_nr else hashlib.sha256(firmenname.encode()).hexdigest()[:12]

                record = AnnouncementRecord(
                    firmen_id=fid,
                    firmenname=firmenname,
                    publikationsdatum=pub_date,
                    kategorie=cat,
                    betrag_eur=None, # To be filled by amount extractor later or logic
                    betrag_roh=None,
                    volltext_snippet=snippet,
                    quelle_url=url,
                    abfrage_timestamp=datetime.now(UTC)
                )
                records.append(record)
                
            except Exception as e:
                logger.warning(f"Failed to parse announcement item: {e}")
                
        return records
