"""
Luxury-Property-Detection: Erweiterung zum bestehenden Immoscout RSS Crawler.
Filtert Eintraege >2M EUR als luxury_buyer_signal.
"""

from __future__ import annotations

import logging
from typing import Optional

from legal_osint_tracker.crawlers.immoscout_rss import (
    ImmoscoutRSSCrawler,
    ImmoscoutLead,
)

logger = logging.getLogger(__name__)

_LUXURY_PRICE_THRESHOLD_EUR = 2_000_000


def detect_luxury_signals(
    leads: list[ImmoscoutLead],
    threshold: float = _LUXURY_PRICE_THRESHOLD_EUR,
) -> int:
    """
    Prueft Immoscout-RSS-Eintraege auf Luxus-Preise.
    Returns Anzahl der Eintraege ueber dem Schwellwert.
    """
    count = 0
    for lead in leads:
        if lead.price_eur is not None and lead.price_eur >= threshold:
            logger.info(
                "Luxury signal: %s — %.0f EUR — %s",
                lead.title[:60],
                lead.price_eur,
                lead.url,
            )
            count += 1
    return count


def get_luxury_leads(
    max_items: int = 100, threshold: float = _LUXURY_PRICE_THRESHOLD_EUR
) -> list[ImmoscoutLead]:
    """Holt Immoscout-RSS und filtert auf Luxus-Preise."""
    crawler = ImmoscoutRSSCrawler(request_delay_seconds=2.0)
    all_leads = crawler.fetch(max_items=max_items)
    return [
        l for l in all_leads if l.price_eur is not None and l.price_eur >= threshold
    ]
