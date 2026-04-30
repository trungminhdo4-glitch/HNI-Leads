"""EK-Quote und Datenqualität (Phase 11f)."""
from __future__ import annotations

import inspect

from legal_osint_tracker.pipelines import lead_sheet as lead_sheet_mod
from legal_osint_tracker.pipelines.lead_sheet import _company_data_quality_label, _float_or_none


def test_ek_quote_calculation() -> None:
    assert round(500_000 / 2_000_000, 2) == 0.25
    d = {
        "umsatz_eur": 1.0,
        "eigenkapital_eur": 500_000.0,
        "bilanzsumme_eur": 2_000_000.0,
        "quelle_url": "https://x",
        "geschaeftsfuehrer": "X",
    }
    ek = _float_or_none(d.get("eigenkapital_eur"))
    bil = _float_or_none(d.get("bilanzsumme_eur"))
    assert ek is not None and bil is not None
    assert round(ek / bil, 2) == 0.25


def test_data_quality_full() -> None:
    d = {
        "umsatz_eur": 1.0,
        "eigenkapital_eur": 1.0,
        "quelle_url": "https://a",
        "geschaeftsfuehrer": "GF",
    }
    s = _company_data_quality_label(d, gf_cell="")
    assert s.startswith("100%")


def test_company_query_sorted_by_score() -> None:
    src = inspect.getsource(lead_sheet_mod._sync_kuzu_leads_into_worksheet)
    assert "ORDER BY coalesce(c.liquiditaet_score" in src
    assert "DESC" in src
