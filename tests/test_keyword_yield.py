"""Keyword-Yield: deterministische Attribution ohne falsche Kausalitaet.

Kontrakte (vgl. ``keyword_yield``-Docstring — DISCOVERY YIELD, kein
Business-Causality-Claim):
- Doppelter Input desselben Leads zaehlt 1x (Entity-Dedupe).
- Cross-Keyword-Lead [A,B] steht in beiden Zeilen, als shared markiert.
- Legacy ohne Keywords -> UNKNOWN-Bucket, kein Crash.
- DISCARD nie als Erfolg (hot/warm/qualified bleiben 0).
- Fehlende Evidence macht keinen HOT (Tier None -> unclassified).
- unique_yield nur mit Run-Stats, sonst None (kein Erfinden).
- yield_from_db liest reale buyer_leads (End-to-End ueber v3-UPSERT).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from legal_osint_tracker.models.entities import CompanyRecord
from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.keyword_yield import (
    UNKNOWN_KEYWORD,
    compute_keyword_yield,
    yield_from_db,
)
from run_discovery_v3 import upsert_buyer_leads_v3
from test_risk_score_persistence import _init_db


def _lead(
    name: str,
    reg: str,
    tier: str | None,
    keywords: list[str],
    telefon: str | None = None,
    email: str | None = None,
    evidence: list[str] | None = None,
) -> HNIProfile:
    return HNIProfile(
        entity_type="juristische_person",
        name=name,
        register_nr=reg,
        olf_tier=tier,
        kontakt_telefon=telefon,
        kontakt_email=email,
        evidence_ids=list(evidence or []),
        discovery_keywords=list(keywords),
        created_at=datetime.fromisoformat("2026-09-01T10:00:00"),
    )


def _by_kw(rows):
    return {r.keyword: r for r in rows}


def test_basic_aggregation_separates_volume_quality() -> None:
    """VOLUME vs QUALITY: 100x10 kann schlechter sein als 10x6."""
    leads = [_lead(f"Vol{i} GmbH", f"HRB {100 + i} B", "POOL", ["Volumen-KW"]) for i in range(10)]
    leads[0] = _lead("Vol0 GmbH", "HRB 100 B", "HOT", ["Volumen-KW"], telefon="030 1")
    leads += [
        _lead(
            f"Eff{i} GmbH",
            f"HRB {200 + i} B",
            "HOT" if i < 3 else "WARM",
            ["Effizienz-KW"],
            telefon=f"030 {i}",
        )
        for i in range(5)
    ]
    rows = _by_kw(compute_keyword_yield(leads))
    vol, eff = rows["Volumen-KW"], rows["Effizienz-KW"]
    assert (vol.discovered, vol.unique) == (10, 10)
    assert vol.hot_rate == 0.1
    assert eff.qualified_rate == 1.0
    assert eff.callable_rate == 1.0
    # Absolut mehr HOT beim Volumen-Keyword, relativ klar schlechter.
    assert vol.hot == 1 and eff.hot == 3
    assert eff.qualified_rate > vol.qualified_rate


def test_duplicate_input_counts_once() -> None:
    lead = _lead("Dup GmbH", "HRB 300 B", "HOT", ["KW"], telefon="030 1")
    rows = _by_kw(compute_keyword_yield([lead, lead, lead]))
    assert rows["KW"].discovered == 1
    assert rows["KW"].unique == 1
    assert rows["KW"].hot == 1


def test_cross_keyword_multi_touch_shared_not_causal() -> None:
    """Lead [A,B]: in beiden Zeilen je 1x + shared — keine fraktionale Attribution."""
    lead = _lead("Shared GmbH", "HRB 301 B", "WARM", ["A", "B"], telefon="030 1")
    solo = _lead("Solo GmbH", "HRB 302 B", "POOL", ["A"])
    rows = _by_kw(compute_keyword_yield([lead, solo]))
    assert rows["A"].discovered == 2 and rows["B"].discovered == 1
    assert rows["A"].shared == 1 and rows["B"].shared == 1
    assert rows["A"].warm == 1 and rows["B"].warm == 1
    # Keine Doppel-Erfindung: Summe der Zeilen-Discovered (3) > unique Leads (2).
    assert rows["A"].discovered + rows["B"].discovered == 3


def test_legacy_without_keywords_goes_unknown() -> None:
    lead = _lead("Alt GmbH", "HRB 303 B", "WARM", [], telefon="030 1")
    rows = _by_kw(compute_keyword_yield([lead]))
    assert list(rows) == [UNKNOWN_KEYWORD]
    assert rows[UNKNOWN_KEYWORD].discovered == 1
    assert rows[UNKNOWN_KEYWORD].warm == 1


def test_discard_never_counts_as_success() -> None:
    leads = [
        _lead("Weg GmbH", "HRB 304 B", "DISCARD", ["KW"]),
        _lead("Heiss GmbH", "HRB 305 B", "HOT", ["KW"], telefon="030 1"),
    ]
    row = _by_kw(compute_keyword_yield(leads))["KW"]
    assert row.discarded == 1
    assert row.discard_rate == 0.5
    assert row.hot == 1 and row.hot_rate == 0.5
    assert row.qualified_rate == 0.5  # DISCARD nicht in qualified


def test_missing_evidence_is_not_hot_quality() -> None:
    lead = _lead("Leer GmbH", "HRB 306 B", None, ["KW"])
    row = _by_kw(compute_keyword_yield([lead]))["KW"]
    assert row.hot == 0 and row.unclassified == 1
    assert row.avg_evidence == 0.0


def test_unique_yield_needs_run_stats() -> None:
    leads = [_lead(f"U{i} GmbH", f"HRB {400 + i} B", "POOL", ["KW"]) for i in range(4)]
    row = _by_kw(compute_keyword_yield(leads))["KW"]
    assert row.unique_yield is None  # ehrlich statt erfunden
    row2 = _by_kw(compute_keyword_yield(leads, {"KW": 100}))["KW"]
    assert row2.unique_yield == 0.04


def test_empty_input_yields_no_rows() -> None:
    assert compute_keyword_yield([]) == []


def test_case_variants_share_one_bucket() -> None:
    """Falsifier (Agent A): Lead1['Immobilien'] + Lead2['immobilien'] = 1 Zeile."""
    leads = [
        _lead("Case1 GmbH", "HRB 601 B", "HOT", ["Immobilien"], telefon="030 1"),
        _lead("Case2 GmbH", "HRB 602 B", "POOL", ["immobilien"]),
    ]
    rows = compute_keyword_yield(leads)
    assert len(rows) == 1
    assert rows[0].keyword == "Immobilien"  # first-seen gewinnt
    assert rows[0].discovered == 2
    assert rows[0].hot == 1
    # Run-Stats-Lookup ebenfalls case-insensitiv.
    rows2 = _by_kw(compute_keyword_yield(leads, {"IMMOBILIEN": 50}))
    assert rows2["Immobilien"].unique_yield == 0.04


def test_yield_from_db_end_to_end(tmp_path: Path) -> None:
    """DB -> Yield ohne Mocks: zwei v3-Runs (A, B) + Legacy-Zeile."""
    from datetime import UTC

    db = _init_db(tmp_path)

    def _company(name: str, reg: str, telefon: str = "") -> CompanyRecord:
        return CompanyRecord(
            firmenname=name,
            register_nr=reg,
            rechtsform="GmbH",
            sitz="Berlin",
            registergericht="AG Berlin",
            status="aktiv",
            letzte_eintragung_datum=None,
            quelle_url="https://hr.example/x",
            abfrage_timestamp=datetime.now(UTC),
            telefon=telefon or None,
        )

    def _row(name: str, reg: str, tier: str | None, kws: list[str], tel: str = "") -> tuple:
        hni = HNIProfile(
            entity_type="juristische_person",
            name=name,
            register_nr=reg,
            olf_tier=tier,
            kontakt_telefon=tel or None,
            discovery_keywords=kws,
        )
        # v3 persistiert Telefon aus dem CompanyRecord (Pipeline setzt beide).
        c = _company(name, reg, telefon=tel)
        return (c, 0.5, "{}", hni, 0, 0, "", "", None, None)

    upsert_buyer_leads_v3(
        db,
        [
            _row("A1 GmbH", "HRB 501 B", "HOT", ["Keyword A"], "030 1"),
            _row("A2 GmbH", "HRB 502 B", "WARM", ["Keyword A"]),
            _row("B1 GmbH", "HRB 503 B", "DISCARD", ["Keyword B"]),
        ],
        dry_run=False,
    )
    # Legacy-Zeile ohne Provenance direkt per SQL (simuliert Alt-Bestand).
    import sqlite3

    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO buyer_leads (register_nr, firmenname, liquidity_score,"
            " liquidity_score_json, entdeckt_am, zuletzt_aktualisiert)"
            " VALUES ('HRB 504 B', 'Alt GmbH', 0.3, '{}', '2026-01-01', '2026-01-01')"
        )
        conn.commit()

    rows = _by_kw(yield_from_db(db))
    assert rows["Keyword A"].hot == 1
    assert rows["Keyword A"].qualified_rate == 1.0
    assert rows["Keyword A"].callable == 1
    assert rows["Keyword B"].discarded == 1
    assert rows["Keyword B"].hot_rate == 0.0
    assert rows[UNKNOWN_KEYWORD].discovered == 1
