"""
Google Dork Crawler — LinkedIn-Profile und E-Mails via Google-Suche.
Ersetzt die DDG-basierten Crawler die von DDG geblockt werden.
Google hat hoehere Rate-Limits und blockt seltener.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup

from legal_osint_tracker.sources.http_retry import with_retry

logger = logging.getLogger(__name__)

_TIMEOUT_SEC = 20
_DELAY_SEC = 8.0
_DB_PATH = Path(__file__).resolve().parent.parent.parent / "buyer_leads.db"

_GOOGLE_SEARCH_URL = "https://www.google.com/search"

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


class GoogleDorkResult:
    __slots__ = ("url", "title", "snippet", "found_at")

    def __init__(self, url: str = "", title: str = "", snippet: str = "") -> None:
        self.url = url
        self.title = title
        self.snippet = snippet
        self.found_at = datetime.now(timezone.utc).isoformat()


class GoogleDorkCrawler:
    """Google Dork Suche fuer LinkedIn-Profile und E-Mail-Adressen."""

    def __init__(self) -> None:
        self._session: Optional[requests.Session] = None

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update(
                {
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/125.0.0.0 Safari/537.36"
                    ),
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7",
                }
            )
        return self._session

    @with_retry(max_attempts=2, base_delay_s=5.0, max_delay_s=30.0)
    def search(self, query: str, max_results: int = 10) -> list[GoogleDorkResult]:
        """Google-Suche ausfuehren und Ergebnisse parsen."""
        results: list[GoogleDorkResult] = []
        try:
            params = {"q": query, "num": min(max_results, 10), "hl": "de"}
            resp = self.session.get(
                _GOOGLE_SEARCH_URL, params=params, timeout=_TIMEOUT_SEC
            )
            if resp.status_code != 200:
                logger.debug("Google search returned %d", resp.status_code)
                return results
        except Exception as exc:
            logger.debug("Google search failed: %s", exc)
            return results

        soup = BeautifulSoup(resp.text, "html.parser")

        # Google Suchergebnisse parsen (mehrere moegliche Selektoren)
        for selector in (
            "div.g",
            "div[data-sokoban-container]",
            "div.MjjYud",
            "div.Gx5Zad",
        ):
            for div in soup.select(selector):
                url = ""
                title = ""
                snippet = ""

                # Link
                a_tag = div.find("a", href=True)
                if a_tag:
                    href = a_tag["href"]
                    if href.startswith("/url?q="):
                        parsed = urllib.parse.parse_qs(
                            urllib.parse.urlparse(href).query
                        )
                        url = parsed.get("q", [""])[0]
                    elif href.startswith("http"):
                        url = href

                # Title
                h3 = div.find("h3")
                if h3:
                    title = h3.get_text(strip=True)

                # Snippet
                snippet_div = div.find(
                    class_=lambda c: c and ("VwiC3b" in c or "lEBKkf" in c)
                )
                if snippet_div:
                    snippet = snippet_div.get_text(strip=True)

                if url:
                    results.append(
                        GoogleDorkResult(url=url, title=title, snippet=snippet)
                    )

        return results[:max_results]

    def search_linkedin(
        self, gf_name: str, firmenname: str = "", max_results: int = 5
    ) -> list[GoogleDorkResult]:
        """Google-Suche nach LinkedIn-Profilen."""
        query_parts = ["site:linkedin.com/in/"]
        if gf_name:
            query_parts.append(f'"{gf_name}"')
        if firmenname:
            query_parts.append(f'"{firmenname}"')
        query = " ".join(query_parts)
        return self.search(query, max_results=max_results)

    def search_emails(
        self, firmenname: str, domain: str = "", max_results: int = 10
    ) -> list[GoogleDorkResult]:
        """Google-Suche nach E-Mail-Adressen."""
        if domain:
            query = f'"{firmenname}" "@{domain}" email kontakt'
        else:
            query = f'"{firmenname}" email kontakt impressum'

        results = self.search(query, max_results=max_results)
        found_emails: list[GoogleDorkResult] = []

        for r in results:
            emails = _EMAIL_RE.findall(r.snippet)
            for email in emails:
                email = email.strip().lower()
                skip = (
                    "noreply",
                    "no-reply",
                    "no_reply",
                    "example",
                    "test@",
                    "admin@localhost",
                )
                if not any(s in email for s in skip):
                    found_emails.append(
                        GoogleDorkResult(
                            url=r.url, title=email, snippet=f"Google Dork: {query}"
                        )
                    )

        return found_emails[:max_results]


def ensure_dork_columns(db_path: Path | None = None) -> None:
    """Stellt sicher dass die Google-Dork-Spalten existieren."""
    path = db_path or _DB_PATH
    with sqlite3.connect(str(path)) as conn:
        existing = {
            r[1] for r in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()
        }
        for col, col_type in [
            ("google_linkedin_urls", "TEXT"),
            ("google_discovered_emails", "TEXT"),
        ]:
            if col not in existing:
                conn.execute(f"ALTER TABLE buyer_leads ADD COLUMN {col} {col_type}")
        conn.commit()


def backfill_google_dorks(db_path: Path | None = None, dry_run: bool = False) -> dict:
    """
    Google Dork Backfill: LinkedIn-Profile + E-Mails fuer alle Leads mit GF-Namen.
    """
    path = db_path or _DB_PATH
    ensure_dork_columns(path)

    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row

    rows = conn.execute("""
        SELECT register_nr, firmenname, geschaeftsfuehrer, website FROM buyer_leads
        WHERE geschaeftsfuehrer IS NOT NULL AND geschaeftsfuehrer != ''
        AND (is_natural_person IS NULL OR is_natural_person = 0)
        ORDER BY firmenname
    """).fetchall()
    conn.close()

    crawler = GoogleDorkCrawler()
    stats = {"total": len(rows), "linkedin": 0, "emails": 0}

    logger.info("Google Dork Backfill: %d Leads mit GF...", len(rows))
    for i, row in enumerate(rows):
        register_nr = row["register_nr"] or ""
        firmenname = str(row["firmenname"] or "")
        gf_name = str(row["geschaeftsfuehrer"] or "")
        website = str(row["website"] or "")

        # Extract domain from website for email search
        domain = ""
        if website:
            try:
                parsed = urllib.parse.urlparse(
                    website if website.startswith("http") else f"https://{website}"
                )
                domain = (parsed.netloc or "").replace("www.", "")
            except Exception:
                pass

        li_results = crawler.search_linkedin(gf_name, firmenname, max_results=3)
        email_results = crawler.search_emails(firmenname, domain, max_results=5)

        li_urls = [r.url for r in li_results if r.url] if li_results else []
        emails = [r.title for r in email_results if r.title] if email_results else []

        if li_urls:
            stats["linkedin"] += 1
            logger.info(
                "Google Dork [%d/%d] LinkedIn: %s -> %d Profile",
                i + 1,
                len(rows),
                firmenname[:40],
                len(li_urls),
            )
        if emails:
            stats["emails"] += 1
            logger.info(
                "Google Dork [%d/%d] Emails: %s -> %s",
                i + 1,
                len(rows),
                firmenname[:40],
                emails,
            )

        if not dry_run and register_nr and (li_urls or emails):
            conn = sqlite3.connect(str(path))
            import json as _json

            conn.execute(
                "UPDATE buyer_leads SET google_linkedin_urls = ?, google_discovered_emails = ? WHERE register_nr = ?",
                (
                    _json.dumps(li_urls, ensure_ascii=False) if li_urls else "",
                    _json.dumps(emails, ensure_ascii=False) if emails else "",
                    register_nr,
                ),
            )
            conn.commit()
            conn.close()

        time.sleep(_DELAY_SEC)

    logger.info(
        "Google Dork fertig: %d leads, %d LinkedIn, %d Emails",
        stats["total"],
        stats["linkedin"],
        stats["emails"],
    )
    return stats
