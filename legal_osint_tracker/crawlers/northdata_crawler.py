"""NorthData Crawler — Firmenverflechtungen, Gesellschafter, Beteiligungen.

Schreibt JSON in buyer_leads.northdata_shareholders (Spalte existiert bereits).
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Optional

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

_TIMEOUT = 30
_REQUEST_DELAY = 8.0

_SHAREHOLDER_RE = re.compile(
    r"([\w\säöüßÄÖÜ&\-,.]{3,80}?)\s*[:\-,]?\s*(?:([\d.,]+)\s*(?:%|Prozent))",
    re.IGNORECASE,
)

_NETWORK_RE = re.compile(
    r"(?:verbunden\s*(?:mit|durch)|Beteiligung\s*(?:an|von)|Gesellschafter\s*(?:von|bei))\s*([\w\säöüßÄÖÜ&\-,.]{3,80})",
    re.IGNORECASE,
)

_CAPITAL_RE = re.compile(
    r"(?:Stammkapital|Kapital)\s*:?\s*([\d.,]+)\s*(?:EUR|€)",
    re.IGNORECASE,
)


class NorthDataCrawler:
    """Durchsucht northdata.de nach Firmenprofilen und extrahiert Gesellschafter/Netzwerk."""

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
                    "Accept": "text/html,application/xhtml+xml",
                }
            )
        return self._session

    def search(self, firmenname: str, sitz: str = "") -> dict:
        query = f"{firmenname} {sitz}".strip()
        if not query:
            return {}
        url = _build_search_url(query)

        try:
            resp = self.session.get(url, timeout=_TIMEOUT, allow_redirects=True)
            if resp.status_code != 200:
                logger.debug("NorthData: HTTP %d fuer %s", resp.status_code, firmenname)
                return {}
            if _detect_block(resp.text):
                logger.debug("NorthData: Anti-Scraping erkannt fuer %s", firmenname)
                return {}
            data = _parse_profile(resp.text)
            if data:
                logger.info(
                    "NorthData: %d Shareholder fuer %s",
                    len(data.get("shareholders", [])),
                    firmenname,
                )
            return data
        except Exception as exc:
            logger.debug("NorthData: Fehler fuer %s: %s", firmenname, exc)
            return {}

    def fetch_and_persist(
        self, firmenname: str, register_nr: str, sitz: str = "", db_path: str = ""
    ) -> dict:
        data = self.search(firmenname, sitz)
        if not data:
            return {}
        time.sleep(_REQUEST_DELAY)
        json_str = json.dumps(data, ensure_ascii=False)
        if db_path:
            import sqlite3

            with sqlite3.connect(db_path) as conn:
                conn.execute(
                    "UPDATE buyer_leads SET northdata_shareholders=?, zuletzt_aktualisiert=? WHERE register_nr=?",
                    (json_str, datetime.now(timezone.utc).isoformat(), register_nr),
                )
                conn.commit()
        return data


def _build_search_url(query: str) -> str:
    import urllib.parse

    slug = urllib.parse.quote_plus(query.strip().lower().replace(" ", "-")[:120])
    return f"https://www.northdata.de/{slug}"


_BLOCK_INDICATORS = (
    "captcha",
    "verify you are human",
    "access denied",
    "403 forbidden",
    "bitte bestätigen",
    "sicherheitsabfrage",
)


def _detect_block(html: str) -> bool:
    low = html.lower()
    return any(ind in low for ind in _BLOCK_INDICATORS)


def _parse_profile(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text("\n", strip=True)

    shareholders: list[dict] = []
    for m in _SHAREHOLDER_RE.finditer(text):
        name = m.group(1).strip()
        pct = m.group(2).strip() if m.group(2) else ""
        if len(name) < 4 or len(name) > 80:
            continue
        if name.lower() in ("stammkapital", "kapital", "euro", "eur", "prozent"):
            continue
        shareholders.append({"name": name, "share": pct})

    network: list[str] = []
    for m in _NETWORK_RE.finditer(text):
        name = m.group(1).strip()
        if 4 <= len(name) <= 80 and name.lower() not in ("stammkapital", "kapital"):
            network.append(name)

    capital = ""
    cm = _CAPITAL_RE.search(text)
    if cm:
        capital = cm.group(1).strip()

    result: dict = {}
    if shareholders:
        result["shareholders"] = shareholders
    if network:
        result["related_companies"] = list(dict.fromkeys(network))
    if capital:
        result["capital_eur"] = capital
    if result:
        result["searched_at"] = datetime.now(timezone.utc).isoformat()

    return result
