"""
Bundesstiftung Baukultur Crawler (static HTML, 1 Request/Tag).
Quelle: https://www.bundesstiftung-baukultur.de/projekte
Low-Compute: Kein JS, kein Playwright. Einfaches requests + BeautifulSoup.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict, Field

from legal_osint_tracker.sources.http_retry import with_retry

logger = logging.getLogger(__name__)

_BAUKULTUR_URL = "https://www.bundesstiftung-baukultur.de/projekte"
_TIMEOUT_SEC = 15
_REQUEST_DELAY_DAILY = 86400
_LARGE_PROJECT_THRESHOLD_EUR = 10_000_000

_BERLIN_KEYWORDS = ("berlin", "berliner", "brandenburg", "potsdam")


class BauprojektRecord(BaseModel):
    """Extrahiertes Bauprojekt — Volumen >=10M EUR + Beteiligte."""

    model_config = ConfigDict(frozen=True)

    projektname: str
    volumen_eur: Optional[float] = None
    bauherr: Optional[str] = None
    architekt: Optional[str] = None
    investoren: list[str] = []
    city: Optional[str] = None
    source_url: str = _BAUKULTUR_URL
    scraped_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class BaukulturCrawler:
    """Scraped statisches HTML der Baukultur-Projektseite (1x/Tag, low compute)."""

    def __init__(self) -> None:
        self._session: Optional[requests.Session] = None
        self._last_fetch: Optional[datetime] = None
        self._cached_projects: list[BauprojektRecord] = []
        self._cached_companies: set[str] = set()
        self.last_status: str = "NOT_RUN"
        self.last_status_code: Optional[int] = None
        self.last_error: Optional[str] = None

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update(
                {
                    "User-Agent": "LegalOSINT-Research/1.0",
                    "Accept": "text/html",
                    "Accept-Language": "de-DE,de;q=0.9",
                }
            )
        return self._session

    @with_retry(max_attempts=2, base_delay_s=3.0, max_delay_s=30.0)
    def fetch_projects(self) -> list[BauprojektRecord]:
        """Holt (cached) Bauprojekte von bundesstiftung-baukultur.de. 24h Cache."""
        now = datetime.now(timezone.utc)
        if (
            self._last_fetch
            and (now - self._last_fetch).total_seconds() < _REQUEST_DELAY_DAILY
        ):
            return self._cached_projects

        try:
            resp = self.session.get(_BAUKULTUR_URL, timeout=_TIMEOUT_SEC)
            resp.raise_for_status()
        except requests.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else None
            self.last_status_code = code
            if code is not None and 400 <= code < 500 and code not in (408, 425, 429):
                self.last_status = "PERMANENT_FAILURE"
            else:
                self.last_status = "TEMPORARY_FAILURE"
            self.last_error = f"HTTP {code}: {exc}"
            logger.warning("Baukultur: %s (%s)", self.last_status, self.last_error)
            return list(self._cached_projects)
        except Exception as exc:
            self.last_status = "TEMPORARY_FAILURE"
            self.last_status_code = None
            self.last_error = repr(exc)
            logger.warning("Baukultur: TEMPORARY_FAILURE (%s)", self.last_error)
            return list(self._cached_projects)

        projects = self._parse_projects(resp.text)
        self.last_status = "SUCCESS" if projects else "VALID_EMPTY"
        self.last_status_code = getattr(resp, "status_code", None)
        self.last_error = None
        self._cached_projects = projects
        self._last_fetch = now
        self._cached_companies = set()
        for p in projects:
            if p.bauherr:
                self._cached_companies.add(p.bauherr)
            if p.architekt:
                self._cached_companies.add(p.architekt)
            for inv in p.investoren:
                self._cached_companies.add(inv)
        return projects

    def _parse_projects(self, html: str) -> list[BauprojektRecord]:
        soup = BeautifulSoup(html, "html.parser")
        out: list[BauprojektRecord] = []

        for article in soup.find_all("article"):
            title_el = article.find(["h2", "h3", "h4"])
            projektname = title_el.get_text(strip=True) if title_el else ""
            if not projektname:
                continue

            text = article.get_text(" ", strip=True)
            low = text.lower()
            if not any(kw in low for kw in _BERLIN_KEYWORDS):
                continue

            volume = self._extract_volume(text)
            if volume is None or volume < _LARGE_PROJECT_THRESHOLD_EUR:
                continue

            investor_raw = self._extract_field(text, "investor")
            investors = [investor_raw] if investor_raw else []

            out.append(
                BauprojektRecord(
                    projektname=projektname,
                    volumen_eur=volume,
                    bauherr=self._extract_field(text, "bauherr"),
                    architekt=self._extract_field(text, "architekt"),
                    investoren=investors,
                    city="Berlin",
                )
            )

        logger.info("Baukultur: %d relevante Projekte gefunden.", len(out))
        return out

    @staticmethod
    def _extract_volume(text: str) -> Optional[float]:
        m = re.search(
            r"([\d.,]+)\s*(?:Mio|Million|Millionen|Mrd|Milliarde|Milliarden)\s*(?:EUR|€)?",
            text,
            re.IGNORECASE,
        )
        if not m:
            m2 = re.search(
                r"Investitionsvolumen[:\s]*([\d.,]+)\s*(?:Mio|EUR|€)?",
                text,
                re.IGNORECASE,
            )
            if m2:
                try:
                    return float(m2.group(1).replace(",", ".").replace(" ", ""))
                except ValueError:
                    return None
            return None

        raw = m.group(1).replace(".", "").replace(",", ".")
        try:
            val = float(raw)
            if "mrd" in text.lower() or "milliarde" in text.lower():
                val *= 1000
            return val * 1_000_000
        except ValueError:
            return None

    @staticmethod
    def _extract_field(text: str, field: str) -> Optional[str]:
        patterns = {
            "bauherr": r"(?:Bauherr|Auftraggeber|Bauherrin)[:\s]+([^\n\r.]+)",
            "architekt": r"(?:Architekt|Planer|Architekten)[:\s]+([^\n\r.]+)",
            "investor": r"(?:Investor|Kapitalgeber|Finanzier)[:\s]+([^\n\r.]+)",
        }
        pat = patterns.get(field.lower())
        if not pat:
            return None
        m = re.search(pat, text, re.IGNORECASE)
        return m.group(1).strip()[:200] if m else None

    def source_status(self) -> dict:
        """Maschinenlesbarer Source-Zustand fuer Run-Receipts (kein Netzwerk, kein IO)."""
        return {
            "source": "baukultur",
            "url": _BAUKULTUR_URL,
            "status": self.last_status,
            "healthy": self.last_status in ("SUCCESS", "VALID_EMPTY"),
            "status_code": self.last_status_code,
            "error": self.last_error,
            "project_count": len(self._cached_projects),
        }

    def company_is_involved(self, company_name: str) -> bool:
        if not self._cached_companies:
            self.fetch_projects()
        name_low = (company_name or "").strip().lower()
        return any(name_low in cached.lower() for cached in self._cached_companies)
