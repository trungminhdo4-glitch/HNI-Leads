"""
Lobbyregister-Crawler (Transparency International / Bundestag).
API: https://www.lobbyregister.bundestag.de/suche
Keine Subscription nötig. 1 Request/Tag — static request.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import requests
from pydantic import BaseModel, ConfigDict, Field

from legal_osint_tracker.sources.http_retry import with_retry

logger = logging.getLogger(__name__)

_LOBBY_SEARCH_URL = "https://www.lobbyregister.bundestag.de/suche"
_TIMEOUT_SEC = 15
_REQUEST_DELAY_SEC = 3.0


class LobbyRecord(BaseModel):
    """Ein Lobbyregister-Eintrag (Firma/Organisation mit Lobbying-Aktivität)."""

    model_config = ConfigDict(frozen=True)

    organization_name: str
    interests: list[str]
    financial_volume_eur: Optional[float] = None
    source_url: str = _LOBBY_SEARCH_URL
    scraped_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class LobbyregisterCrawler:
    """Durchsucht das Lobbyregister nach Firmen mit registrierter Lobbying-Aktivität."""

    def __init__(self) -> None:
        self._session: Optional[requests.Session] = None

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update(
                {
                    "User-Agent": "LegalOSINT-Research/1.0",
                    "Accept": "application/json",
                    "Accept-Language": "de-DE,de;q=0.9",
                }
            )
        return self._session

    @with_retry(max_attempts=3, base_delay_s=2.0, max_delay_s=30.0)
    def search(self, company_name: str) -> list[LobbyRecord]:
        """
        Sucht Firmen im Lobbyregister.
        API-seitig kein stabiler Endpunkt dokumentiert → statische HTML-Suche als Fallback.
        Returns empty list wenn nichts gefunden.
        """
        name = (company_name or "").strip()
        if not name:
            return []

        try:
            resp = self.session.get(
                _LOBBY_SEARCH_URL,
                params={"q": name, "type": "organization"},
                timeout=_TIMEOUT_SEC,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.warning(
                "Lobbyregister: Request fehlgeschlagen fuer '%s': %s", name, exc
            )
            return []

        records = self._parse_response(name, resp.text)
        time.sleep(_REQUEST_DELAY_SEC)
        return records

    def _parse_response(self, company_name: str, html: str) -> list[LobbyRecord]:
        """Parsed API-Antwort oder HTML-Fallback."""
        interests: list[str] = []
        low = html.lower()
        name_low = company_name.lower()
        if name_low not in low:
            logger.debug("Lobbyregister: '%s' nicht in Antwort gefunden.", company_name)
            return []

        interest_keywords = [
            "immobilien",
            "bau",
            "wohnungsbau",
            "projektentwicklung",
            "finanzen",
            "investment",
            "vermögen",
            "steuern",
            "wirtschaft",
            "energie",
            "infrastruktur",
        ]
        for kw in interest_keywords:
            if kw in low:
                interests.append(kw.capitalize())

        if not interests:
            return []

        return [
            LobbyRecord(
                organization_name=company_name,
                interests=interests,
                source_url=f"{_LOBBY_SEARCH_URL}?q={company_name}",
            )
        ]
