import feedparser
import logging
import time
from datetime import datetime, date, UTC
from typing import List, Optional
from urllib.parse import urlparse
import os
import sys

# Ensure relative imports work
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from models.entities import PressArticle

logger = logging.getLogger(__name__)

class RSSReader:
    BERLIN_FINANCE_FEEDS = [
        "https://www.finance-magazin.de/feed/",
        "https://www.unternehmeredition.de/feed/",
        "https://www.immobilienmanager.de/feed/",
        "https://www.deal-magazin.com/feed/",
        "https://www.presseportal.de/rss/pm_berlin.rss2"
    ]

    KEYWORD_WEIGHTS = {
        "Exit": 0.4,
        "Verkauf": 0.3,
        "Übernahme": 0.3,
        "Family Office": 0.5,
        "Veräußerung": 0.3,
        "Anteilsverkauf": 0.4,
        "Liquidität": 0.2,
    }

    def __init__(self, delay_seconds: float = 2.0):
        self.delay_seconds = delay_seconds

    def _calculate_exit_score(self, text: str) -> float:
        score = 0.0
        text_lower = text.lower()
        for kw, weight in self.KEYWORD_WEIGHTS.items():
            if kw.lower() in text_lower:
                score += weight
        return min(1.0, score)

    def fetch_all(
        self, 
        feeds: Optional[List[str]] = None, 
        keywords: Optional[List[str]] = None,
        date_from: Optional[date] = None,
        max_per_feed: int = 50
    ) -> List[PressArticle]:
        
        target_feeds = feeds if feeds else self.BERLIN_FINANCE_FEEDS
        articles = []

        for feed_url in target_feeds:
            try:
                logger.info(f"Fetching RSS feed: {feed_url}")
                feed = feedparser.parse(feed_url)
                
                # Respect delay
                time.sleep(self.delay_seconds)

                domain = urlparse(feed_url).netloc
                
                count = 0
                for entry in feed.entries:
                    if count >= max_per_feed:
                        break
                    
                    # Parse date
                    pub_date = date.today()
                    if hasattr(entry, 'published_parsed') and entry.published_parsed:
                        pub_date = date(*entry.published_parsed[:3])
                    
                    if date_from and pub_date < date_from:
                        continue

                    title = getattr(entry, 'title', 'No Title')
                    snippet = getattr(entry, 'summary', '') or getattr(entry, 'description', '')
                    url = getattr(entry, 'link', '')

                    # Keyword filter if requested
                    if keywords:
                        combined = (title + " " + snippet).lower()
                        if not any(kw.lower() in combined for kw in keywords):
                            continue

                    exit_score = self._calculate_exit_score(title + " " + snippet)

                    article = PressArticle(
                        titel=title,
                        quelle=domain,
                        publikationsdatum=pub_date,
                        url=url,
                        snippet=snippet[:1000],
                        firmen_kandidaten=[], # To be filled by PressNLPPipeline
                        betrag_eur=None,
                        exit_signal_score=exit_score
                    )
                    articles.append(article)
                    count += 1

            except Exception as e:
                logger.error(f"Error fetching feed {feed_url}: {e}")

        return articles
