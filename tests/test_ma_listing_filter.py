"""nexxt-change Luxus-/Preis-Filter."""
from __future__ import annotations

from datetime import date

from legal_osint_tracker.models.entities import MAListingRecord
from legal_osint_tracker.pipelines.ma_listing_filter import (
    ma_kuzu_row_passes_sheet_filter,
    nexxt_listing_passes_filter,
    nexxt_listing_sort_key,
)


def _rec(**kwargs) -> MAListingRecord:
    base = dict(
        titel="T",
        branche="",
        standort="Berlin",
        kaufpreis_min=None,
        kaufpreis_max=None,
        umsatz=None,
        mitarbeiter=None,
        listing_typ="Verkauf",
        quelle_url="https://www.nexxt-change.org/x",
        erfasst_am=date(2026, 1, 1),
    )
    base.update(kwargs)
    return MAListingRecord(**base)  # type: ignore[arg-type]


def test_nexxt_passes_high_price() -> None:
    assert nexxt_listing_passes_filter(_rec(kaufpreis_min=600_000.0))


def test_nexxt_passes_nachfolge_immobilien() -> None:
    assert nexxt_listing_passes_filter(
        _rec(listing_typ="Nachfolge", branche="Immobilien / Vermietung", kaufpreis_min=None)
    )


def test_nexxt_rejects_low_price_friseur() -> None:
    assert not nexxt_listing_passes_filter(
        _rec(listing_typ="Nachfolge", branche="Friseur", kaufpreis_min=50_000.0, kaufpreis_max=80_000.0)
    )


def test_non_nexxt_always_passes_dict() -> None:
    assert ma_kuzu_row_passes_sheet_filter(
        {"quelle_url": "https://dub.de/x", "listing_typ": "Verkauf", "titel": "x", "branche": ""}
    )


def test_investor_listing_sorts_first() -> None:
    a = _rec(titel="Friseur verkaufen", kaufpreis_min=1_000_000.0)
    b = _rec(titel="Investor sucht 5-200 Mio. EUR", kaufpreis_min=None)
    rows = sorted([a, b], key=nexxt_listing_sort_key)
    assert rows[0].titel.startswith("Investor")


def test_ma_filter_blocks_friseur() -> None:
    row = {
        "titel": "Friseursalon in Berlin",
        "kaufpreis_min": 50_000.0,
        "kaufpreis_max": None,
        "branche": "Dienstleistungen",
        "quelle_url": "https://www.nexxt-change.org/x",
        "listing_typ": "Verkauf",
    }
    assert not ma_kuzu_row_passes_sheet_filter(row)


def test_ma_filter_passes_investor() -> None:
    row = {
        "titel": "Investor sucht 5-200 Mio",
        "kaufpreis_min": 5_000_000.0,
        "kaufpreis_max": 200_000_000.0,
        "branche": "Grundstücks- und Wohnungswesen",
        "quelle_url": "https://www.nexxt-change.org/x",
        "listing_typ": "Nachfolge",
    }
    assert ma_kuzu_row_passes_sheet_filter(row)


def test_ma_filter_passes_high_price_any_branch() -> None:
    row = {
        "titel": "Unternehmen zu verkaufen",
        "kaufpreis_min": 3_000_000.0,
        "kaufpreis_max": None,
        "branche": "Maschinenbau",
        "quelle_url": "https://www.nexxt-change.org/x",
        "listing_typ": "Verkauf",
    }
    assert ma_kuzu_row_passes_sheet_filter(row)
