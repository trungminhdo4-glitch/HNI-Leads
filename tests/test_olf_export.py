"""OLF-Sheet-Export (Mock gspread, Spalten A–R, HOT-Fett, Idempotenz)."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.olf_classifier import OLFTier
from legal_osint_tracker.pipelines.olf_export import OLFExporter


def _prof(name: str = "Firma A", created: str | None = None) -> HNIProfile:
    t = created or "2020-01-15T10:00:00"
    dt = datetime.fromisoformat(t)
    return HNIProfile(
        entity_type="juristische_person",
        name=name,
        register_nr="R",
        liquidity_score=0.5,
        luxury_score=0.4,
        ba_intent_score=0.2,
        confidence=0.55,
        has_ma_listing=True,
        sources=["https://a.example", "b"],
        created_at=dt,
    )


@patch("legal_osint_tracker.pipelines.olf_export.get_sheets_client")
def test_export_columns_hot_bold(mock_gc: MagicMock) -> None:
    ws = MagicMock()
    ws.id = 123
    ws.get_all_values.return_value = []
    sh = MagicMock()
    sh.worksheet.return_value = ws
    mock_gc.return_value.open_by_key.return_value = sh
    p = _prof()
    counts = OLFExporter().export([(p, OLFTier.HOT)], "sid")
    assert counts.get("OLF_HOT") == 1
    mock_gc.return_value.open_by_key.assert_called_with("sid")
    ws.append_rows.assert_called_once()
    args, _kw = ws.append_rows.call_args
    row = args[0][0]
    assert len(row) == 19
    assert row[0] == p.name
    assert row[1] == ""
    assert row[2] == "https://a.example"
    sh.batch_update.assert_called_once()
    fmt_calls = [c for c in ws.method_calls if c[0] == "format"]
    assert fmt_calls, "HOT-Zeile soll formatiert werden"
    f_args, f_kw = ws.format.call_args
    assert f_args[0] == "A2:E2"
    spec = f_args[1] if len(f_args) > 1 else f_kw
    assert spec["textFormat"]["bold"] is True


@patch("legal_osint_tracker.pipelines.olf_export.get_sheets_client")
def test_idempotent_name_register(mock_gc: MagicMock) -> None:
    """Gleicher Name + Register-Nr → keine zweite append_rows."""
    from legal_osint_tracker.pipelines.olf_export import _full_row, _VISIBLE_COLS

    _HIDDEN_HDR = [
        "OLF-Tier",
        "Confidence",
        "Liquiditäts-Score",
        "Luxus-Score",
        "BA-Intent-Score",
        "M&A-Listing",
        "Insolvenz-Flag",
        "Kontakt-Email",
        "LinkedIn-Suche",
        "Register-Nr",
        "Erstellt",
        "Beleg-IDs",
        "Score-Komponenten",
        "Discovery-Keywords",
    ]
    hdr = [h for h, _ in _VISIBLE_COLS] + _HIDDEN_HDR

    ws = MagicMock()
    ws.id = 1
    p1 = _prof("Dup")
    row_with_tier = _full_row(p1, OLFTier.WARM)
    existing_key_row = [str(x) for x in row_with_tier]
    ws.get_all_values.return_value = [hdr, existing_key_row]
    sh = MagicMock()
    sh.worksheet.return_value = ws
    mock_gc.return_value.open_by_key.return_value = sh
    counts = OLFExporter().export([(p1, OLFTier.WARM)], "sid")
    assert counts.get("OLF_WARM") == 0
    assert not ws.append_rows.called
