"""Tests ImmoScout-RSS (feedparser mock)."""

from __future__ import annotations

import types
from datetime import datetime
from unittest.mock import patch

import feedparser

from legal_osint_tracker.crawlers.immoscout_rss import ImmoscoutRSSCrawler, ImmoscoutLead

_RSS_FIXTURE = b"""<?xml version="1.0"?>
<rss version="2.0"><channel>
<title>Test</title>
<item>
<title>Traumvilla in Charlottenburg</title>
<link>https://ex.example/1</link>
<description>Sch&amp;#246;ne Lage, Preis: 1.500.000 Euro</description>
<pubDate>Mon, 01 Jan 2024 12:00:00 GMT</pubDate>
</item>
</channel></rss>"""


def test_immoscout_parse_and_price(tmp_path) -> None:
    fake = feedparser.parse(_RSS_FIXTURE)
    c = ImmoscoutRSSCrawler(request_delay_seconds=0)
    lead = c._entry_to_lead(fake.entries[0], feed_url="https://f/rss")
    assert lead.url == "https://ex.example/1"
    assert "Charlottenburg" in lead.title
    assert lead.price_eur is not None and lead.price_eur > 1_000_000
    assert lead.bezirk == "Charlottenburg"


@patch("legal_osint_tracker.crawlers.immoscout_rss._immoscout_feed_urls", return_value=["https://mock/rss"])
@patch("legal_osint_tracker.crawlers.immoscout_rss.feedparser.parse")
@patch("time.sleep")
def test_fetch_returns_list(_sleep, mock_parse, _urls) -> None:
    ent = types.SimpleNamespace(
        title="Loft in Mitte",
        link="https://x/2",
        summary="Angebot 1.500.000 &euro; netto",
        published_parsed=(2024, 1, 15, 10, 0, 0, 0, 0, 0),
    )
    fake = types.SimpleNamespace(entries=[ent])
    mock_parse.return_value = fake
    c = ImmoscoutRSSCrawler(request_delay_seconds=0)
    rows = c.fetch(max_items=5)
    assert len(rows) == 1
    assert isinstance(rows[0], ImmoscoutLead)
    assert rows[0].price_eur is not None
    assert abs(rows[0].price_eur - 1_500_000) < 1
