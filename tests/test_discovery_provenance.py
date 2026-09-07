"""Discovery-Provenance: Keyword-Herkunft ueberlebt Merge, DB-Round-Trip und Export.

Luecke (live verifiziert): ``run_discovery_v3`` sucht per ``cfg.schlagwort``
im Handelsregister, aber das Keyword wird an keiner Stufe festgehalten —
weder am ``CompanyRecord``, noch am ``HNIProfile``, noch in ``buyer_leads``
(``data_source``-Spalte existiert, wird vom v3-Pfad aber nie geschrieben;
``quelle_url`` ist eine ephemere Session-URL ``#hr_row=i``). Die manuelle
Keyword-Tabelle in AGENTS.md ist daher Folklore, kein DB-Kontrakt.

Fix-Kontrakt (additiv, rueckwaertskompatibel):
- ``HNIProfile.discovery_keywords`` (Liste, Default []) + Union in
  ``merge_profiles`` (A+B, kein Overwrite).
- Persistenz als ``discovery_keywords_json`` (TEXT/JSON) mit UNION-Semantik
  ueber Reimports (nicht Keep, nicht Overwrite).
- Legacy/NULL -> [] (UNKNOWN erst in der Yield-Schicht, kein Halluzinieren).
- ``data_source``: v3 schreibt stabile Labels (first-wins, kein Overwrite
  manueller Backfills).
- Export traegt Keywords als trailing Spalte (Match-Keys stabil).
"""

from __future__ import annotations

import json as _json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from legal_osint_tracker.models.entities import CompanyRecord
from legal_osint_tracker.models.hni_profile import HNIProfile, merge_profiles
from legal_osint_tracker.models.lead_store import SqliteLeadStore, _sqlite_row_to_hni
from legal_osint_tracker.pipelines.discovery_provenance import (
    MAX_DISCOVERY_KEYWORD_LEN,
    merge_discovery_keywords,
    normalize_discovery_keyword,
)
from run_discovery_v3 import upsert_buyer_leads_v3
from test_risk_score_persistence import _init_db


# ---------------------------------------------------------------------------
# Pure Helpers
# ---------------------------------------------------------------------------


def test_normalize_strips_and_collapses() -> None:
    assert (
        normalize_discovery_keyword("  Projektentwicklung   Berlin ") == "Projektentwicklung Berlin"
    )
    assert normalize_discovery_keyword("") == ""
    assert normalize_discovery_keyword("   ") == ""
    assert normalize_discovery_keyword(None) == ""  # type: ignore[arg-type]


def test_normalize_truncates_extreme_input() -> None:
    long_kw = "x" * (MAX_DISCOVERY_KEYWORD_LEN + 50)
    out = normalize_discovery_keyword(long_kw)
    assert len(out) == MAX_DISCOVERY_KEYWORD_LEN


def test_merge_unions_and_dedupes_case_insensitive() -> None:
    assert merge_discovery_keywords(["Immobilien"], ["immobilien", "Grundbesitz"]) == [
        "Immobilien",
        "Grundbesitz",
    ]
    assert merge_discovery_keywords(["A"], [], ["", "  "], ["B", "A"]) == ["A", "B"]
    assert merge_discovery_keywords([], []) == []


# ---------------------------------------------------------------------------
# Modell
# ---------------------------------------------------------------------------


def test_profile_defaults_to_no_keywords() -> None:
    p = HNIProfile(entity_type="juristische_person", name="Neu GmbH")
    assert p.discovery_keywords == []


def test_merge_profiles_unions_keywords_not_overwrite() -> None:
    a = HNIProfile(
        entity_type="juristische_person",
        name="Merge GmbH",
        register_nr="HRB 1 B",
        discovery_keywords=["Keyword A"],
    )
    b = HNIProfile(
        entity_type="juristische_person",
        name="Merge GmbH",
        register_nr="HRB 1 B",
        discovery_keywords=["Keyword B", "keyword a"],
    )
    merged = merge_profiles(a, b)
    assert merged.discovery_keywords == ["Keyword A", "Keyword B"]


# ---------------------------------------------------------------------------
# Store-Round-Trip
# ---------------------------------------------------------------------------


def _kw_profile(**overrides) -> HNIProfile:
    base = {
        "entity_type": "juristische_person",
        "name": "Keyword GmbH",
        "register_nr": "HRB 555 B",
        "liquidity_score": 0.6,
        "confidence": 0.5,
        "sources": ["handelsregister"],
        "created_at": datetime.fromisoformat("2026-09-01T10:00:00"),
    }
    base.update(overrides)
    return HNIProfile(**base)


def _db_keywords(db: Path, reg: str = "HRB 555 B") -> object:
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT discovery_keywords_json FROM buyer_leads WHERE register_nr = ?", (reg,)
        ).fetchone()
    assert row is not None
    return row[0]


def test_store_round_trip_preserves_keywords(tmp_path: Path) -> None:
    db = _init_db(tmp_path)
    store = SqliteLeadStore(db)
    store.upsert_lead(
        _kw_profile(discovery_keywords=["Projektentwicklung Berlin"], olf_tier="WARM")
    )
    assert _json.loads(str(_db_keywords(db))) == ["Projektentwicklung Berlin"]
    back = store.get_leads({"olf_export": True})
    assert len(back) == 1
    assert back[0].discovery_keywords == ["Projektentwicklung Berlin"]
    row = {"firmenname": "Keyword GmbH", "discovery_keywords_json": _db_keywords(db)}
    assert _sqlite_row_to_hni(row).discovery_keywords == ["Projektentwicklung Berlin"]


def test_store_reimport_unions_keywords(tmp_path: Path) -> None:
    """Negativkontrolle Merge-Semantik: B darf A nicht ueberschreiben (A+B)."""
    db = _init_db(tmp_path)
    store = SqliteLeadStore(db)
    store.upsert_lead(_kw_profile(discovery_keywords=["Keyword A"]))
    store.upsert_lead(_kw_profile(discovery_keywords=["Keyword B"]))
    assert _json.loads(str(_db_keywords(db))) == ["Keyword A", "Keyword B"]


def test_store_duplicate_keyword_not_doubled(tmp_path: Path) -> None:
    db = _init_db(tmp_path)
    store = SqliteLeadStore(db)
    store.upsert_lead(_kw_profile(discovery_keywords=["Keyword A"]))
    store.upsert_lead(_kw_profile(discovery_keywords=["keyword a", "Keyword A"]))
    assert _json.loads(str(_db_keywords(db))) == ["Keyword A"]


def test_store_legacy_null_reads_empty(tmp_path: Path) -> None:
    row = {"firmenname": "Alt GmbH", "discovery_keywords_json": None}
    assert _sqlite_row_to_hni(row).discovery_keywords == []
    row2 = {"firmenname": "Alt GmbH", "discovery_keywords_json": "{kein json"}
    assert _sqlite_row_to_hni(row2).discovery_keywords == []


# ---------------------------------------------------------------------------
# v3-UPSERT (Batch-Pfad)
# ---------------------------------------------------------------------------


def _company(reg_nr: str = "HRB 556 B") -> CompanyRecord:
    return CompanyRecord(
        firmenname="V3Kw GmbH",
        register_nr=reg_nr,
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="AG Berlin",
        status="aktiv",
        letzte_eintragung_datum=None,
        quelle_url="https://hr.example/v3kw",
        abfrage_timestamp=datetime.now(UTC),
    )


def _row(company: CompanyRecord, hni: HNIProfile, *extra) -> tuple:
    return (company, 0.6, '{"anzahl_meldungen_12m": 1}', hni, 0, 0, "", "", None, None, *extra)


def test_v3_upsert_unions_keywords_across_runs(tmp_path: Path) -> None:
    """Lead zuerst via A gefunden, spaeter via B: Erwartung A+B (nicht B, nicht A)."""
    db = _init_db(tmp_path)
    hni_a = _kw_profile(name="V3Kw GmbH", register_nr="HRB 556 B", discovery_keywords=["Keyword A"])
    upsert_buyer_leads_v3(db, [_row(_company(), hni_a)], dry_run=False)
    hni_b = _kw_profile(name="V3Kw GmbH", register_nr="HRB 556 B", discovery_keywords=["Keyword B"])
    upsert_buyer_leads_v3(db, [_row(_company(), hni_b)], dry_run=False)
    assert _json.loads(str(_db_keywords(db, "HRB 556 B"))) == ["Keyword A", "Keyword B"]


def test_v3_upsert_writes_stable_data_source_first_wins(tmp_path: Path) -> None:
    db = _init_db(tmp_path)
    hni = _kw_profile(name="V3Kw GmbH", register_nr="HRB 556 B", discovery_keywords=["Keyword A"])
    upsert_buyer_leads_v3(db, [_row(_company(), hni)], dry_run=False)
    with sqlite3.connect(db) as conn:
        ds = conn.execute(
            "SELECT data_source FROM buyer_leads WHERE register_nr = 'HRB 556 B'"
        ).fetchone()[0]
    assert ds == "handelsregister"
    # Manueller Backfill-Wert wird nicht ueberschrieben (first-wins).
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE buyer_leads SET data_source = 'manuell#geprueft' WHERE register_nr = 'HRB 556 B'"
        )
        conn.commit()
    upsert_buyer_leads_v3(db, [_row(_company(), hni)], dry_run=False)
    with sqlite3.connect(db) as conn:
        ds2 = conn.execute(
            "SELECT data_source FROM buyer_leads WHERE register_nr = 'HRB 556 B'"
        ).fetchone()[0]
    assert ds2 == "manuell#geprueft"


def test_v3_preserve_run_still_adds_new_keyword(tmp_path: Path) -> None:
    """Skip-BA/Fast-Run: Scores bleiben (Keep), neue Discovery wird trotzdem addiert."""
    db = _init_db(tmp_path)
    hni_a = _kw_profile(name="V3Kw GmbH", register_nr="HRB 556 B", discovery_keywords=["Keyword A"])
    upsert_buyer_leads_v3(db, [_row(_company(), hni_a)], dry_run=False)
    hni_b = _kw_profile(name="V3Kw GmbH", register_nr="HRB 556 B", discovery_keywords=["Keyword B"])
    upsert_buyer_leads_v3(db, [_row(_company(), hni_b, True)], dry_run=False)
    assert _json.loads(str(_db_keywords(db, "HRB 556 B"))) == ["Keyword A", "Keyword B"]


# ---------------------------------------------------------------------------
# Export (Projection traegt Provenance; Match-Keys stabil)
# ---------------------------------------------------------------------------


def test_chad_row_carries_keywords_trailing() -> None:
    import export_to_sheets as ets

    assert ets.CHAD_HEADERS[-1] == "Discovery-Keywords"
    row = ets._hni_to_chad_row(
        _kw_profile(discovery_keywords=["Keyword A", "Keyword B"], olf_tier="HOT")
    )
    assert len(row) == len(ets.CHAD_HEADERS) == 21
    assert row[-1] == "Keyword A; Keyword B"
    assert row[0] == "Keyword GmbH"  # Match-Key-Spalte stabil
    blank = ets._hni_to_chad_row(_kw_profile())
    assert blank[-1] == ""


def test_olf_row_carries_keywords_trailing() -> None:
    from legal_osint_tracker.pipelines.olf_classifier import OLFTier
    from legal_osint_tracker.pipelines.olf_export import _full_row

    row = _full_row(_kw_profile(discovery_keywords=["Keyword A"], olf_tier="HOT"), OLFTier.HOT)
    assert len(row) == 19
    assert row[-1] == "Keyword A"
    assert row[14] == "HRB 555 B"  # Register-Nr-Position unveraendert
    assert "Keyword A" not in str(row[15])
