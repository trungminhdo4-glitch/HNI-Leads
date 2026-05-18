"""
Transparenzregister UBO-Crawler.
Quelle: https://www.transparenzregister.de — oeffentlich, kein Login.
Extrahiert wirtschaftlich Berechtigte (UBO) fuer Firmen.
"""

from __future__ import annotations

import logging
import re
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Optional

import requests
from pydantic import BaseModel, ConfigDict, Field

from legal_osint_tracker.sources.http_retry import with_retry

logger = logging.getLogger(__name__)

_TR_SEARCH_URL = "https://www.transparenzregister.de/trefferliste"
_TIMEOUT_SEC = 20
_REQUEST_DELAY_SEC = 4.0

_NAME_RE = re.compile(
    r"(?:Natürliche Person|Name)[:\s]*([A-ZÄÖÜ][a-zäöüß\-\s]+)", re.IGNORECASE
)
_SHARE_RE = re.compile(
    r"(?:Anteil|Beteiligung|Stimmrecht)[:\s]*([\d.,]+\s*%?)", re.IGNORECASE
)
_CITY_RE = re.compile(
    r"(?:Wohnort|Sitz|Ort)[:\s]*([A-ZÄÖÜ][a-zäöüß\-\s]+)", re.IGNORECASE
)


class UBORecord(BaseModel):
    """Ein UBO-Eintrag (wirtschaftlich Berechtigter)."""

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
    """Durchsucht das Transparenzregister nach UBOs oeffentlicher Firmen."""

    def __init__(self) -> None:
        self._session: Optional[requests.Session] = None

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update(
                {
                    "User-Agent": "Mozilla/5.0 (compatible; LegalOSINT-Research/1.0)",
                    "Accept": "text/html",
                    "Accept-Language": "de-DE,de;q=0.9",
                }
            )
        return self._session

    @with_retry(max_attempts=2, base_delay_s=3.0, max_delay_s=30.0)
    def search_ubo(self, register_nr: str, company_name: str = "") -> list[UBORecord]:
        """
        Sucht nach UBOs im Transparenzregister.
        ``register_nr`` wird als Suchbegriff verwendet.
        """
        name = (company_name or "").strip()
        reg = (register_nr or "").strip()
        query = reg or name
        if not query:
            return []

        try:
            url = f"{_TR_SEARCH_URL}?q={urllib.parse.quote(query)}"
            resp = self.session.get(url, timeout=_TIMEOUT_SEC)
            resp.raise_for_status()
        except Exception as exc:
            logger.warning(
                "Transparenzregister: Request fehlgeschlagen fuer '%s': %s", query, exc
            )
            return []

        records = self._parse_results(resp.text, reg, name or query)
        time.sleep(_REQUEST_DELAY_SEC)
        return records

    def _parse_results(
        self, html: str, register_nr: str, company_name: str
    ) -> list[UBORecord]:
        results: list[UBORecord] = []

        ubo_names = _NAME_RE.findall(html)
        ubo_shares = _SHARE_RE.findall(html)
        ubo_cities = _CITY_RE.findall(html)

        max_entries = max(len(ubo_names), len(ubo_shares), len(ubo_cities), 1)
        for i in range(max_entries):
            name = ubo_names[i] if i < len(ubo_names) else ""
            share = ubo_shares[i] if i < len(ubo_shares) else ""
            city = ubo_cities[i] if i < len(ubo_cities) else ""

            name = name.strip()
            if not name or len(name) < 3:
                continue

            results.append(
                UBORecord(
                    company_name=company_name,
                    register_nr=register_nr,
                    ubo_name=name,
                    ubo_share=share.strip(),
                    ubo_residence_city=city.strip(),
                    source_url=f"{_TR_SEARCH_URL}?q={register_nr}",
                )
            )

        return results
