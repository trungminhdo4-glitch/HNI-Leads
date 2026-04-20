import logging
import requests
from bs4 import BeautifulSoup
from rapidfuzz import fuzz
from datetime import date
from typing import List, Optional
import os
import sys

# Ensure relative imports work
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from models.entities import PropertyMatch

logger = logging.getLogger(__name__)

class PropertyMatcher:
    """
    DATENQUELLE-HINWEIS: Berliner Baugenehmigungslisten enthalten nur den
    Bauherrn (juristische Person), keine Eigentümerdaten. Das Grundbuch
    und ALKIS sind NICHT öffentlich zugänglich. Diese Quelle identifiziert
    bau-aktive Firmen, nicht Eigentümer.
    """

    BEZIRKE = ["charlottenburg-wilmersdorf", "steglitz-zehlendorf", "mitte", "pankow"] # Example slugs

    def __init__(self, threshold: float = 0.75):
        self.threshold = threshold
        self.user_agent = "LegalOSINT-Research/1.0 (contact: deine@email.de)"

    def _get_permit_url(self, bezirk: str) -> str:
        # Note: Berlin URLs often follow this pattern but can vary slightly
        return f"https://www.berlin.de/ba-{bezirk}/politik-und-verwaltung/aemter/stadtentwicklungsamt/baugenehmigung/"

    def find_matches(
        self, 
        company_names: List[str], 
        bezirke: Optional[List[str]] = None
    ) -> List[PropertyMatch]:
        
        target_bezirke = bezirke if bezirke else self.BEZIRKE
        matches = []

        for bezirk in target_bezirke:
            url = self._get_permit_url(bezirk)
            try:
                logger.info(f"Checking building permits for {bezirk} at {url}")
                response = requests.get(url, headers={"User-Agent": self.user_agent}, timeout=10)
                
                if response.status_code == 404:
                    logger.warning(f"Permit page not found for {bezirk}: {url}")
                    continue
                
                response.raise_for_status()
                
                # Parse HTML tables
                soup = BeautifulSoup(response.text, "html.parser")
                rows = soup.find_all("tr") # Generic table row search
                
                for row in rows:
                    cells = row.find_all("td")
                    if len(cells) < 3:
                        continue
                    
                    # Assume typical layout: [Datum, Bauherr, Adresse, Vorhaben]
                    # This varies by district and needs robust extraction in production
                    bauherr_candidate = cells[1].get_text(strip=True)
                    adresse = cells[2].get_text(strip=True)
                    
                    for company in company_names:
                        score = fuzz.token_sort_ratio(company, bauherr_candidate) / 100.0
                        
                        if score >= self.threshold:
                            match = PropertyMatch(
                                firmenname=company,
                                firmenname_quelle=bauherr_candidate,
                                match_score=round(score, 2),
                                lage=bezirk.capitalize(),
                                adresse_geschaeftssitz=adresse, # Strictly organizational
                                quelle="Baugenehmigungsliste Berlin",
                                quelle_url=url,
                                datum=date.today() # Placeholder if date parsing fails
                            )
                            matches.append(match)

            except Exception as e:
                logger.error(f"Error matching properties in {bezirk}: {e}")

        return matches
