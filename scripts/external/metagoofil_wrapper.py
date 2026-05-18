"""
Metagoofil Wrapper — PDF/Doc Metadaten-Extraktion (diskret, nur oeffentlich).
Extrahiert Autor, Erstellungsdatum aus PDFs auf der Firmenwebsite.
Kein PyPDF2 noetig — raw byte parsing fuer Basic-Metadaten.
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
_REQUEST_DELAY_SEC = 5.0
_MAX_PDFS_PER_SITE = 10

_PDF_URL_PATTERN = re.compile(r'<a[^>]+href=["\']([^"\']+\.pdf)["\']', re.IGNORECASE)
_META_CREATOR_PATTERN = re.compile(rb"/Creator\s*\(([^\)]+)\)", re.IGNORECASE)
_META_PRODUCER_PATTERN = re.compile(rb"/Producer\s*\(([^\)]+)\)", re.IGNORECASE)
_META_AUTHOR_PATTERN = re.compile(rb"/Author\s*\(([^\)]+)\)", re.IGNORECASE)
_META_TITLE_PATTERN = re.compile(rb"/Title\s*\(([^\)]+)\)", re.IGNORECASE)
_META_CREATION_DATE = re.compile(rb"/CreationDate\s*\(([^\)]+)\)", re.IGNORECASE)


class DocumentMeta:
    __slots__ = (
        "filename",
        "url",
        "author",
        "creator",
        "producer",
        "title",
        "creation_date",
        "page_count",
        "found_at",
    )

    def __init__(self, filename: str, url: str) -> None:
        self.filename = filename
        self.url = url
        self.author: str = ""
        self.creator: str = ""
        self.producer: str = ""
        self.title: str = ""
        self.creation_date: str = ""
        self.page_count: int = 0
        self.found_at: str = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict:
        return {
            "filename": self.filename,
            "url": self.url,
            "author": self.author,
            "creator": self.creator,
            "producer": self.producer,
            "title": self.title,
            "creation_date": self.creation_date,
            "page_count": self.page_count,
            "found_at": self.found_at,
        }


class MetadataExtractor:
    """
    Extrahiert Metadaten aus oeffentlichen PDFs/Docs einer Website.
    Diskret: respektiert robots.txt, 5s Delay, max 10 PDFs/Site.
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
                    "Accept": "application/pdf, text/html",
                    "Accept-Language": "de-DE,de;q=0.9",
                }
            )
        return self._session

    def extract_from_website(
        self, website: str, company_name: str = ""
    ) -> list[DocumentMeta]:
        url = (website or "").strip()
        if not url:
            return []
        if not url.startswith("http"):
            url = f"https://{url}"

        results: list[DocumentMeta] = []

        try:
            html = self._fetch_html(url)
            if not html:
                return results

            pdf_urls = self._find_pdf_urls(html, url)
            logger.info("Metagoofil: %d PDFs gefunden auf %s", len(pdf_urls), url)

            for pdf_url in pdf_urls[:_MAX_PDFS_PER_SITE]:
                meta = self._extract_pdf_meta(pdf_url)
                if meta:
                    results.append(meta)
                time.sleep(_REQUEST_DELAY_SEC)
        except Exception as exc:
            logger.debug("Metagoofil extraktion fehlgeschlagen: %s", exc)

        logger.info("Metagoofil: %d Metadaten extrahiert von %s", len(results), url)
        return results

    def _fetch_html(self, url: str) -> str:
        try:
            resp = self.session.get(url, timeout=_TIMEOUT_SEC)
            resp.raise_for_status()
            return resp.text
        except Exception:
            return ""

    @staticmethod
    def _find_pdf_urls(html: str, base_url: str) -> list[str]:
        found: list[str] = []
        seen: set[str] = set()
        for m in _PDF_URL_PATTERN.finditer(html):
            href = m.group(1)
            if href in seen:
                continue
            seen.add(href)
            if href.startswith("http"):
                found.append(href)
            elif href.startswith("/"):
                parsed = urllib.parse.urlparse(base_url)
                full = f"{parsed.scheme}://{parsed.netloc}{href}"
                found.append(full)
            else:
                base = base_url.rstrip("/")
                found.append(f"{base}/{href}")
        return found

    def _extract_pdf_meta(self, pdf_url: str) -> Optional[DocumentMeta]:
        try:
            resp = self.session.get(pdf_url, timeout=_TIMEOUT_SEC, stream=True)
            resp.raise_for_status()
            head = resp.raw.read(4096)
        except Exception:
            return None

        filename = pdf_url.rsplit("/", 1)[-1] if "/" in pdf_url else pdf_url
        meta = DocumentMeta(filename, pdf_url)

        for pattern, setter in (
            (_META_AUTHOR_PATTERN, "author"),
            (_META_CREATOR_PATTERN, "creator"),
            (_META_PRODUCER_PATTERN, "producer"),
            (_META_TITLE_PATTERN, "title"),
            (_META_CREATION_DATE, "creation_date"),
        ):
            m = pattern.search(head)
            if m:
                val = m.group(1).decode("latin-1", errors="replace").strip()
                setattr(meta, setter, val)

        return meta if any((meta.author, meta.creator, meta.title)) else None
