"""CHAD-Export traegt den Evidence-Traceability-Vertrag (Beleg-IDs, Score-Komponenten).

Luecke: Der OLF-Export (``olf_export._full_row``) liefert Beleg-IDs +
Score-Komponenten, der parallel live genutzte CHAD-Pfad
(``export_to_sheets.batch_upsert_hni_to_sheet`` -> HNI_Leads-Blatt) dagegen
nur die Hinweis-Kurzform. Der Broker sieht im Haupt-Blatt nicht das Warum.
Diese Tests beweisen: Evidence-Spalten am Zeilenende (Match-Key A|B stabil),
Update-Range deckt sie ab, Legacy-18-Spalten-Zeilen matchen weiterhin.
"""

from __future__ import annotations

import json
from datetime import datetime
from unittest.mock import MagicMock

import export_to_sheets as ets
import legal_osint_tracker.suppression as sup_mod
from legal_osint_tracker.models.hni_profile import HNIProfile


def _evi_profile(**overrides) -> HNIProfile:
    base = {
        "entity_type": "juristische_person",
        "name": "Beleg GmbH",
        "company_affiliation": "Beleg GmbH",
        "register_nr": "HRB 4242 B",
        "liquidity_score": 0.8,
        "confidence": 0.72,
        "luxury_score": 0.5,
        "ba_intent_score": 0.3,
        "score_components": {"liquidity": 0.32, "ba_intent": 0.25},
        "evidence_ids": ["handelsregister", "bundesanzeiger"],
        "contradicting_evidence": [],
        "missing_evidence": ["telefon_fehlt"],
        "sources": ["handelsregister"],
        "created_at": datetime.fromisoformat("2026-09-01T10:00:00"),
    }
    base.update(overrides)
    return HNIProfile(**base)


def _empty_suppression(tmp_path, monkeypatch) -> None:
    path = tmp_path / "suppression_list.json"
    path.write_text(json.dumps({"entries": []}), encoding="utf-8")
    monkeypatch.setattr(sup_mod, "DEFAULT_SUPPRESSION_PATH", path)


def test_chad_headers_end_with_evidence_columns() -> None:
    """Header-Kontrakt: Evidence-Spalten stehen am Ende (stabile Positionen vorn)."""
    assert ets.CHAD_HEADERS[:11] == [
        "HNI_NAME",
        "COMPANY",
        "LIQUIDITY_SCORE",
        "LUXURY_SCORE",
        "CONFIDENCE",
        "TEL",
        "EMAIL",
        "SOURCE_URL",
        "LAST_SEEN",
        "HINWEIS",
        "TYP",
    ]
    assert ets.CHAD_HEADERS[-3:] == ["Beleg-IDs", "Score-Komponenten", "Discovery-Keywords"]


def test_chad_row_carries_evidence_contract() -> None:
    """Zeile traegt Beleg-IDs + Score-Komponenten im OLF-Format."""
    row = ets._hni_to_chad_row(_evi_profile())
    assert len(row) == len(ets.CHAD_HEADERS) == 21
    belege = row[ets.CHAD_HEADERS.index("Beleg-IDs")]
    komponenten = row[ets.CHAD_HEADERS.index("Score-Komponenten")]
    assert "handelsregister" in belege and "bundesanzeiger" in belege
    assert "liquidity=0.32" in komponenten and "ba_intent=0.25" in komponenten
    # Kernpositionen unveraendert.
    assert row[0] == "Beleg GmbH"
    assert row[2] == 0.8


def test_chad_row_empty_evidence_is_blank() -> None:
    """Negativkontrolle: ohne Vertrag keine 'None'-Strings, nur Leerzellen."""
    row = ets._hni_to_chad_row(_evi_profile(score_components={}, evidence_ids=[]))
    assert row[ets.CHAD_HEADERS.index("Beleg-IDs")] == ""
    assert row[ets.CHAD_HEADERS.index("Score-Komponenten")] == ""
    assert row[ets.CHAD_HEADERS.index("Discovery-Keywords")] == ""
    assert "None" not in " | ".join(str(c) for c in row)


def test_batch_upsert_update_range_covers_evidence_cols(tmp_path, monkeypatch) -> None:
    """Update-Range muss die neuen Spalten einschliessen (sonst stille Alt-Werte)."""
    _empty_suppression(tmp_path, monkeypatch)
    ws = MagicMock()
    monkeypatch.setattr(ets, "ensure_chad_sheet", lambda *a, **k: ws)
    monkeypatch.setattr(ets, "verify_or_rebuild_headers", lambda *a, **k: {})
    legacy_row = ets._hni_to_chad_row(_evi_profile())[:18]
    monkeypatch.setattr(
        ets, "_retry_get_all_values", lambda _ws: [list(ets.CHAD_HEADERS)] + [legacy_row]
    )
    updates: list[tuple] = []
    monkeypatch.setattr(ets, "_retry_update", lambda *a, **k: updates.append((a, k)))
    monkeypatch.setattr(ets, "_retry_append_rows", lambda *a, **k: None)
    monkeypatch.setattr(ets.time, "sleep", lambda _s: None)

    result = ets.batch_upsert_hni_to_sheet([_evi_profile()])

    assert result["updated"] == 1
    assert result["added"] == 0
    assert updates, "UPDATE erwartet"
    (args, _kw) = updates[0]
    assert args[1] == "A2:U2", f"Range muss 21 Spalten abdecken, war {args[1]}"
    assert len(args[2][0]) == 21


def test_legacy_18col_row_still_matches_key(tmp_path, monkeypatch) -> None:
    """Schluessel-Stabilitaet: 18-Spalten-Bestand matcht, kein Duplikat-Append."""
    _empty_suppression(tmp_path, monkeypatch)
    ws = MagicMock()
    monkeypatch.setattr(ets, "ensure_chad_sheet", lambda *a, **k: ws)
    monkeypatch.setattr(ets, "verify_or_rebuild_headers", lambda *a, **k: {})
    legacy_row = ets._hni_to_chad_row(_evi_profile())[:18]
    monkeypatch.setattr(
        ets, "_retry_get_all_values", lambda _ws: [list(ets.CHAD_HEADERS)] + [legacy_row]
    )
    appended: list = []
    monkeypatch.setattr(ets, "_retry_update", lambda *a, **k: None)
    monkeypatch.setattr(ets, "_retry_append_rows", lambda _ws, rows: appended.extend(rows))
    monkeypatch.setattr(ets.time, "sleep", lambda _s: None)

    result = ets.batch_upsert_hni_to_sheet([_evi_profile()])

    assert result["updated"] == 1
    assert appended == []
