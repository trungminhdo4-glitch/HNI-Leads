"""
ImmoScout24-Suchanfragen per RSS; baut auf ``feedparser`` (wie ``rss_reader``) auf.
"""

from __future__ import annotations

import html as html_mod
import logging
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Optional
from xml.sax.saxutils import unescape

import feedparser
from pydantic import BaseModel, ConfigDict

from legal_osint_tracker.config.config_loader import get_settings
from legal_osint_tracker.pipelines.amount_extractor import AmountExtractor
from legal_osint_tracker.pipelines.luxury_scorer import extract_bezirk

logger = logging.getLogger(__name__)

IMMOSCOUT_RSS_URLS: tuple[str, ...] = (
    "https://www.immobilienscout24.de/rss/suchanfragen.rss",
)


def _immoscout_feed_urls() -> list[str]:
    """Kombination aus ``sources.immoscout_rss_urls`` in YAML und Standard-Feeds."""
    s = (get_settings().get("sources") or {}) or {}
    raw = s.get("immoscout_rss_urls")
    if isinstance(raw, list) and raw:
        return [str(u).strip() for u in raw if str(u).strip()]
    return list(IMMOSCOUT_RSS_URLS)


def _email_hint(blob: str) -> Optional[str]:
    m = re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", blob or "")
    return m.group(0) if m else None


def _fallback_price_eur(text: str) -> float | None:
    """Ergänzt ``AmountExtractor`` um typische deutsche Tausender-Beträge mit Euro/€."""
    m = re.search(
        r"((?:\d{1,3}\.)+\d{3})(?:,(\d{1,2}))?\s*(?:€|Euro|EUR)",
        text,
        re.I,
    )
    if not m:
        return None
    try:
        v = float(m.group(1).replace(".", ""))
        if m.lastindex and m.group(2) is not None and str(m.group(2)).isdigit():
            v += int(m.group(2)) / 100.0
    except (ValueError, TypeError, AttributeError):
        return None
    return v


def _tel_hint(blob: str) -> Optional[str]:
    m = re.search(
        r"(?:Tel|Telefon|Telefonnummer|Mobil|Handy)\s*[:\s]*([+()\d][\d\s\-/()]{5,30})",
        blob or "",
        re.I,
    )
    return m.group(1).strip() if m else None


def _parse_published(entry: Any) -> datetime:
    for attr in ("published", "updated", "created"):
        s = getattr(entry, attr, None)
        if s and isinstance(s, str) and s.strip():
            try:
                d = parsedate_to_datetime(s)
                n = d.replace(tzinfo=None) if d.tzinfo is not None else d
                return n
            except (TypeError, ValueError, OverflowError):
                continue
    if hasattr(entry, "published_parsed") and entry.published_parsed:
        t = entry.published_parsed
        return datetime(t[0], t[1], t[2])
    return datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None)


class ImmoscoutLead(BaseModel):
    """Eine Zeile aus einem ImmoScout-RSS-Entry."""

    model_config = ConfigDict(frozen=True)

    url: str
    title: str
    description: str
    price_eur: float | None
    bezirk: str | None
    contact_hint: str | None
    published_at: datetime
    raw_text: str


class ImmoscoutRSSCrawler:
    """Holt Anzeigen/Gesuch-Hinweise aus der RSS-Feed-Liste in ``settings``."""

    def __init__(self, request_delay_seconds: float = 2.0) -> None:
        self._delay = request_delay_seconds
        self._amounts = AmountExtractor()

    def fetch(self, max_items: int = 100) -> list[ImmoscoutLead]:
        """Liest konfigurierbare Feeds, maximal ``max_items`` Einträge gesamt."""
        urls = _immoscout_feed_urls()
        out: list[ImmoscoutLead] = []
        for url in urls:
            if len(out) >= max_items:
                break
            try:
                time.sleep(self._delay)
                feed = feedparser.parse(url)
            except Exception as e:
                logger.warning("ImmoScout RSS: Feed %s fehlgeschlagen: %s", url, e)
                continue
            for entry in getattr(feed, "entries", []) or []:
                if len(out) >= max_items:
                    break
                try:
                    lead = self._entry_to_lead(entry, feed_url=url)
                except Exception:
                    logger.debug("RSS-Entry übersprungen", exc_info=True)
                    continue
                out.append(lead)
        return out

    def _entry_to_lead(self, entry: Any, *, feed_url: str) -> ImmoscoutLead:
        """Mapt einen feedparser-Entry auf ``ImmoscoutLead``."""
        title = str(getattr(entry, "title", "") or "").strip() or "Ohne Titel"
        link = str(getattr(entry, "link", "") or feed_url)
        desc_raw = str(getattr(entry, "summary", "") or getattr(entry, "description", "") or "")
        desc = html_mod.unescape(unescape(re.sub(r"<[^>]+>", " ", desc_raw)))
        desc = re.sub(r"\s+", " ", desc).strip()
        title = html_mod.unescape(title)
        raw_text = f"{title}\n{desc}".strip()
        pr = self._amounts.extract(raw_text)
        if pr is None:
            pr = _fallback_price_eur(raw_text)
        bez = extract_bezirk(raw_text)
        ch = _email_hint(raw_text) or _tel_hint(raw_text) or None
        pub = _parse_published(entry)
        return ImmoscoutLead(
            url=link,
            title=title,
            description=desc,
            price_eur=pr,
            bezirk=bez,
            contact_hint=ch,
            published_at=pub,
            raw_text=raw_text,
        )
