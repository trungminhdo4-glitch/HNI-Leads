"""
North Data — öffentliche Kurzprofile sind im Browser lesbar; strukturierte UBO-/Netzwerkdaten
sind häufig Premium-geschützt. Ohne stabile Such-API ist automatisches Scraping nicht zuverlässig.

Daher liefert ``search()`` standardmäßig ``None``; Direkt-URLs können später ergänzt werden.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict

logger = logging.getLogger(__name__)


class NorthDataRecord(BaseModel):
    """Öffentliche Firmenstammdaten (vereinfacht)."""

    model_config = ConfigDict(frozen=True)

    company_name: str
    register_nr: Optional[str]
    shareholders: list[str]
    subsidiaries: list[str]
    source_url: str
    scraped_at: datetime


class NorthDataClient:
    """Stub-Suche: keine garantierte öffentliche Such-Endpunkt-Stabilität ohne Premium/API."""

    def __init__(self, api_key: Optional[str] = None) -> None:
        """``api_key`` ist für zukünftige API-Anbindung reserviert; der Stub nutzt ihn noch nicht."""
        self._api_key = (api_key or "").strip() or None

    def search(self, company_name: str) -> Optional[NorthDataRecord]:
        """
        Liefert ``None``: Die Website erlaubt zwar manuelle Recherche; eine stabile,
        scraperbare Suchantwort ohne Session/Premium ist hier nicht implementiert.
        """
        _ = (company_name or "").strip()
        logger.debug("NorthDataClient.search: nicht implementiert (Premium-geschützte Details).")
        return None

    def _extract_shareholders(self, soup: BeautifulSoup) -> list[str]:
        """Platzhalter für zukünftiges DOM-Parsing freier Bereiche."""
        _ = soup
        return []
