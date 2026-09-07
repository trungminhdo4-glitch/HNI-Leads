"""OLF Evidence-Persistenz: Traceability-Vertrag ueberlebt SQLite-Round-Trip + Export.

Luecke: `evidence_trace.py`/`ConfidenceAggregator` befuellen score_components,
evidence_ids, contradicting/missing_evidence nur in-memory — DB-Read-Pfade
(`_sqlite_row_to_hni`) und Sheet-Export (`_full_row`) liessen sie fallen.
Diese Tests beweisen Round-Trip-Treue (SQLite) und Export-Sichtbarkeit.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.models.lead_store import SqliteLeadStore, _sqlite_row_to_hni
from legal_osint_tracker.pipelines.olf_classifier import OLFTier
from legal_osint_tracker.pipelines.olf_export import _full_row
from legal_osint_tracker.sqlite_schema import ensure_buyer_leads_hni_profile_columns


def _create_contract_ready_db(db_path: Path) -> None:
    """Minimale buyer_leads + ensure-Migration (legt die 4 Vertrags-Spalten an)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE buyer_leads (
                register_nr TEXT PRIMARY KEY,
                firmenname TEXT NOT NULL,
                liquidity_score REAL NOT NULL,
                liquidity_score_json TEXT NOT NULL,
                luxury_score REAL,
                ba_intent_score REAL,
                email TEXT,
                telefon TEXT,
                impressum_url TEXT,
                entdeckt_am TEXT NOT NULL,
                zuletzt_aktualisiert TEXT NOT NULL
            )
            """
        )
        conn.commit()
    ensure_buyer_leads_hni_profile_columns(db_path)


def _contract_profile() -> HNIProfile:
    return HNIProfile(
        entity_type="juristische_person",
        name="Vertrag GmbH",
        register_nr="HRB 999 B",
        liquidity_score=0.8,
        confidence=0.72,
        luxury_score=0.5,
        ba_intent_score=0.3,
        olf_tier="HOT",
        kontakt_telefon="030 1",
        score_components={"liquidity": 0.32, "luxury": 0.15, "ba_intent": 0.25},
        evidence_ids=["handelsregister", "bundesanzeiger"],
        contradicting_evidence=["insolvenz:nein"],
        missing_evidence=["telefon_fehlt"],
        sources=["handelsregister"],
        created_at=datetime.fromisoformat("2026-09-01T10:00:00"),
    )


def test_contract_survives_sqlite_round_trip(tmp_path: Path) -> None:
    """Kern-Defekt: confidence ueberlebte, das Warum (Komponenten/Belege) nicht."""
    db_path = tmp_path / "bl.db"
    _create_contract_ready_db(db_path)
    store = SqliteLeadStore(db_path)
    store.upsert_lead(_contract_profile())

    leads = store.get_leads({"olf_export": True})
    assert len(leads) == 1
    back = leads[0]
    assert back.score_components == {"liquidity": 0.32, "luxury": 0.15, "ba_intent": 0.25}
    assert back.evidence_ids == ["handelsregister", "bundesanzeiger"]
    assert back.contradicting_evidence == ["insolvenz:nein"]
    assert back.missing_evidence == ["telefon_fehlt"]


def test_empty_reupsert_keeps_existing_contract(tmp_path: Path) -> None:
    """Negativkontrolle: leerer Neu-Import darf gespeicherten Vertrag nicht loeschen (COALESCE)."""
    db_path = tmp_path / "bl.db"
    _create_contract_ready_db(db_path)
    store = SqliteLeadStore(db_path)
    store.upsert_lead(_contract_profile())

    bare = _contract_profile().model_copy(
        update={
            "score_components": {},
            "evidence_ids": [],
            "contradicting_evidence": [],
            "missing_evidence": [],
        }
    )
    store.upsert_lead(bare)

    back = store.get_leads({"olf_export": True})[0]
    assert back.evidence_ids == ["handelsregister", "bundesanzeiger"]
    assert back.score_components["liquidity"] == 0.32


def test_legacy_row_without_contract_cols_reads_empty(tmp_path: Path) -> None:
    """Alt-Zeilen (NULL-Vertragsspalten) -> leere Defaults, kein Crash."""
    row = {
        "entity_type": "juristische_person",
        "firmenname": "Alt GmbH",
        "register_nr": "HRB 1 B",
        "liquidity_score": 0.5,
        "confidence": 0.4,
        "luxury_score": 0.1,
        "ba_intent_score": 0.0,
        "olf_tier": "WARM",
        "risk_score": 0.0,
        "entdeckt_am": "2026-01-01T00:00:00",
        "score_components_json": None,
        "evidence_ids_json": None,
        "contradicting_evidence_json": None,
        "missing_evidence_json": None,
    }
    p = _sqlite_row_to_hni(row)
    assert p.score_components == {}
    assert p.evidence_ids == []
    assert p.contradicting_evidence == []
    assert p.missing_evidence == []


def test_malformed_contract_json_reads_empty() -> None:
    row = {
        "firmenname": "X",
        "score_components_json": "{kein json",
        "evidence_ids_json": '["ok", 1]',
        "contradicting_evidence_json": '"nur-string"',
        "missing_evidence_json": "",
    }
    p = _sqlite_row_to_hni(row)
    assert p.score_components == {}
    assert p.evidence_ids == ["ok", "1"]
    assert p.contradicting_evidence == []
    assert p.missing_evidence == []


def test_export_row_carries_contract_and_keeps_key_positions() -> None:
    """Export: 18 Spalten, Belege/Komponenten hinten, Match-Key (14/15) stabil."""
    row = _full_row(_contract_profile(), OLFTier.HOT)
    assert len(row) == 19
    assert row[14] == "HRB 999 B"  # Register-Nr-Position unveraendert
    assert str(row[15]).startswith("2026-09-01")  # Erstellt-Position unveraendert
    assert "handelsregister" in row[16] and "bundesanzeiger" in row[16]
    assert "liquidity=0.32" in row[17] and "ba_intent=0.25" in row[17]


def _scored_profile() -> HNIProfile:
    """Profil mit gespeicherten Scores (Liquditaet 0.8, Confidence 0.72, ...)."""
    return _contract_profile()


def _unscored_reimport() -> HNIProfile:
    """Score-loser Neu-Import derselben Firma (Defaults 0.0/None).

    Entspricht z. B. Apollo-Import (liquidity_score=0.0 = unscored) oder einem
    Lauf ohne Scoring: Der Docstring von ``upsert_lead`` verspricht
    nicht-zerstoererische Updates ("Existierende Werte bleiben erhalten,
    sofern das neue Profil dort nichts enthaelt").
    """
    return HNIProfile(
        entity_type="juristische_person",
        name="Vertrag GmbH",
        register_nr="HRB 999 B",
        sources=["apollo_import"],
        created_at=datetime.fromisoformat("2026-09-02T10:00:00"),
    )


def test_unscored_reimport_keeps_numeric_scores(tmp_path: Path) -> None:
    """Falsifier: Score-loser Reimport darf gespeicherte Numerik nicht auf 0.0 wischen."""
    db_path = tmp_path / "bl.db"
    _create_contract_ready_db(db_path)
    store = SqliteLeadStore(db_path)
    store.upsert_lead(_scored_profile())
    store.upsert_lead(_unscored_reimport())

    back = store.get_leads({"olf_export": True})[0]
    assert back.liquidity_score == 0.8
    assert back.confidence == 0.72
    assert back.luxury_score == 0.5
    assert back.ba_intent_score == 0.3
    assert back.evidence_ids == ["handelsregister", "bundesanzeiger"]
    assert back.score_components["liquidity"] == 0.32


def test_explicit_rescore_still_applies(tmp_path: Path) -> None:
    """Negativkontrolle (Gegenrichtung): echte Neu-Scores (!= 0.0) werden uebernommen."""
    db_path = tmp_path / "bl.db"
    _create_contract_ready_db(db_path)
    store = SqliteLeadStore(db_path)
    store.upsert_lead(_scored_profile())

    rescored = _scored_profile().model_copy(update={"liquidity_score": 0.95, "confidence": 0.9})
    store.upsert_lead(rescored)

    back = store.get_leads({"olf_export": True})[0]
    assert back.liquidity_score == 0.95
    assert back.confidence == 0.9
    # Unangetastete Scores bleiben.
    assert back.luxury_score == 0.5


def test_partial_reimport_updates_only_scored_fields(tmp_path: Path) -> None:
    """Teil-Update: nur gesetzte Felder aendern, Rest bleibt (Feldgranularitaet)."""
    db_path = tmp_path / "bl.db"
    _create_contract_ready_db(db_path)
    store = SqliteLeadStore(db_path)
    store.upsert_lead(_scored_profile())

    partial = _unscored_reimport().model_copy(update={"luxury_score": 0.77})
    store.upsert_lead(partial)

    back = store.get_leads({"olf_export": True})[0]
    assert back.luxury_score == 0.77
    assert back.liquidity_score == 0.8
    assert back.confidence == 0.72


def _db_tier(db_path: Path) -> object:
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT olf_tier FROM buyer_leads WHERE register_nr = 'HRB 999 B'"
        ).fetchone()
    assert row is not None
    return row[0]


def test_empty_tier_string_keeps_existing_tier(tmp_path: Path) -> None:
    """Symmetrie zu Textfeldern: olf_tier '' gilt als leer (NULLIF), nicht als Wert."""
    db_path = tmp_path / "bl.db"
    _create_contract_ready_db(db_path)
    store = SqliteLeadStore(db_path)
    store.upsert_lead(_contract_profile())
    assert _db_tier(db_path) == "HOT"

    blank = _contract_profile().model_copy(update={"olf_tier": ""})
    store.upsert_lead(blank)

    assert _db_tier(db_path) == "HOT"
