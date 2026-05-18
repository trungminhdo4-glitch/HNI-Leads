"""
theHarvester Wrapper — Diskrete E-Mail-Entdeckung via oeffentliche Suchmaschinen.
Keine aggressive Bruteforce. Nur Google/Bing Custom Search + DDG.
"""

from __future__ import annotations

import logging
import re
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Optional

import requests

logger = logging.getLogger(__name__)

_TIMEOUT_SEC = 15
_REQUEST_DELAY_SEC = 8.0

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


class HarvesterResult:
    def __init__(self, email: str, source: str, domain: str) -> None:
        self.email = email.strip().lower()
        self.source = source
        self.domain = domain
        self.found_at = datetime.now(timezone.utc).isoformat()

    def __repr__(self) -> str:
        return f"HarvesterResult(email={self.email}, source={self.source})"


class EmailHarvester:
    """
    Sucht nach oeffentlichen E-Mails fuer eine Domain/Company.
    Nutzt DuckDuckGo HTML-Suche (kein API-Key noetig).
    """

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

    def harvest(
        self, company_name: str, website: str = "", max_results: int = 20
    ) -> list[HarvesterResult]:
        name = (company_name or "").strip()
        domain = self._domain_from_website(website) if website else ""
        if not name:
            return []

        emails: dict[str, HarvesterResult] = {}
        queries = [
            f'"{name}" email kontakt',
            f"site:{domain} email" if domain else "",
            f'"{name}" "@{domain.split(".")[0]}"' if domain else "",
            f"{name} impressum email",
        ]

        for query in queries:
            if not query:
                continue
            found = self._search_ddg(query, name)
            for email, source in found:
                if email not in emails:
                    emails[email] = HarvesterResult(email, source, domain or name)
            time.sleep(_REQUEST_DELAY_SEC)

        return list(emails.values())[:max_results]

    def _search_ddg(self, query: str, company: str) -> list[tuple[str, str]]:
        try:
            url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"
            resp = self.session.get(url, timeout=_TIMEOUT_SEC)
            resp.raise_for_status()
        except Exception as exc:
            logger.debug("DDG search failed: %s", exc)
            return []

        emails: list[tuple[str, str]] = []
        for m in _EMAIL_RE.finditer(resp.text):
            email = m.group(0).strip().lower()
            common = (
                "noreply",
                "no-reply",
                "no_reply",
                "example",
                "test@",
                "admin@localhost",
            )
            if any(skip in email for skip in common):
                continue
            emails.append((email, f"ddg:{query}"))

        return emails

    @staticmethod
    def _domain_from_website(url: str) -> str:
        if not url:
            return ""
        url = url.strip()
        if not url.startswith("http"):
            url = f"https://{url}"
        try:
            parsed = urllib.parse.urlparse(url)
            return parsed.netloc or parsed.hostname or ""
        except Exception:
            return ""
