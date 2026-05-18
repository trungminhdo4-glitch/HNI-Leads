"""Handelsregister-Bekanntmachungen — Gesellschafterlisten via PDF-Parsing.

Keine externen PDF-Bibliotheken: raw byte parsing.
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

_TIMEOUT = 30
_REQUEST_DELAY = 3.0
_SEARCH_URL = "https://www.handelsregisterbekanntmachungen.de/suche.php"

_GESELLSCHAFTER_KEYWORDS = (
    "gesellschafterliste",
    "liste der gesellschafter",
    "gesellschafter",
    "shareholder",
)

_PDF_LINK_PATTERN = re.compile(r'<a[^>]+href=["\']([^"\']+\.pdf)["\']', re.IGNORECASE)

_GESELLSCHAFTER_NAME_RE = re.compile(
    r"(?:Gesellschafter|Gesellschafterin|Kommanditist|Komplementär)\s*:?\s*([A-ZÄÖÜ][\w\säöüß\-,.&]+?)(?:\s*,\s*[\d.,]+\s*(?:EUR|€)|$)",
    re.IGNORECASE,
)
_PERSON_ANTEIL_RE = re.compile(
    r"([A-ZÄÖÜ][\w\säöüß\-,.&]{3,60}?)\s*[:\-,]?\s*([\d.,]+)\s*(?:EUR|€)",
    re.IGNORECASE,
)
_STAMMKAPITAL_RE = re.compile(
    r"(?:Stammkapital|Kommanditkapital|Hafteinlage)\s*:?\s*([\d.,]+)\s*(?:EUR|€)",
    re.IGNORECASE,
)
_BUSINESS_REGISTER_RE = re.compile(
    r"(?:HR[AB]\s*\d+|HRA\s*\d+|HRB\s*\d+)",
    re.IGNORECASE,
)


class GesellschafterRecord:
    __slots__ = ("name", "anteil", "einlage", "quelle_url", "gefunden_am")

    def __init__(
        self,
        name: str,
        anteil: str = "",
        einlage: str = "",
        quelle_url: str = "",
    ) -> None:
        self.name = name.strip()
        self.anteil = anteil.strip()
        self.einlage = einlage.strip()
        self.quelle_url = quelle_url
        self.gefunden_am = datetime.now(timezone.utc).isoformat()


def _extract_text_from_pdf_bytes(data: bytes) -> str:
    """Rohtext-Extraktion aus PDF-Bytes ohne externe Bibliotheken.

    Handelsregister-PDFs sind meist einfache Text-PDFs ohne starke Kompression.
    Extrahiert lesbare ASCII/UTF-8-Fragmente.
    """
    text = ""
    try:
        decoded = data.decode("latin-1", errors="ignore")
    except Exception:
        return ""

    for match in re.finditer(rb"\((.*?)\)", data):
        try:
            fragment = match.group(1).decode("latin-1", errors="ignore")
            if len(fragment) > 3 and not fragment.startswith("D:"):
                text += fragment + "\n"
        except Exception:
            continue

    text += _extract_text_from_streams(data)
    if len(text) < 50:
        text += " ".join(re.findall(r"[\wäöüßÄÖÜ€.,%;:\-()/\s]{5,}", decoded))
    return text[:50000]


def _extract_text_from_streams(data: bytes) -> str:
    """Extrahiert Text aus PDF-Stream-Objekten (zwischen 'stream' und 'endstream')."""
    chunks = []
    for match in re.finditer(rb"stream\s*\n(.*?)endstream", data, re.DOTALL):
        try:
            chunk = match.group(1)
            text = _deflate_decode(chunk)
            if text:
                chunks.append(text)
        except Exception:
            continue
    return "\n".join(chunks)


def _deflate_decode(data: bytes) -> str:
    """Versucht zlib-Dekomprimierung (FlateDecode)."""
    import zlib

    try:
        decoded = zlib.decompress(data)
        return decoded.decode("latin-1", errors="ignore")
    except Exception:
        pass
    try:
        decoded = zlib.decompress(data, -15)
        return decoded.decode("latin-1", errors="ignore")
    except Exception:
        return ""


def _parse_gesellschafter(text: str, quelle_url: str) -> list[GesellschafterRecord]:
    """Extrahiert Gesellschafter-Daten aus PDF-Text."""
    results: list[GesellschafterRecord] = []
    seen: set[str] = set()

    for m in _PERSON_ANTEIL_RE.finditer(text):
        name = m.group(1).strip()
        anteil = m.group(2).strip()
        key = f"{name}|{anteil}"
        if key in seen or len(name) < 4:
            continue
        seen.add(key)
        if name.lower() not in (
            "stammkapital",
            "kommanditkapital",
            "haftsumme",
            "euro",
            "eur",
        ):
            results.append(
                GesellschafterRecord(name=name, anteil=anteil, quelle_url=quelle_url)
            )

    if not results:
        for m in _GESELLSCHAFTER_NAME_RE.finditer(text):
            name = m.group(1).strip()
            if name in seen or len(name) < 4:
                continue
            seen.add(name)
            if name.lower() not in ("stammkapital", "kommanditkapital"):
                results.append(GesellschafterRecord(name=name, quelle_url=quelle_url))

    return results


class HRBekanntmachungenCrawler:
    """Durchsucht handelsregisterbekanntmachungen.de nach Gesellschafterlisten-PDFs."""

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
                    "Accept": "text/html,application/pdf",
                }
            )
        return self._session

    def search_gesellschafter(
        self, register_nr: str, firmenname: str = ""
    ) -> list[GesellschafterRecord]:
        results: list[GesellschafterRecord] = []

        search_term = (register_nr or firmenname or "").strip()
        if not search_term:
            return results
        if len(search_term) < 3:
            return results

        try:
            params = {"suchbegriff": search_term}
            resp = self.session.get(_SEARCH_URL, params=params, timeout=_TIMEOUT)
            if resp.status_code != 200:
                return results

            soup = BeautifulSoup(resp.text, "html.parser")
            pdf_urls: set[str] = set()

            for link in soup.find_all("a", href=True):
                href = str(link.get("href", ""))
                if href.lower().endswith(".pdf"):
                    abs_url = urllib.parse.urljoin(resp.url, href)
                    pdf_urls.add(abs_url)

            if not pdf_urls:
                for m in _PDF_LINK_PATTERN.finditer(resp.text):
                    abs_url = urllib.parse.urljoin(resp.url, m.group(1))
                    pdf_urls.add(abs_url)

            logger.info(
                "HR-Bekanntmachungen: %d PDFs fuer %s gefunden.",
                len(pdf_urls),
                search_term,
            )

            for pdf_url in sorted(pdf_urls)[:5]:
                try:
                    time.sleep(_REQUEST_DELAY)
                    pdf_resp = self.session.get(pdf_url, timeout=_TIMEOUT)
                    if pdf_resp.status_code != 200:
                        continue
                    text = _extract_text_from_pdf_bytes(pdf_resp.content)
                    if not text:
                        continue

                    g_list = _parse_gesellschafter(text, pdf_url)
                    if not g_list:
                        continue

                    logger.info(
                        "HR-Bekanntmachungen: %d Gesellschafter in %s",
                        len(g_list),
                        pdf_url[:80],
                    )
                    results.extend(g_list)
                except Exception as exc:
                    logger.debug(
                        "HR-Bekanntmachungen PDF-Fehler %s: %s",
                        pdf_url[:80],
                        exc,
                    )
        except Exception as exc:
            logger.debug("HR-Bekanntmachungen Suche fehlgeschlagen: %s", exc)

        deduped: list[GesellschafterRecord] = []
        seen_names: set[str] = set()
        for g in results:
            if g.name.lower() not in seen_names:
                seen_names.add(g.name.lower())
                deduped.append(g)
        return deduped
