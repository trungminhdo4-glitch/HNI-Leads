"""Skip-BA/Fast-Runs duerfen gespeicherte Scores nicht auf 0.0 wischen (v3-UPSERT).

Luecke: ``run_discovery_v3`` rechnet mit ``--skip-ba``/``--fast`` Liquidity 0.0,
BA-Intent 0.0 und Confidence aus Nullen — ``upsert_buyer_leads_v3`` schreibt
diese per plain ``excluded.x``-Overwrite ueber gespeicherte Werte (0.8 -> 0.0),
inkl. Score-JSONs/Komponenten. Ein Kontakt-Backfill degradiert so HOT-Leads.
Fix: optionales Tuple-Feld [10] ``preserve_scores`` (default False) — die
Pipeline setzt es bei ``skip_ba``; dann bleiben alle BA-abgeleiteten Felder
(Numerik per NULLIF-0.0, JSONs per Keep) erhalten, Kontakte/HR-Felder werden
weiter aktualisiert.
"""

from __future__ import annotations

import json as _json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from legal_osint_tracker.models.entities import CompanyRecord
from legal_osint_tracker.models.hni_profile import HNIProfile
from run_discovery_v3 import upsert_buyer_leads_v3
from test_risk_score_persistence import _init_db


def _company(reg_nr: str = "HRB 777", telefon: str = "") -> CompanyRecord:
    return CompanyRecord(
        firmenname="SkipCo GmbH",
        register_nr=reg_nr,
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="AG Berlin",
        status="aktiv",
        letzte_eintragung_datum=None,
        quelle_url="https://hr.example/skipco",
        abfrage_timestamp=datetime.now(UTC),
        geschaeftsfuehrer="Max Mustermann",
        telefon=telefon,
    )


def _scored_hni() -> HNIProfile:
    return HNIProfile(
        entity_type="juristische_person",
        name="SkipCo GmbH",
        register_nr="HRB 777",
        liquidity_score=0.8,
        confidence=0.72,
        luxury_score=0.5,
        ba_intent_score=0.3,
        risk_score=0.1,
        olf_tier="HOT",
        kontakt_telefon="030 1",
        score_components={"liquidity": 0.32, "luxury": 0.15, "ba_intent": 0.25},
        evidence_ids=["handelsregister", "bundesanzeiger"],
        contradicting_evidence=[],
        missing_evidence=["telefon_fehlt"],
        sources=["handelsregister", "bundesanzeiger"],
        created_at=datetime.fromisoformat("2026-09-01T10:00:00"),
    )


def _zero_hni() -> HNIProfile:
    """Skip-BA-Profil: gleiche Firma, unscored Defaults (Scores 0.0)."""
    return HNIProfile(
        entity_type="juristische_person",
        name="SkipCo GmbH",
        register_nr="HRB 777",
        sources=["handelsregister"],
        created_at=datetime.fromisoformat("2026-09-02T10:00:00"),
    )


def _row(
    company: CompanyRecord,
    hni: HNIProfile,
    score_json: str,
    liq_score: float,
    *extra,
) -> tuple:
    return (company, liq_score, score_json, hni, 0, 0, "", "", None, None, *extra)


def _read_scores(db: Path) -> dict:
    with sqlite3.connect(db) as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            "SELECT liquidity_score, confidence, luxury_score, ba_intent_score,"
            " liquidity_score_json, score_components_json, evidence_ids_json,"
            " telefon, olf_tier, insolvenz_flag FROM buyer_leads"
            " WHERE register_nr = 'HRB 777'"
        ).fetchone()
    assert r is not None
    return dict(r)


def _seed_full(db: Path) -> None:
    upsert_buyer_leads_v3(
        db,
        [_row(_company(), _scored_hni(), '{"kapitalerhoehung_summe": 500000}', 0.8)],
        dry_run=False,
    )
    # Score-Komponenten/Evidence wie ein echter Full-Run (Loop schreibt sie ueber
    # das HNI-Profil; hier direkt gesetzt, um das Seed kompakt zu halten).
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE buyer_leads SET score_components_json = ?, evidence_ids_json = ?,"
            " olf_tier = 'HOT', hinweis = 'Alt-Hinweis' WHERE register_nr = 'HRB 777'",
            (
                _json.dumps({"liquidity": 0.32, "luxury": 0.15, "ba_intent": 0.25}),
                _json.dumps(["handelsregister", "bundesanzeiger"]),
            ),
        )
        conn.commit()


def test_skipba_reimport_preserves_scores_and_jsons(tmp_path: Path) -> None:
    """Falsifier: preserve=True laesst BA-Felder stehen, Kontakte fliessen."""
    db = _init_db(tmp_path)
    _seed_full(db)

    upsert_buyer_leads_v3(
        db,
        [_row(_company(telefon="030 NEU"), _zero_hni(), '{"zero": true}', 0.0, True)],
        dry_run=False,
    )

    got = _read_scores(db)
    assert got["liquidity_score"] == 0.8
    assert got["confidence"] == 0.72
    assert got["luxury_score"] == 0.5
    assert got["ba_intent_score"] == 0.3
    assert got["olf_tier"] == "HOT"
    assert "500000" in (got["liquidity_score_json"] or "")
    assert "liquidity" in (got["score_components_json"] or "")
    assert "bundesanzeiger" in (got["evidence_ids_json"] or "")
    # Kontakt-Backfill (der eigentliche Job von --fast) wirkt trotzdem.
    assert got["telefon"] == "030 NEU"


def test_without_flag_zero_overwrites(tmp_path: Path) -> None:
    """Kontrast: ohne Flag bleibt Overwrite-Semantik (echte Fresh-Truth)."""
    db = _init_db(tmp_path)
    _seed_full(db)

    upsert_buyer_leads_v3(db, [_row(_company(), _zero_hni(), '{"zero": true}', 0.0)], dry_run=False)

    got = _read_scores(db)
    assert got["liquidity_score"] == 0.0


def test_preserve_applies_explicit_rescore(tmp_path: Path) -> None:
    """Negativkontrolle: echte Neu-Scores (!= 0.0) wirken auch mit Flag."""
    db = _init_db(tmp_path)
    _seed_full(db)

    rescored = _scored_hni().model_copy(update={"liquidity_score": 0.95})
    upsert_buyer_leads_v3(db, [_row(_company(), rescored, '{"neu": 1}', 0.95, True)], dry_run=False)

    got = _read_scores(db)
    assert got["liquidity_score"] == 0.95
    assert got["confidence"] == 0.72


def _seed_hot_lead(db: Path) -> None:
    """Vollstaendig gescorter HOT-Lead (Full-Run-Stand)."""
    with sqlite3.connect(db) as conn:
        conn.execute(
            """
            INSERT INTO buyer_leads (
                register_nr, firmenname, liquidity_score, liquidity_score_json,
                confidence, luxury_score, ba_intent_score, olf_tier, telefon,
                score_components_json, evidence_ids_json,
                entdeckt_am, zuletzt_aktualisiert
            ) VALUES (
                'HRB 777', 'SkipCo GmbH', 0.8, '{"kapitalerhoehung_summe": 500000}',
                0.72, 0.5, 0.3, 'HOT', '030 ALT',
                '{"liquidity": 0.32}', '["handelsregister", "bundesanzeiger"]',
                '2026-09-01T10:00:00', '2026-09-01T10:00:00'
            )
            """
        )
        conn.commit()


def test_pipeline_skipba_preserves_hot_lead_end_to_end(
    tmp_path: Path, monkeypatch
) -> None:
    """E2E: --skip-ba-Kontaktlauf degradiert keinen gespeicherten HOT-Lead."""
    import run_discovery_v2 as v2mod

    import run_discovery_v3 as v3
    from run_discovery_v3 import DiscoveryV3Config

    db = _init_db(tmp_path)
    _seed_hot_lead(db)

    monkeypatch.setattr(v3, "get_buyer_leads_db_path", lambda: db)
    monkeypatch.setattr(v3, "ensure_buyer_leads_hni_profile_columns", lambda *a, **k: None)
    monkeypatch.setattr(v2mod, "ensure_discovery_v2_schema", lambda *a, **k: None)
    monkeypatch.setenv("DISCOVERY_STATE_PATH", str(tmp_path / "state.json"))

    class HR:
        def search_companies(self, *a, **k):
            return [_company()]

        def get_company_details(self, u):
            return {}

    class BA:
        def __init__(self, *a, **k):
            pass

        def get_reports(self, *a, **k):
            return []

    monkeypatch.setattr(v3, "HandelsregisterClient", lambda: HR())
    monkeypatch.setattr(v3, "BundesanzeigerClient", BA)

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
        min_confidence=0.0,
        debug_scores=False,
        resume=False,
        skip_ba=True,
    )
    v3.run_pipeline(rcfg)

    got = _read_scores(db)
    assert got["liquidity_score"] == 0.8
    assert got["confidence"] == 0.72
    assert got["ba_intent_score"] == 0.3
    assert got["olf_tier"] == "HOT"
    assert "500000" in (got["liquidity_score_json"] or "")
    assert "bundesanzeiger" in (got["evidence_ids_json"] or "")


def test_preserve_with_fresh_insolvenz_drops_tier(tmp_path: Path) -> None:
    """Falsifier: frische Insolvenz + preserve -> kein staler HOT-Zombie."""
    db = _init_db(tmp_path)
    _seed_full(db)

    insolvent = _zero_hni().model_copy(update={"insolvenz_flag": True})
    upsert_buyer_leads_v3(
        db, [_row(_company(), insolvent, '{"zero": true}', 0.0, True)], dry_run=False
    )

    got = _read_scores(db)
    assert got["insolvenz_flag"] == 1
    assert got["olf_tier"] is None
    # Scores bleiben trotzdem erhalten (nur der Tier faellt).
    assert got["liquidity_score"] == 0.8
