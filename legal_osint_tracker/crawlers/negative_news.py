"""
Negativ-News Crawler — Risiko-Indikator aus RSS-Feeds.
Quellen: Handelsblatt, Süddeutsche, Tagesspiegel, Google News RSS.
Low-Compute: Kein Playwright, reines RSS/requests.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import feedparser
import requests
from pydantic import BaseModel, ConfigDict, Field

from legal_osint_tracker.sources.http_retry import with_retry

logger = logging.getLogger(__name__)

_TIMEOUT_SEC = 15
_REQUEST_DELAY_SEC = 3.0

_RISK_KEYWORDS: tuple[str, ...] = (
    "insolvenz",
    "insolvent",
    "insolvenzantrag",
    "insolvenzverfahren",
    "klage",
    "verklagt",
    "schadensersatz",
    "skandal",
    "betrug",
    "untersuchung",
    "ermittlung",
    "geldstrafe",
    "bußgeld",
    "strafe",
    "entlassung",
    "massenentlassung",
    "stellenabbau",
    "verlust",
    "verluste",
    "roten zahlen",
    "rücktritt",
    "zurückgetreten",
    "abberufen",
    "durchsuchung",
    "razzia",
    "staatsanwaltschaft",
    "krise",
    "sanierung",
    "restrukturierung",
)

_NEGATIVE_KEYWORDS: tuple[str, ...] = (
    "negativ",
    "schlecht",
    "kritik",
    "vorwurf",
    "vorwürfe",
    "probleme",
    "schwierigkeiten",
    "einbruch",
    "rückgang",
)


class NewsArticle(BaseModel):
    """Ein Nachrichtenartikel mit Risiko-Relevanz."""

    model_config = ConfigDict(frozen=True)

    title: str
    url: str
    published_at: Optional[datetime] = None
    source: str = ""
    snippet: str = ""
    risk_score: float = 0.0
    matched_risk_keywords: list[str] = Field(default_factory=list)


_RSS_FEEDS: dict[str, str] = {
    "handelsblatt": "https://www.handelsblatt.com/contentexport/feed/top-themen",
    "sueddeutsche": "https://rss.sueddeutsche.de/rss/Topthemen",
    "tagesspiegel": "https://www.tagesspiegel.de/contentexport/feed/top-themen",
}


class NegativeNewsCrawler:
    """
    Risiko-orientierter RSS-Crawler.
    5 Quellen, RSS-only, kein Playwright.
    """

    def __init__(self) -> None:
        self._session: Optional[requests.Session] = None
        self._cache: dict[str, tuple[float, list[NewsArticle]]] = {}

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update(
                {
                    "User-Agent": "LegalOSINT-Research/1.0",
                    "Accept": "application/rss+xml, text/html",
                    "Accept-Language": "de-DE,de;q=0.9",
                }
            )
        return self._session

    @with_retry(max_attempts=2, base_delay_s=2.0, max_delay_s=30.0)
    def fetch_for_company(self, firmenname: str, days: int = 30) -> list[NewsArticle]:
        """
        Sucht nach Negativ-Schlagzeilen für eine Firma.
        Checkt 3 RSS-Feeds + Google News RSS.
        """
        name = (firmenname or "").strip()
        if not name:
            return []

        now = datetime.now(timezone.utc)
        cache_key = f"{name}:{days}"
        if cache_key in self._cache:
            cached_at, cached_articles = self._cache[cache_key]
            if (
                now - datetime.fromtimestamp(cached_at, tz=timezone.utc)
            ).total_seconds() < 3600:
                return cached_articles

        all_articles: list[NewsArticle] = []

        for source_id, feed_url in _RSS_FEEDS.items():
            try:
                articles = self._fetch_rss_feed(feed_url, source_id, name)
                all_articles.extend(articles)
            except Exception as exc:
                logger.debug(
                    "Negativ-News: RSS-Feed %s fehlgeschlagen: %s", source_id, exc
                )
            time.sleep(1.0)

        google_articles = self._fetch_google_news(name)
        all_articles.extend(google_articles)

        all_articles = self._rank_and_filter(all_articles, limit=10)
        self._cache[cache_key] = (now.timestamp(), all_articles)
        time.sleep(_REQUEST_DELAY_SEC)
        return all_articles

    def _fetch_rss_feed(
        self, feed_url: str, source_id: str, company_name: str
    ) -> list[NewsArticle]:
        resp = self.session.get(feed_url, timeout=_TIMEOUT_SEC)
        resp.raise_for_status()
        feed = feedparser.parse(resp.text)
        articles: list[NewsArticle] = []
        name_low = company_name.lower()

        for entry in feed.entries:
            title = entry.get("title", "")
            snippet = entry.get("summary", entry.get("description", ""))
            combined = f"{title} {snippet}".lower()
            if name_low not in combined:
                continue

            risk_score, matched = self._calculate_risk(title, snippet)

            published = None
            if hasattr(entry, "published_parsed") and entry.published_parsed:
                import calendar

                ts = calendar.timegm(entry.published_parsed)
                published = datetime.fromtimestamp(ts, tz=timezone.utc)

            articles.append(
                NewsArticle(
                    title=title,
                    url=entry.get("link", ""),
                    published_at=published,
                    source=source_id,
                    snippet=snippet[:300] if snippet else "",
                    risk_score=risk_score,
                    matched_risk_keywords=matched,
                )
            )
        return articles

    def _fetch_google_news(self, company_name: str) -> list[NewsArticle]:
        query = company_name.replace(" ", "+")
        url = f"https://news.google.com/rss/search?q={query}&hl=de&gl=DE&ceid=DE:de"
        try:
            resp = self.session.get(url, timeout=_TIMEOUT_SEC)
            resp.raise_for_status()
            feed = feedparser.parse(resp.text)
            articles: list[NewsArticle] = []
            name_low = company_name.lower()
            for entry in feed.entries:
                title = entry.get("title", "")
                if name_low not in title.lower():
                    continue
                risk_score, matched = self._calculate_risk(title, "")
                articles.append(
                    NewsArticle(
                        title=title,
                        url=entry.get("link", ""),
                        source="google_news",
                        risk_score=risk_score,
                        matched_risk_keywords=matched,
                    )
                )
            return articles
        except Exception as exc:
            logger.debug("Google News RSS fehlgeschlagen: %s", exc)
            return []

    @staticmethod
    def _calculate_risk(title: str, snippet: str) -> tuple[float, list[str]]:
        combined = f"{title} {snippet}".lower()
        matched: list[str] = []
        score = 0.0

        for kw in _RISK_KEYWORDS:
            if kw in combined:
                matched.append(kw)
                score += 0.25

        for kw in _NEGATIVE_KEYWORDS:
            if kw in combined:
                if kw not in matched:
                    matched.append(kw)
                score += 0.10

        return min(1.0, score), matched

    @staticmethod
    def _rank_and_filter(
        articles: list[NewsArticle], limit: int = 10
    ) -> list[NewsArticle]:
        ranked = sorted(
            articles,
            key=lambda a: (
                a.risk_score,
                a.published_at or datetime.min.replace(tzinfo=timezone.utc),
            ),
            reverse=True,
        )
        return ranked[:limit]


def company_risk_score(articles: list[NewsArticle]) -> float:
    """Aggregierter Risiko-Score für eine Firma (0.0 = kein Risiko, 1.0 = Hochrisiko)."""
    if not articles:
        return 0.0
    scores = sorted([a.risk_score for a in articles], reverse=True)
    weights = [1.0, 0.7, 0.5, 0.3, 0.2]
    weighted = sum(s * weights[min(i, len(weights) - 1)] for i, s in enumerate(scores))
    norm = sum(weights[: min(len(scores), len(weights))])
    return weighted / norm if norm else 0.0
