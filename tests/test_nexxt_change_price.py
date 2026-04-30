"""nexxt-change: Preis vs. Veröffentlichungsdatum im Listing-Text."""
from __future__ import annotations

import pytest

from legal_osint_tracker.crawlers.nexxt_change_crawler import NexxtChangeCrawler


@pytest.mark.parametrize(
    ("block", "expected_min", "expected_max"),
    [
        # Gemeldeter Bug: Datum klebt am Preis-Token
        (
            "Berlin IT Preis 5–24042026 EUR Branche Software",
            None,
            None,
        ),
        (
            "Berlin GmbH Preis 5.000.000 – 24.04.2026 EUR Verkauf",
            5_000_000.0,
            5_000_000.0,
        ),
        (
            "Standort Berlin Preis 2.500.000 – 8.000.000 EUR Kaufgesuch",
            2_500_000.0,
            8_000_000.0,
        ),
        (
            "Preis 12.345.678,90 EUR",
            12_345_678.90,
            12_345_678.90,
        ),
    ],
)
def test_listing_price_range_separates_date(
    block: str, expected_min: float | None, expected_max: float | None
) -> None:
    lo, hi = NexxtChangeCrawler._listing_price_range(block)
    if expected_min is None:
        assert lo is None and hi is None
    else:
        assert lo == pytest.approx(expected_min)
        assert hi == pytest.approx(expected_max)


def test_nexxt_price_parsing_mio_range() -> None:
    t = "Investor 5 Mio. - 200 Mio. EUR Berlin Grundstueck"
    lo, hi = NexxtChangeCrawler._listing_price_range(t)
    assert lo == pytest.approx(5_000_000.0)
    assert hi == pytest.approx(200_000_000.0)


def test_parse_price_range_mio_tsd() -> None:
    assert NexxtChangeCrawler._parse_price_range_mio_tsd("Verhandlungsbasis EUR") == (None, None)
    a, b = NexxtChangeCrawler._parse_price_range_mio_tsd("Kauf 50 Tsd. EUR Berlin")
    assert a == pytest.approx(50_000.0) and b == pytest.approx(50_000.0)
