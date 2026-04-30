"""
RSS-basierter Crawler für Startup-Exits und Funding-Meldungen (Berlin-Filter).
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Optional

import feedparser
import requests
from pydantic import BaseModel, ConfigDict

from legal_osint_tracker.config.config_loader import get_settings
from legal_osint_tracker.models.nlp_singleton import get_nlp_model
from legal_osint_tracker.pipelines.amount_extractor import AmountExtractor
from legal_osint_tracker.sources.http_retry import with_retry

logger = logging.getLogger(__name__)

BERLIN_MARKERS: tuple[str, ...] = ("Berlin", "Berliner", "Berlin-based")


class ExitEvent(BaseModel):
    """Eine extrahierte Exit- bzw. Funding-Meldung."""

    model_config = ConfigDict(frozen=True)

    company_name: str
    founders: list[str]
    exit_type: str
    exit_value_eur: Optional[float]
    acquirer: Optional[str]
    article_url: str
    published_at: datetime
    raw_text: str
    city: Optional[str]


class ExitCrawler:
    """Lädt konfigurierte RSS-Feeds und filtert Berlin-relevante Einträge."""

    def __init__(self) -> None:
        self._amounts = AmountExtractor()
        self._nlp = None

    def _nlp_model(self):
        if self._nlp is None:
            self._nlp = get_nlp_model()
        return self._nlp

    def fetch(self, max_items: int = 50) -> list[ExitEvent]:
        """Aggregiert Feed-Einträge bis ``max_items`` Treffer."""
        feeds_cfg = (get_settings().get("sources") or {}).get("exit_rss_feeds") or {}
        if not isinstance(feeds_cfg, dict):
            return []
        out: list[ExitEvent] = []
        session = requests.Session()
        session.headers.update(
            {"User-Agent": "LegalOSINT-ExitCrawler/1.0 (research; +https://example.invalid)"}
        )
        for _label, url in feeds_cfg.items():
            if not url or not str(url).startswith("http"):
                continue
            try:
                parsed = self._fetch_feed_url(session, str(url).strip())
            except Exception as e:
                logger.warning("Exit-RSS %s: %s", url, e)
                continue
            out.extend(parsed)
            if len(out) >= max_items:
                break
        return out[:max_items]

    @with_retry(max_attempts=3, base_delay_s=1.0)
    def _fetch_feed_url(self, session: requests.Session, url: str) -> list[ExitEvent]:
        """Lädt einen Feed-URL und mapped Einträge auf ``ExitEvent``."""
        r = session.get(url, timeout=25)
        r.raise_for_status()
        feed = feedparser.parse(r.content)
        events: list[ExitEvent] = []
        for e in feed.entries:
            title = (getattr(e, "title", None) or "").strip()
            summary = (getattr(e, "summary", None) or getattr(e, "description", None) or "").strip()
            link = (getattr(e, "link", None) or "").strip()
            raw = f"{title}\n{summary}"
            if not link or not self._is_berlin_relevant(raw):
                continue
            pub = self._parse_published(e)
            company = title.split("|")[0].split("–")[0].strip()[:200] or "Unbekannt"
            val = self._extract_exit_value(raw)
            founders = self._extract_founders(raw)
            exit_type = self._guess_exit_type(raw)
            acquirer = self._guess_acquirer(raw)
            city = "Berlin" if self._is_berlin_relevant(raw) else None
            events.append(
                ExitEvent(
                    company_name=company,
                    founders=founders,
                    exit_type=exit_type,
                    exit_value_eur=val,
                    acquirer=acquirer,
                    article_url=link,
                    published_at=pub,
                    raw_text=raw[:8000],
                    city=city,
                )
            )
        return events

    def _parse_published(self, entry: object) -> datetime:
        """Liest Veröffentlichungsdatum aus dem Feed-Eintrag."""
        for attr in ("published_parsed", "updated_parsed"):
            t = getattr(entry, attr, None)
            if t:
                try:
                    return datetime(*t[:6], tzinfo=timezone.utc).replace(tzinfo=None)
                except (TypeError, ValueError):
                    continue
        return datetime.now(timezone.utc).replace(tzinfo=None)

    def _guess_exit_type(self, text: str) -> str:
        """Heuristische Klassifikation der Exit-Art."""
        low = text.lower()
        if "ipo" in low or "börse" in low:
            return "IPO"
        if "unicorn" in low or "milliarden" in low or "mrd" in low:
            return "Unicorn"
        if "secondary" in low or "sekundär" in low:
            return "Secondary"
        return "Acquisition"

    def _guess_acquirer(self, text: str) -> Optional[str]:
        """Sehr grobe Übernehmer-Zeile."""
        m = re.search(
            r"(?:übernahme durch|acquired by|übernommen von)\s+([^.\n]+)",
            text,
            flags=re.IGNORECASE,
        )
        return m.group(1).strip()[:120] if m else None

    def _is_berlin_relevant(self, text: str) -> bool:
        """True, wenn einer der exakten Berlin-Marker vorkommt."""
        return any(m in text for m in BERLIN_MARKERS)

    def _extract_exit_value(self, text: str) -> Optional[float]:
        """Skaliert Beträge mit Mio./Mrd.; nutzt ``AmountExtractor`` als Basis."""
        low = text.lower()
        mult = 1.0
        if "mrd" in low or "milliarden" in low or "milliarde" in low:
            mult = 1_000_000_000.0
        elif "mio" in low or "millionen" in low or "million" in low:
            mult = 1_000_000.0
        base = self._amounts.extract(text)
        if base is None:
            return None
        if mult != 1.0 and base < 1000:
            return base * mult
        return base

    def _extract_founders(self, text: str) -> list[str]:
        """PER-Entitäten via bestehendem spaCy-Singleton (kein zweites Modell)."""
        nlp = self._nlp_model()
        doc = nlp(text[:5000])
        names: list[str] = []
        seen: set[str] = set()
        for ent in doc.ents:
            if ent.label_ != "PER":
                continue
            n = ent.text.strip()
            if len(n) < 3:
                continue
            key = n.lower()
            if key in seen:
                continue
            seen.add(key)
            names.append(n)
        return names[:10]
