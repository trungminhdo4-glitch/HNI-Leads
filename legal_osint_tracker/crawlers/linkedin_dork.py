"""LinkedIn Dork Crawler — Google/DDG Suche nach GF-Profilen via site:linkedin.com.

Kein Login, keine API — nur oeffentliche Suchergebnisse.
"""

from __future__ import annotations

import logging
import re
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Optional

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

_TIMEOUT = 20
_REQUEST_DELAY = 10.0
_MAX_RESULTS = 5

_LINKEDIN_PROFILE_RE = re.compile(
    r"linkedin\.com/in/([a-zA-Z0-9%\-]+)",
    re.IGNORECASE,
)

_DDG_SEARCH_URL = "https://html.duckduckgo.com/html/"


class LinkedInProfile:
    __slots__ = ("name", "profil_url", "position", "company", "found_at")

    def __init__(
        self,
        name: str = "",
        profil_url: str = "",
        position: str = "",
        company: str = "",
    ) -> None:
        self.name = name.strip()
        self.profil_url = profil_url.strip()
        self.position = position.strip()
        self.company = company.strip()
        self.found_at = datetime.now(timezone.utc).isoformat()


class LinkedInDorkCrawler:
    """Durchsucht DDG nach LinkedIn-Profilen anhand GF-Name + Firma."""

    def __init__(self) -> None:
        self._session: Optional[requests.Session] = None

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update(
                {
                    "User-Agent": "Mozilla/5.0 (compatible; HNI-Research/1.0)",
                    "Accept-Language": "de-DE,de;q=0.9",
                }
            )
        return self._session

    def search_gf(self, gf_name: str, firmenname: str) -> list[LinkedInProfile]:
        results: list[LinkedInProfile] = []

        gf = (gf_name or "").strip()
        firm = (firmenname or "").strip()
        if not gf or not firm:
            return results
        if len(gf) < 4:
            return results

        query = f'site:linkedin.com/in/ "{gf}" "{firm}"'
        try:
            params = {"q": query}
            resp = self.session.post(_DDG_SEARCH_URL, data=params, timeout=_TIMEOUT)
            if resp.status_code != 200:
                return results

            soup = BeautifulSoup(resp.text, "html.parser")
            for result in soup.select(".result, .web-result, .result__body"):
                text = result.get_text(" ", strip=True)
                url_tag = result.find("a", class_="result__a") or result.find("a")
                url = str(url_tag.get("href", "")) if url_tag else ""
                if not url or "linkedin.com/in/" not in str(url).lower():
                    continue

                clean_url = urllib.parse.urljoin(resp.url, url)
                if "://" not in clean_url:
                    clean_url = f"https://{clean_url}"

                slug = _extract_slug(clean_url)
                name = gf
                position = ""
                if " | LinkedIn" in text:
                    name = text.split(" | LinkedIn")[0].strip()[:60]
                pos_match = re.search(
                    r"(?:at|bei)\s+([\w\säöüßÄÖÜ&\-,.]{3,60})", text, re.IGNORECASE
                )
                if pos_match:
                    position = pos_match.group(1).strip()

                results.append(
                    LinkedInProfile(
                        name=name,
                        profil_url=clean_url,
                        position=position,
                        company=firm,
                    )
                )

            if not results:
                for m in _LINKEDIN_PROFILE_RE.finditer(resp.text):
                    slug = m.group(1)
                    clean_url = f"https://www.linkedin.com/in/{slug}"
                    results.append(
                        LinkedInProfile(
                            name=gf,
                            profil_url=clean_url,
                            company=firm,
                        )
                    )

            logger.info(
                "LinkedIn Dork: %d Profile fuer %s (%s)",
                len(results),
                gf,
                firm,
            )
            return results[:_MAX_RESULTS]
        except Exception as exc:
            logger.debug("LinkedIn Dork Fehler: %s", exc)
            return results


def _extract_slug(url: str) -> str:
    m = _LINKEDIN_PROFILE_RE.search(url)
    return m.group(1) if m else ""
