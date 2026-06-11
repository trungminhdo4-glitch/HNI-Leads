"""Batch-Writes, Header-Reihenfolge (LEAD_COLUMNS), Sheets-Rate-Limiter."""
from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from gspread.utils import rowcol_to_a1

from legal_osint_tracker.integrations.sheet_rate_limiter import SheetRateLimiter
from legal_osint_tracker.pipelines.lead_sheet import (
    LEAD_COLUMNS,
    _ensure_all_lead_headers,
    _flush_lead_row_writes,
    _lead_sheet_row_list,
    _sync_kuzu_leads_into_worksheet,
    format_score_for_sheet,
)


def test_score_formatting_sheet_strings() -> None:
    assert format_score_for_sheet(0.0038) == "0.0038"
    assert format_score_for_sheet(0.6) == "0.6000"
    assert isinstance(format_score_for_sheet(0.5), str)
    assert format_score_for_sheet(5.873) == "5.8730"
    assert format_score_for_sheet(0.0) == "0.0000"
    assert format_score_for_sheet(1.0) == "1.0000"


def test_score_is_native_float() -> None:
    """Score in Sheet-Row muss float sein (RAW → Zahl in Sheets), kein String."""
    row_data = {h: "" for h in LEAD_COLUMNS}
    row_data["liquiditaet_score"] = 0.6
    result = _lead_sheet_row_list(LEAD_COLUMNS, row_data)
    score_idx = LEAD_COLUMNS.index("liquiditaet_score")
    assert isinstance(result[score_idx], float)
    assert result[score_idx] == 0.6


def test_lead_sheet_header_row_matches_lead_columns(monkeypatch):
    ws = MagicMock()
    # Kopfzeile wird über A1:Y1 gelesen; Z1 (Login) wird ignoriert.
    ws.get.return_value = [[""] * 25]
    _ensure_all_lead_headers(ws)
    assert ws.update.call_count == 2
    first_rng, first_row = ws.update.call_args_list[0][0]
    assert first_rng.startswith("A1:")
    assert first_row == [LEAD_COLUMNS]
    second_rng, second_row = ws.update.call_args_list[1][0]
    n = len(LEAD_COLUMNS)
    assert second_rng == f"{rowcol_to_a1(1, n + 1)}:Y1"
    assert second_row == [[""] * (25 - len(LEAD_COLUMNS))]


def test_batch_write_correctness(monkeypatch):
    """Zwei Zeilen-Updates → ein update_cells (kein row-by-row ws.update)."""
    neo_rows = [
        {
            "firmenname": "Alpha GmbH",
            "register_nr": "R1",
            "sitz": "Berlin",
            "liquiditaet_score": 0.5,
            "status": "aktiv",
            "rechtsform": "GmbH",
            "registergericht": "Charlottenburg",
            "umsatz_eur": 1_000_000.0,
            "eigenkapital_eur": 500_000.0,
            "bilanzsumme_eur": 2_000_000.0,
            "gewinn_verlust_eur": None,
            "quelle_url": "https://example.com/a",
            "geschaeftsfuehrer": "Test GF",
        },
        {
            "firmenname": "Beta GmbH",
            "register_nr": "R2",
            "sitz": "Berlin",
            "liquiditaet_score": 0.25,
            "status": "aktiv",
            "rechtsform": "GmbH",
            "registergericht": "Charlottenburg",
            "umsatz_eur": 2_000_000.0,
            "eigenkapital_eur": 400_000.0,
            "bilanzsumme_eur": 1_000_000.0,
            "gewinn_verlust_eur": None,
            "quelle_url": "https://example.com/b",
            "geschaeftsfuehrer": "",
        },
    ]

    class FakeDb:
        def run(self, query: str, params=None):
            if "MAListing" in query:
                return []
            if "IST_GESCHAEFTSFUEHRER" in query:
                return []
            return neo_rows

    class FakeKuzu:
        def __init__(self, _path: str, reset_graph: bool = False):
            pass

        def __enter__(self):
            return FakeDb()

        def __exit__(self, *args):
            return False

    ws = MagicMock()
    reg_i = LEAD_COLUMNS.index("register_nr")
    empty = [""] * len(LEAD_COLUMNS)

    def row_for(reg: str) -> list[str]:
        r = list(empty)
        r[reg_i] = reg
        return r

    ws.get_all_values.return_value = [list(LEAD_COLUMNS), row_for("R1"), row_for("R2")]
    ws.row_values.return_value = list(LEAD_COLUMNS)
    pad = list(LEAD_COLUMNS) + [""] * (25 - len(LEAD_COLUMNS))
    ws.get.return_value = [pad]

    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.lead_sheet.KuzuConnector",
        FakeKuzu,
    )
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.lead_sheet.get_leads_worksheet",
        lambda _t: (MagicMock(), ws),
    )
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.lead_sheet.PropertyMatcher",
        lambda *a, **k: MagicMock(find_matches=lambda *x, **y: []),
    )
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.lead_sheet.CrossReferenceMatcher",
        lambda *a, **k: MagicMock(match_person=lambda *x, **y: False),
    )
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.lead_sheet.get_settings",
        lambda: {"kuzu": {"db_path": "x"}, "property_matching": {}, "cross_reference": {}},
    )

    n_companies, n_ma = _sync_kuzu_leads_into_worksheet("Leads")
    assert n_companies == 2
    assert n_ma == 0
    ws.update.assert_not_called()
    ws.append_rows.assert_not_called()
    ws.update_cells.assert_called_once()
    assert ws.update_cells.call_args[1].get("value_input_option") == "RAW"
    cells = ws.update_cells.call_args[0][0]
    assert len(cells) == 2 * len(LEAD_COLUMNS)
    liq_col = LEAD_COLUMNS.index("liquiditaet_score") + 1
    by_row: dict[int, list[Any]] = {}
    for c in cells:
        by_row.setdefault(c.row, []).append((c.col, c.value))
    scores: list[float] = []
    for r in (2, 3):
        colvals = {col: v for col, v in by_row[r]}
        v = colvals[liq_col]
        assert isinstance(v, float)
        scores.append(v)
    assert set(scores) == {0.25, 0.5}


def test_flush_lead_row_writes_chunks(monkeypatch):
    ws = MagicMock()
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.lead_sheet._SHEET_CELLS_CHUNK",
        3,
    )
    upd = [(2, ["a", "b", "c"]), (3, ["d", "e", "f"])]
    _flush_lead_row_writes(ws, update_rows=upd, append_rows_data=[])
    assert ws.update_cells.call_count == 2


def test_rate_limiter_throttling(monkeypatch):
    import time as time_mod

    limiter = SheetRateLimiter(max_requests=3, window_seconds=60)
    t = {"now": 0.0}
    sleeps: list[float] = []

    def mono() -> float:
        return t["now"]

    def sl(d: float) -> None:
        sleeps.append(d)
        t["now"] += max(float(d), 0.001)

    monkeypatch.setattr(time_mod, "monotonic", mono)
    monkeypatch.setattr(time_mod, "sleep", sl)
    for _ in range(3):
        limiter.wait_if_needed()
    assert sleeps == []
    limiter.wait_if_needed()
    assert sleeps
