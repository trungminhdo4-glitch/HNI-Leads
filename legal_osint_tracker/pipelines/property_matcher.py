import logging
import requests
from bs4 import BeautifulSoup
from rapidfuzz import fuzz
from datetime import date
from typing import List, Optional

from legal_osint_tracker.config.config_loader import get_settings
from legal_osint_tracker.models.entities import PropertyMatch

logger = logging.getLogger(__name__)


class PropertyMatcher:
    """
    DATENQUELLE-HINWEIS: Berliner Baugenehmigungslisten enthalten nur den
    Bauherrn (juristische Person), keine Eigentümerdaten. Das Grundbuch
    und ALKIS sind NICHT öffentlich zugänglich. Diese Quelle identifiziert
    bau-aktive Firmen, nicht Eigentümer.

    Schwellwerte aus settings.yaml (property_matching), per Parameter überschreibbar.
    """

    BEZIRKE = ["charlottenburg-wilmersdorf", "steglitz-zehlendorf", "mitte", "pankow"]

    def __init__(
        self,
        min_name_score: Optional[float] = None,
        min_location_score: Optional[float] = None,
    ):
        cfg = get_settings().get("property_matching") or {}
        self.min_name_score = float(
            min_name_score if min_name_score is not None else cfg.get("min_score", 0.75)
        )
        self.min_location_score = float(
            min_location_score
            if min_location_score is not None
            else cfg.get("min_location_match", 0.4)
        )
        self.user_agent = "LegalOSINT-Research/1.0 (contact: deine@email.de)"

    def _get_permit_url(self, bezirk: str) -> str:
        return f"https://www.berlin.de/ba-{bezirk}/politik-und-verwaltung/aemter/stadtentwicklungsamt/baugenehmigung/"

    def find_matches(
        self,
        company_names: List[str],
        bezirke: Optional[List[str]] = None,
        company_sitze: Optional[List[Optional[str]]] = None,
    ) -> List[PropertyMatch]:
        target_bezirke = bezirke if bezirke else self.BEZIRKE
        sitze = company_sitze if company_sitze is not None else [None] * len(company_names)
        if len(sitze) < len(company_names):
            sitze = list(sitze) + [None] * (len(company_names) - len(sitze))

        matches: List[PropertyMatch] = []

        for bezirk in target_bezirke:
            url = self._get_permit_url(bezirk)
            try:
                logger.info("Checking building permits for %s at %s", bezirk, url)
                response = requests.get(url, headers={"User-Agent": self.user_agent}, timeout=10)

                if response.status_code == 404:
                    logger.warning("Permit page not found for %s: %s", bezirk, url)
                    continue

                response.raise_for_status()

                soup = BeautifulSoup(response.text, "html.parser")
                rows = soup.find_all("tr")

                for row in rows:
                    cells = row.find_all("td")
                    if len(cells) < 3:
                        continue

                    bauherr_candidate = cells[1].get_text(strip=True)
                    adresse = cells[2].get_text(strip=True)
                    loc_blob = f"{adresse} {bezirk}".lower()

                    for company, sitz in zip(company_names, sitze):
                        name_score = fuzz.token_sort_ratio(company, bauherr_candidate) / 100.0
                        if name_score < self.min_name_score:
                            continue

                        sitz_s = (sitz or "").strip()
                        if sitz_s:
                            loc_score = fuzz.token_set_ratio(sitz_s.lower(), loc_blob) / 100.0
                            if loc_score < self.min_location_score:
                                continue
                        else:
                            # Ohne Sitz nur Namens-Match (Ortspflicht aus Config nicht anwendbar)
                            loc_score = 0.0

                        matches.append(
                            PropertyMatch(
                                firmenname=company,
                                firmenname_quelle=bauherr_candidate,
                                match_score=round(name_score, 2),
                                lage=bezirk.capitalize(),
                                adresse_geschaeftssitz=adresse,
                                quelle="Baugenehmigungsliste Berlin",
                                quelle_url=url,
                                datum=date.today(),
                            )
                        )

            except Exception as e:
                logger.error("Error matching properties in %s: %s", bezirk, e)

        return matches
