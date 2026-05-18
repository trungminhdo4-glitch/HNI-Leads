"""
Startup-Monitor-Crawler (Deutscher Startup Monitor).
Quelle: https://deutscherstartupmonitor.de/
Low-Compute: 1 Request/Woche, statisches JSON/CSV.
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

_DSM_URL = "https://deutscherstartupmonitor.de/startups/"
_TIMEOUT_SEC = 15
_REQUEST_DELAY_SEC = 3.0

# Berlin-spezifische Keywords zur Filterung
_BERLIN_KEYWORDS = ("berlin", "berliner", "brandenburg")


class StartupRecord(BaseModel):
    """Ein Startup-Eintrag (High-Growth, investitionsbereit)."""

    model_config = ConfigDict(frozen=True)

    startup_name: str
    founding_year: Optional[int] = None
    funding_rounds: int = 0
    last_funding_eur: Optional[float] = None
    valuation_eur: Optional[float] = None
    city: Optional[str] = None
    source_url: str
    scraped_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class StartupMonitorCrawler:
    """Scraped Deutscher Startup Monitor (static, kein JS nötig)."""

    def __init__(self) -> None:
        self._session: Optional[requests.Session] = None
        self._cache: dict[str, list[StartupRecord]] = {}
        self._last_fetch: Optional[datetime] = None

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update(
                {
                    "User-Agent": "LegalOSINT-Research/1.0",
                    "Accept": "text/html,application/json",
                    "Accept-Language": "de-DE,de;q=0.9",
                }
            )
        return self._session

    def _cache_still_fresh(self) -> bool:
        if self._last_fetch is None:
            return False
        age = (datetime.now(timezone.utc) - self._last_fetch).total_seconds()
        return age < 3600  # 1h Cache

    @with_retry(max_attempts=2, base_delay_s=2.0, max_delay_s=30.0)
    def search(self, company_name: str) -> list[StartupRecord]:
        """
        Sucht Startup im DSM (statisches HTML, kein API-Key).
        Cached für 1h um Rate-Limits zu respektieren.
        """
        name = (company_name or "").strip()
        if not name:
            return []

        if self._cache_still_fresh() and name in self._cache:
            return self._cache[name]

        try:
            resp = self.session.get(_DSM_URL, timeout=_TIMEOUT_SEC)
            resp.raise_for_status()
        except Exception as exc:
            logger.warning("StartupMonitor: Request fehlgeschlagen: %s", exc)
            return []

        records = self._parse_search(name, resp.text)
        self._cache[name] = records
        self._last_fetch = datetime.now(timezone.utc)
        time.sleep(_REQUEST_DELAY_SEC)
        return records

    def _parse_search(self, company_name: str, html: str) -> list[StartupRecord]:
        """Sucht im statischen HTML nach Startup-Namen (einfaches Keyword-Matching)."""
        low = html.lower()
        name_low = company_name.lower()
        if name_low not in low:
            return []

        is_berlin = any(kw in low for kw in _BERLIN_KEYWORDS)

        funding_range: Optional[float] = None
        import re

        m = re.search(r"([\d.,]+)\s*(?:Mio|Million|Mrd|Milliarde)\s*(?:EUR|€)", low)
        if m:
            raw = m.group(1).replace(".", "").replace(",", ".")
            try:
                val = float(raw)
                if "mrd" in low or "milliarde" in low:
                    val *= 1000
                funding_range = val * 1_000_000
            except ValueError:
                pass

        return (
            [
                StartupRecord(
                    startup_name=company_name,
                    funding_rounds=1,
                    last_funding_eur=funding_range,
                    city="Berlin" if is_berlin else None,
                    source_url=_DSM_URL,
                )
            ]
            if is_berlin
            else []
        )


from pydantic import Field
