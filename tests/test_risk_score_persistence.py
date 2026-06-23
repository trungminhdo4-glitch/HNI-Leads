"""Tests fuer die Risk-Score-Persistenz-Fixes (Backlog #26, #27, #28, #36).

Beweist:
- #27: Wenn --include-negative-news NICHT gesetzt ist, bleibt ein bestehender risk_score
       erhalten (COALESCE-Verhalten).
- #26: Wenn News gescannt werden, werden risk_score UND last_news_check in die DB geschrieben.
       Auch bei RSS-Fehlern wird last_news_check gesetzt (Sichtbarkeit).
- #28: Beim Re-Hydrat aus buyer_leads in ein HNIProfile wird risk_score korrekt uebertragen.
- #36: SqliteLeadStore.upsert_lead() macht einen echten UPSERT (Insert + Update).
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.models.lead_store import (
    SqliteLeadStore,
    _sqlite_row_to_hni,
)
from legal_osint_tracker.sqlite_schema import ensure_buyer_leads_hni_profile_columns

import run_discovery_v3 as v3
from legal_osint_tracker.models.entities import (
    CompanyRecord,
    LiquidityScore,
    ScoreKomponenten,
)
from run_discovery_v3 import DiscoveryV3Config, upsert_buyer_leads_v3


def _make_company(reg_nr: str = "HRB 999") -> CompanyRecord:
    return CompanyRecord(
        firmenname="DemoCo GmbH",
        register_nr=reg_nr,
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="AG Berlin",
        status="aktiv",
        letzte_eintragung_datum=None,
        quelle_url=f"https://hr.example/{reg_nr.replace(' ', '_')}",
        abfrage_timestamp=datetime.now(UTC),
        geschaeftsfuehrer="Max Mustermann",
    )


def _make_liq(score: float = 0.6) -> LiquidityScore:
    return LiquidityScore(
        firmen_id="x",
        score=score,
        komponenten=ScoreKomponenten(
            kapitalerhoehung_detected=False,
            kapitalerhoehung_summe=None,
            gesellschafterwechsel_detected=False,
            presse_exit_signal=False,
            anzahl_meldungen_12m=0,
        ),
        letzte_aktivitaet=None,
        berechnet_am=datetime.now(UTC),
    )


def _make_hni() -> HNIProfile:
    return HNIProfile(
        entity_type="juristische_person",
        name="DemoCo GmbH",
        register_nr="HRB 999",
        liquidity_score=0.6,
    )


def _init_db(tmp_path: Path) -> Path:
    """Erzeugt eine vollstaendige Test-DB mit echtem Schema (via run_hni_discovery.ensure_schema)."""
    db = tmp_path / "buyer.db"
    # Echte Schema-Erzeugung nutzen, damit alle Spalten existieren (kein Mock-Schema).
    from run_hni_discovery import ensure_schema as _ensure_schema

    _ensure_schema(db)
    # Additive Spalten sicherstellen
    ensure_buyer_leads_hni_profile_columns(db)
    # Alle Spalten sicherstellen, die run_discovery_v3.upsert_buyer_leads_v3 braucht.
    # Manche Felder (z.B. ansprechpartner, last_news_check) werden nicht von der
    # schema-Funktion hinzugefuegt; hier pragmatisch ergaenzen.
    _ensure_full_v3_columns(db)
    return db


def _ensure_full_v3_columns(db: Path) -> None:
    """Stellt sicher, dass alle 40 Spalten der v3-INSERT existieren (idempotent)."""
    cols = {
        "ansprechpartner": "TEXT",
        "ansprechpartner_hash": "TEXT",
        "luxury_score": "REAL",
        "luxury_signals": "TEXT",
        "confidence": "REAL",
        "entity_type": "TEXT",
        "insolvenz_flag": "INTEGER",
        "olf_tier": "TEXT",
        "ba_intent_score": "REAL",
        "exit_value_eur": "REAL",
        "exit_event": "TEXT",
        "company_affiliation": "TEXT",
        "role": "TEXT",
        "hinweis": "TEXT",
        "entity_subtype": "TEXT",
        "risk_score": "REAL",
        "is_natural_person": "INTEGER",
        "asset_holding_company": "INTEGER",
        "luxury_buyer_signal": "INTEGER",
        "hni_trust_score": "INTEGER",
        "discovered_emails": "TEXT",
        "document_authors": "TEXT",
        "impressum_url": "TEXT",
        "last_news_check": "TEXT",
    }
    with sqlite3.connect(db) as conn:
        have = {row[1] for row in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()}
        for col, sql_t in cols.items():
            if col not in have:
                conn.execute(f"ALTER TABLE buyer_leads ADD COLUMN {col} {sql_t}")
        conn.commit()


def _seed_lead(db: Path, reg_nr: str, firmenname: str, risk: float, last_check: str) -> None:
    """Seed mit allen NOT-NULL-Feldern befuellt."""
    with sqlite3.connect(db) as conn:
        conn.execute(
            """
            INSERT INTO buyer_leads (
                register_nr, firmenname, liquidity_score, liquidity_score_json,
                entdeckt_am, zuletzt_aktualisiert, risk_score, last_news_check
            ) VALUES (?, ?, 0.5, '{}', '2026-01-01T00:00:00', '2026-01-01T00:00:00', ?, ?)
            """,
            (reg_nr, firmenname, risk, last_check),
        )
        conn.commit()


# -----------------------------------------------------------------------
# Backlog #27: bestehender risk_score wird NICHT ueberschrieben
# -----------------------------------------------------------------------
def test_risk_score_preserved_when_news_not_scanned(tmp_path: Path) -> None:
    """Backlog #27: Wenn risk_score_for_upsert=None, bleibt bestehender Wert (COALESCE)."""
    db = _init_db(tmp_path)
    # Bestehender Lead mit risk_score=0.7 (z.B. vorheriger Run mit --include-negative-news)
    _seed_lead(db, "HRB 999", "DemoCo GmbH", 0.7, "2026-06-01T10:00:00")

    # Neuer Run OHNE risk_score_for_upsert (Index 8 = None)
    c = _make_company()
    liq = _make_liq()
    hni = _make_hni()
    upsert_buyer_leads_v3(
        db,
        [(c, liq.score, "{}", hni, 0, 0, "", "", None, None)],
        dry_run=False,
    )

    with sqlite3.connect(db) as conn:
        rs = conn.execute(
            "SELECT risk_score, last_news_check FROM buyer_leads WHERE register_nr = 'HRB 999'"
        ).fetchone()
    assert rs is not None
    # Backlog #27: bestehender risk_score 0.7 muss erhalten sein, nicht auf 0.0 zurueckgesetzt.
    assert rs[0] == pytest.approx(0.7, abs=0.001), (
        f"Backlog #27 FAIL: bestehender risk_score 0.7 wurde ueberschrieben (jetzt {rs[0]})."
    )
    # last_news_check bleibt ebenfalls erhalten (nicht ueberschrieben, kein neuer Scan).
    assert rs[1] == "2026-06-01T10:00:00"


# -----------------------------------------------------------------------
# Backlog #26: risk_score + last_news_check werden bei Scan geschrieben
# -----------------------------------------------------------------------
def test_risk_score_and_news_check_persisted(tmp_path: Path) -> None:
    """Backlog #26: risk_score_for_upsert=float, last_news_check_iso=str werden geschrieben."""
    db = _init_db(tmp_path)
    c = _make_company()
    liq = _make_liq()
    hni = _make_hni()
    upsert_buyer_leads_v3(
        db,
        [(c, liq.score, "{}", hni, 0, 0, "", "", 0.85, "2026-06-23T12:00:00")],
        dry_run=False,
    )
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT risk_score, last_news_check FROM buyer_leads WHERE register_nr = 'HRB 999'"
        ).fetchone()
    assert row is not None
    assert row[0] == pytest.approx(0.85, abs=0.001)
    assert row[1] == "2026-06-23T12:00:00"


# -----------------------------------------------------------------------
# Backlog #26 (failure path): last_news_check wird auch bei RSS-Fehler gesetzt,
# risk_score bleibt NULL (kein Override bestehender).
# -----------------------------------------------------------------------
def test_last_news_check_set_even_on_rss_failure(tmp_path: Path) -> None:
    """Backlog #26: Bei RSS-Fehler wird last_news_check gesetzt (Sichtbarkeit), risk_score=None."""
    db = _init_db(tmp_path)
    # Bestehender Lead mit altem risk_score
    _seed_lead(db, "HRB 999", "DemoCo GmbH", 0.4, "2026-05-01T00:00:00")

    # Simuliere RSS-Fehler: risk_score_for_upsert=None, last_news_check_iso=now
    c = _make_company()
    liq = _make_liq()
    hni = _make_hni()
    upsert_buyer_leads_v3(
        db,
        [(c, liq.score, "{}", hni, 0, 0, "", "", None, "2026-06-23T13:00:00")],
        dry_run=False,
    )
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT risk_score, last_news_check FROM buyer_leads WHERE register_nr = 'HRB 999'"
        ).fetchone()
    assert row is not None
    # risk_score bleibt erhalten (COALESCE)
    assert row[0] == pytest.approx(0.4, abs=0.001)
    # last_news_check wurde aktualisiert
    assert row[1] == "2026-06-23T13:00:00"


# -----------------------------------------------------------------------
# Backlog #28: risk_score wird beim Re-Hydrat in HNIProfile uebertragen
# -----------------------------------------------------------------------
def test_risk_score_rehydrated_into_hni_profile() -> None:
    """Backlog #28: _sqlite_row_to_hni liest risk_score und gibt es im Profile zurueck."""
    row = {
        "register_nr": "HRB 999",
        "firmenname": "DemoCo GmbH",
        "liquidity_score": 0.6,
        "risk_score": 0.42,
        "luxury_score": 0.0,
        "ba_intent_score": 0.0,
        "confidence": 0.5,
        "entity_type": "juristische_person",
        "insolvenz_flag": 0,
        "telefon": None,
        "email": None,
        "quelle_url": None,
        "entdeckt_am": None,
    }
    p = _sqlite_row_to_hni(row)
    assert p.risk_score == pytest.approx(0.42, abs=0.001)
    assert p.name == "DemoCo GmbH"
    assert p.register_nr == "HRB 999"


# -----------------------------------------------------------------------
# Backlog #36: SqliteLeadStore.upsert_lead() — Insert + Update
# -----------------------------------------------------------------------
def test_sqlite_lead_store_upsert_insert_and_update(tmp_path: Path) -> None:
    """Backlog #36: SqliteLeadStore.upsert_lead() macht echten UPSERT."""
    db = _init_db(tmp_path)
    store = SqliteLeadStore(db)

    # Insert
    p1 = HNIProfile(
        entity_type="juristische_person",
        name="Acme GmbH",
        register_nr="HRB 100",
        liquidity_score=0.5,
        risk_score=0.2,
        kontakt_email="info@acme.de",
    )
    store.upsert_lead(p1)
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT firmenname, risk_score, email FROM buyer_leads WHERE register_nr = 'HRB 100'"
        ).fetchone()
    assert row is not None
    assert row[0] == "Acme GmbH"
    assert row[1] == pytest.approx(0.2, abs=0.001)
    assert row[2] == "info@acme.de"

    # Update mit neuem risk_score (sollte ueberschrieben werden)
    p2 = p1.model_copy(update={"risk_score": 0.9, "kontakt_telefon": "+49 30 12345"})
    store.upsert_lead(p2)
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT risk_score, email, telefon FROM buyer_leads WHERE register_nr = 'HRB 100'"
        ).fetchone()
    assert row[0] == pytest.approx(0.9, abs=0.001)
    # Email bleibt erhalten (im Update nicht angetastet)
    assert row[1] == "info@acme.de"
    # Telefon neu gesetzt
    assert row[2] == "+49 30 12345"


# -----------------------------------------------------------------------
# End-to-End: run_pipeline mit risk_score_for_upsert in to_db
# -----------------------------------------------------------------------
def test_run_pipeline_no_news_preserves_existing_risk(tmp_path: Path, monkeypatch) -> None:
    """End-to-End: Wenn cfg.include_negative_news=False, bleibt bestehender risk_score."""
    db = _init_db(tmp_path)
    _seed_lead(db, "HRB 999", "DemoCo GmbH", 0.55, "2026-06-15T08:00:00")

    monkeypatch.setattr(v3, "get_buyer_leads_db_path", lambda: db)
    monkeypatch.setattr(v3, "ensure_buyer_leads_hni_profile_columns", lambda *a, **k: None)
    import run_discovery_v2 as v2mod

    monkeypatch.setattr(v2mod, "ensure_discovery_v2_schema", lambda *a, **k: None)

    c = _make_company()

    class HR:
        def search_companies(self, *a, **k):
            return [c]

        def get_company_details(self, u):
            return {}

    class BA:
        def __init__(self, *a, **k):
            pass

        def get_reports(self, *a, **k):
            return []

    def _fake_liq_score(self, comp, anns):
        return _make_liq()

    monkeypatch.setattr(v3, "HandelsregisterClient", lambda: HR())
    monkeypatch.setattr(v3, "BundesanzeigerClient", BA)
    monkeypatch.setattr(v3.LiquidityScorer, "score", _fake_liq_score)

    rcfg = DiscoveryV3Config(
        schlagwort="X",
        homeowner_file=None,
        min_score=0.0,
        max_results=5,
        skip_insolvenz=True,
        dry_run=False,
        output="sqlite",
        bundesland="Berlin",
        ba_page_limit=1,
        skip_impressum=True,
        include_exits=False,
        include_foundations=False,
        include_northdata=False,
        skip_enrichment=False,
        min_confidence=0.1,
        debug_scores=False,
        resume=False,
        # include_negative_news defaults to False
    )
    v3.run_pipeline(rcfg)

    with sqlite3.connect(db) as conn:
        rs = conn.execute(
            "SELECT risk_score, last_news_check FROM buyer_leads WHERE register_nr = 'HRB 999'"
        ).fetchone()
    # Bestehender Wert muss erhalten sein
    assert rs[0] == pytest.approx(0.55, abs=0.001)
    assert rs[1] == "2026-06-15T08:00:00"
