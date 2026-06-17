"""Tests fuer scripts/import_apollo_leads.py.

Alle Fixtures sind SYNTHETISCH (keine echten Apollo-Daten, keine PII).
Benennung: synthetic_* fuer Daten-Fixtures.
"""

from __future__ import annotations

import csv
import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

import pytest

# ---------------------------------------------------------------------------
# Synthetic Apollo-CSV-Rows (als Python-Dicts — keine echten Daten)
# ---------------------------------------------------------------------------

SYNTHETIC_ROW_HIGH_QUALITY: dict[str, str] = {
    "tier": "luxury",
    "first_name": "Hans",
    "last_name": "Mustermann",
    "full_name": "Hans Mustermann",
    "title": "Geschaeftsfuehrer",
    "seniority": "c_suite",
    "company_name": "Synthetic Luxus GmbH",
    "company_website": "https://synthetic-luxus.example",
    "company_industry": "real estate",
    "company_size": "51-200",
    "company_location": "Berlin, Deutschland",
    "phone": "+49 30 9999001",
    "email": "hans.mustermann@synthetic-luxus.example",
    "linkedin_url": "",
    "source": "telefonbuch",
    "collected_at": "2026-05-25T10:00:00+00:00",
    "offene_gf_name": "Hans Mustermann",
    "offene_gf_position": "Geschaeftsfuehrer",
    "offene_company_number": "HRB 99001 B",
    "company_address": "Unter den Linden 1, 10117 Berlin",
    "_site_text_len": "5000",
    "_site_title": "Synthetic Luxus GmbH",
    "email_quality": "50",
    "quality_1_10": "7",
}

SYNTHETIC_ROW_BELOW_QUALITY: dict[str, str] = {
    "tier": "universal",
    "first_name": "",
    "last_name": "",
    "full_name": "",
    "title": "Installateur",
    "seniority": "",
    "company_name": "Synthetic Tiefbau GmbH",
    "company_website": "",
    "company_industry": "construction",
    "company_size": "1-10",
    "company_location": "Berlin",
    "phone": "+49 30 1111222",
    "email": "",
    "linkedin_url": "",
    "source": "telefonbuch",
    "collected_at": "2026-05-26T08:00:00+00:00",
    "offene_gf_name": "",
    "offene_gf_position": "",
    "offene_company_number": "",
    "company_address": "",
    "_site_text_len": "0",
    "_site_title": "",
    "email_quality": "0",
    "quality_1_10": "0",  # Unterhalb MIN_QUALITY_SCORE
}

SYNTHETIC_ROW_SUPPRESSED: dict[str, str] = {
    "tier": "premium",
    "first_name": "Erna",
    "last_name": "Sperrmann",
    "full_name": "Erna Sperrmann",
    "title": "Geschaeftsfuehrerin",
    "seniority": "c_suite",
    "company_name": "Synthetic Sperr GmbH",
    "company_website": "https://sperr.example",
    "company_industry": "financial services",
    "company_size": "11-50",
    "company_location": "Berlin",
    "phone": "+49 30 8888777",
    "email": "erna.sperrmann@sperr.example",
    "linkedin_url": "",
    "source": "gelbeseiten",
    "collected_at": "2026-05-27T12:00:00+00:00",
    "offene_gf_name": "",
    "offene_gf_position": "",
    "offene_company_number": "HRB 99002 B",
    "company_address": "",
    "_site_text_len": "1000",
    "_site_title": "Sperr GmbH",
    "email_quality": "50",
    "quality_1_10": "5",
}

SYNTHETIC_ROW_DUPLICATE: dict[str, str] = {
    **SYNTHETIC_ROW_HIGH_QUALITY,
    # Selber firmenname wie HIGH_QUALITY → Dedup/Merge-Pfad
    "company_name": "Synthetic Luxus GmbH",
    "email": "neues-email@synthetic-luxus.example",
    "title": "Prokurist",
    "collected_at": "2026-06-01T10:00:00+00:00",
    "quality_1_10": "8",
}


# ---------------------------------------------------------------------------
# Helper-Fixtures
# ---------------------------------------------------------------------------


def _write_synthetic_csv(tmp_path: Path, rows: list[dict[str, str]]) -> Path:
    """Schreibt Synthetic-Rows in eine temporaere CSV-Datei."""
    if not rows:
        raise ValueError("rows darf nicht leer sein")
    csv_path = tmp_path / "synthetic_apollo.csv"
    fieldnames = list(rows[0].keys())
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return csv_path


def _write_suppression(tmp_path: Path, entries: list[dict[str, Any]]) -> Path:
    """Schreibt eine synthetische Suppression-Liste."""
    path = tmp_path / "synthetic_suppression.json"
    path.write_text(json.dumps({"entries": entries}), encoding="utf-8")
    return path


def _create_minimal_db(tmp_path: Path) -> Path:
    """Erstellt eine buyer_leads.db mit dem noetigen Mindest-Schema."""
    db_path = tmp_path / "synthetic_buyer_leads.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE buyer_leads (
                register_nr TEXT,
                firmenname TEXT NOT NULL,
                geschaeftsfuehrer TEXT,
                rechtsform TEXT,
                sitz TEXT,
                registergericht TEXT,
                liquidity_score REAL NOT NULL DEFAULT 0.0,
                liquidity_score_json TEXT NOT NULL DEFAULT '{}',
                quelle_url TEXT,
                entdeckt_am TEXT NOT NULL,
                zuletzt_aktualisiert TEXT NOT NULL,
                website TEXT,
                telefon TEXT,
                email TEXT,
                unternehmensgegenstand TEXT,
                stammkapital_eur REAL,
                ansprechpartner TEXT,
                luxury_score REAL,
                luxury_signals TEXT,
                confidence REAL,
                entity_type TEXT,
                insolvenz_flag INTEGER,
                olf_tier TEXT,
                ba_intent_score REAL,
                role TEXT,
                hinweis TEXT,
                entity_subtype TEXT,
                data_source TEXT,
                hni_trust_score INTEGER,
                is_natural_person INTEGER,
                luxury_buyer_signal INTEGER,
                discovered_emails TEXT
            )
            """
        )
        conn.commit()
    return db_path


# ---------------------------------------------------------------------------
# Import aus scripts/ (nicht als Package installiert)
# ---------------------------------------------------------------------------
import sys
import importlib.util

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "import_apollo_leads.py"
_spec = importlib.util.spec_from_file_location("import_apollo_leads", _SCRIPT)
_mod = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(_mod)  # type: ignore[union-attr]

run_import = _mod.run_import
row_passes_quality_gate = _mod.row_passes_quality_gate
normalize_confidence = _mod.normalize_confidence
build_firmenname = _mod.build_firmenname
build_geschaeftsfuehrer = _mod.build_geschaeftsfuehrer
build_sitz = _mod.build_sitz
apollo_row_to_db_dict = _mod.apollo_row_to_db_dict
safe_log_name = _mod.safe_log_name
mask_person_name = _mod.mask_person_name
looks_like_company = _mod.looks_like_company
MIN_QUALITY_SCORE = _mod.MIN_QUALITY_SCORE
MIN_EMAIL_QUALITY = _mod.MIN_EMAIL_QUALITY
ApolloFeederContractError = _mod.ApolloFeederContractError


# ===========================================================================
# Unit-Tests: reine Transformationsfunktionen
# ===========================================================================


class TestNormalizeConfidence:
    def test_hundred_maps_to_one(self):
        assert normalize_confidence("100") == pytest.approx(1.0)

    def test_fifty_maps_to_half(self):
        assert normalize_confidence("50") == pytest.approx(0.5)

    def test_zero_maps_to_zero(self):
        assert normalize_confidence("0") == pytest.approx(0.0)

    def test_none_maps_to_zero(self):
        assert normalize_confidence(None) == pytest.approx(0.0)

    def test_garbage_maps_to_zero(self):
        assert normalize_confidence("abc") == pytest.approx(0.0)


class TestBuildFirmenname:
    def test_company_name_preferred(self):
        assert (
            build_firmenname({"company_name": "Acme GmbH", "full_name": "John Doe"}) == "Acme GmbH"
        )

    def test_full_name_fallback_when_no_company(self):
        assert build_firmenname({"company_name": "", "full_name": "John Doe"}) == "John Doe"

    def test_unbekannt_when_both_empty(self):
        assert build_firmenname({"company_name": "", "full_name": ""}) == "Unbekannt"


class TestBuildGeschaeftsfuehrer:
    def test_prefers_offene_gf_name(self):
        row = {"offene_gf_name": "Hr. Register", "first_name": "Hans", "last_name": "Meier"}
        assert build_geschaeftsfuehrer(row) == "Hr. Register"

    def test_falls_back_to_first_last(self):
        row = {"offene_gf_name": "", "first_name": "Hans", "last_name": "Meier", "full_name": ""}
        assert build_geschaeftsfuehrer(row) == "Hans Meier"

    def test_falls_back_to_full_name(self):
        row = {"offene_gf_name": "", "first_name": "", "last_name": "", "full_name": "Paul Schmitt"}
        assert build_geschaeftsfuehrer(row) == "Paul Schmitt"

    def test_none_when_all_empty(self):
        row = {"offene_gf_name": "", "first_name": "", "last_name": "", "full_name": ""}
        assert build_geschaeftsfuehrer(row) is None


class TestBuildSitz:
    def test_last_comma_segment(self):
        assert (
            build_sitz({"company_location": "Unter den Linden 1, 10117 Berlin"}) == "10117 Berlin"
        )

    def test_single_value(self):
        assert build_sitz({"company_location": "Berlin"}) == "Berlin"

    def test_none_when_empty(self):
        assert build_sitz({"company_location": ""}) is None


class TestQualityGate:
    def test_passes_with_valid_scores(self):
        row = {**SYNTHETIC_ROW_HIGH_QUALITY}
        assert row_passes_quality_gate(row) is True

    def test_fails_below_quality(self):
        row = {**SYNTHETIC_ROW_BELOW_QUALITY}
        assert row_passes_quality_gate(row) is False

    def test_fails_when_email_quality_too_low(self):
        row = {**SYNTHETIC_ROW_HIGH_QUALITY, "email_quality": "0"}
        assert row_passes_quality_gate(row) is False

    def test_passes_with_exact_thresholds(self):
        row = {
            **SYNTHETIC_ROW_HIGH_QUALITY,
            "quality_1_10": str(MIN_QUALITY_SCORE),
            "email_quality": str(MIN_EMAIL_QUALITY),
        }
        assert row_passes_quality_gate(row) is True


class TestApolloRowToDbDict:
    def test_liquidity_score_is_zero(self):
        db_dict = apollo_row_to_db_dict(SYNTHETIC_ROW_HIGH_QUALITY, "2026-06-13T00:00:00+00:00")
        assert db_dict["liquidity_score"] == pytest.approx(0.0)

    def test_liquidity_score_json_has_apollo_import_source(self):
        db_dict = apollo_row_to_db_dict(SYNTHETIC_ROW_HIGH_QUALITY, "2026-06-13T00:00:00+00:00")
        parsed = json.loads(db_dict["liquidity_score_json"])
        assert parsed.get("source") == "apollo_import"

    def test_luxury_olf_tier_mapping(self):
        db_dict = apollo_row_to_db_dict(
            {**SYNTHETIC_ROW_HIGH_QUALITY, "tier": "luxury"}, "2026-06-13T00:00:00+00:00"
        )
        assert db_dict["olf_tier"] == "HOT"

    def test_premium_olf_tier_mapping(self):
        db_dict = apollo_row_to_db_dict(
            {**SYNTHETIC_ROW_HIGH_QUALITY, "tier": "premium"}, "2026-06-13T00:00:00+00:00"
        )
        assert db_dict["olf_tier"] == "WARM"

    def test_c_suite_sets_natural_person(self):
        db_dict = apollo_row_to_db_dict(
            {**SYNTHETIC_ROW_HIGH_QUALITY, "seniority": "c_suite"}, "2026-06-13T00:00:00+00:00"
        )
        assert db_dict["is_natural_person"] == 1
        assert db_dict["entity_type"] == "natuerliche_person"

    def test_non_c_suite_sets_juristische_person(self):
        db_dict = apollo_row_to_db_dict(
            {**SYNTHETIC_ROW_HIGH_QUALITY, "seniority": "director"}, "2026-06-13T00:00:00+00:00"
        )
        assert db_dict["is_natural_person"] == 0
        assert db_dict["entity_type"] == "juristische_person"

    def test_confidence_from_email_quality(self):
        db_dict = apollo_row_to_db_dict(
            {**SYNTHETIC_ROW_HIGH_QUALITY, "email_quality": "50"}, "2026-06-13T00:00:00+00:00"
        )
        assert db_dict["confidence"] == pytest.approx(0.5)


# ===========================================================================
# Integration-Tests: run_import
# ===========================================================================


class TestRunImportDryRun:
    """dry_run=True darf NIEMALS Schreibzugriff auf die DB ausloesen."""

    def test_dry_run_makes_no_db_writes(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=True,
        )

        assert result["dry_run"] == 1
        assert result["inserted"] == 0
        assert result["merged"] == 0

        # DB muss leer geblieben sein
        with sqlite3.connect(db_path) as conn:
            count = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
        assert count == 0

    def test_dry_run_returns_correct_counts(self, tmp_path):
        # 1 high-quality + 1 below-quality
        csv_path = _write_synthetic_csv(
            tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY, SYNTHETIC_ROW_BELOW_QUALITY]
        )
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=True,
        )

        assert result["total"] == 2
        assert result["filtered_out"] == 1
        assert result["suppressed"] == 0
        assert result["inserted"] == 0


class TestFeederContractGate:
    """Pre-Import-Gate: fail-closed bei fehlenden hart-kritischen Spalten; tier = Degradation."""

    def test_missing_hard_critical_column_fails_closed(self, tmp_path):
        # Zeile OHNE email_quality-Spalte -> Header verletzt den Contract -> Abbruch VOR Import.
        row = {k: v for k, v in SYNTHETIC_ROW_HIGH_QUALITY.items() if k != "email_quality"}
        csv_path = _write_synthetic_csv(tmp_path, [row])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])
        with pytest.raises(ApolloFeederContractError):
            run_import(csv_path=csv_path, db_path=db_path, suppression_path=sup_path, dry_run=True)
        # DB unberuehrt
        with sqlite3.connect(db_path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0] == 0

    def test_missing_tier_column_degrades_but_imports(self, tmp_path):
        # Zeile OHNE tier-Spalte -> KEIN Abbruch, aber sichtbar als tier_missing gezaehlt.
        row = {k: v for k, v in SYNTHETIC_ROW_HIGH_QUALITY.items() if k != "tier"}
        csv_path = _write_synthetic_csv(tmp_path, [row])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])
        result = run_import(
            csv_path=csv_path, db_path=db_path, suppression_path=sup_path, dry_run=True
        )
        assert result["tier_missing"] == 1
        assert result["dry_run"] == 1
        assert result["inserted"] == 0

    def test_full_header_has_zero_tier_missing(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])
        result = run_import(
            csv_path=csv_path, db_path=db_path, suppression_path=sup_path, dry_run=True
        )
        assert result["tier_missing"] == 0


class TestDryRunSummaryReport:
    """Operator-Dry-run-Report: vollstaendige Zaehler, write_mode, KEINE PII."""

    def test_summary_has_would_import_and_write_mode(self, tmp_path):
        csv_path = _write_synthetic_csv(
            tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY, SYNTHETIC_ROW_BELOW_QUALITY]
        )
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        result = run_import(
            csv_path=csv_path, db_path=db_path, suppression_path=sup_path, dry_run=True
        )

        assert result["would_import"] == 1  # nur die High-Quality-Zeile
        assert result["write_mode"] == "dry_run"
        assert result["input_file"] == csv_path.name
        assert result["degraded_count"] == 0
        assert result["missing_signal_columns"] == []

    def test_would_import_equals_inserted_plus_merged_in_execute(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        result = run_import(
            csv_path=csv_path, db_path=db_path, suppression_path=sup_path, dry_run=False
        )

        assert result["write_mode"] == "execute"
        assert result["would_import"] == result["inserted"] + result["merged"] == 1

    def test_summary_json_contains_no_pii(self, tmp_path):
        """Der serialisierbare Report darf keinen Personennamen/keine Mail enthalten."""
        person_row = {
            **SYNTHETIC_ROW_HIGH_QUALITY,
            "company_name": "",
            "first_name": "Friedrich",
            "last_name": "Geheimhalt",
            "full_name": "Friedrich Geheimhalt",
            "offene_gf_name": "",
            "email": "f.geheimhalt@example.test",
            "phone": "+49 30 7654321",
        }
        csv_path = _write_synthetic_csv(tmp_path, [person_row])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        result = run_import(
            csv_path=csv_path, db_path=db_path, suppression_path=sup_path, dry_run=True
        )
        serialized = json.dumps(result)

        for pii in ("Geheimhalt", "Friedrich", "f.geheimhalt@example.test", "7654321"):
            assert pii not in serialized, f"PII im Dry-run-Report: {pii}"


class TestRunImportQualityGate:
    """Nur Records >= MIN_QUALITY_SCORE und >= MIN_EMAIL_QUALITY duerfen importiert werden."""

    def test_below_quality_records_rejected(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_BELOW_QUALITY])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=False,
        )

        assert result["filtered_out"] == 1
        assert result["inserted"] == 0

        with sqlite3.connect(db_path) as conn:
            count = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
        assert count == 0

    def test_high_quality_record_inserted(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=False,
        )

        assert result["inserted"] == 1
        assert result["filtered_out"] == 0

        with sqlite3.connect(db_path) as conn:
            count = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
        assert count == 1


class TestRunImportSuppressionGate:
    """Supprimierte Records duerfen NIEMALS die DB erreichen — egal ob dry_run oder execute."""

    def test_suppressed_by_company_blocked_in_execute(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_SUPPRESSED])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(
            tmp_path,
            [{"company": SYNTHETIC_ROW_SUPPRESSED["company_name"]}],
        )

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=False,
        )

        assert result["suppressed"] == 1
        assert result["inserted"] == 0

        with sqlite3.connect(db_path) as conn:
            count = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
        assert count == 0

    def test_suppressed_by_email_blocked_in_execute(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(
            tmp_path,
            [{"email": SYNTHETIC_ROW_HIGH_QUALITY["email"]}],
        )

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=False,
        )

        assert result["suppressed"] == 1
        assert result["inserted"] == 0

    def test_suppressed_by_phone_blocked_in_execute(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY])
        db_path = _create_minimal_db(tmp_path)
        # Suppression via Telefonnummer (dasselbe Suffix-Matching wie suppression.py)
        sup_path = _write_suppression(
            tmp_path,
            [{"phone": SYNTHETIC_ROW_HIGH_QUALITY["phone"]}],
        )

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=False,
        )

        assert result["suppressed"] == 1
        assert result["inserted"] == 0

    def test_unsuppressed_record_passes_gate(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY])
        db_path = _create_minimal_db(tmp_path)
        # Suppression-Eintrag fuer andere Firma
        sup_path = _write_suppression(
            tmp_path,
            [{"company": "Completely Different GmbH"}],
        )

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=False,
        )

        assert result["suppressed"] == 0
        assert result["inserted"] == 1

    def test_suppressed_in_dry_run_still_counted(self, tmp_path):
        """Suppression-Zaehler muss auch im dry_run korrekt sein."""
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(
            tmp_path,
            [{"company": SYNTHETIC_ROW_HIGH_QUALITY["company_name"]}],
        )

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=True,
        )

        assert result["suppressed"] == 1
        assert result["inserted"] == 0


class TestRunImportDedup:
    """Duplikat-Records werden via merge_profiles-Logik zusammengefuehrt, nicht doppelt eingefuegt."""

    def test_duplicate_triggers_merge_not_insert(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_DUPLICATE])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        # Erst-Import: Basis-Record anlegen
        first_csv = _write_synthetic_csv(
            tmp_path / "first.csv" if False else tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY]
        )
        # Direkt in DB schreiben (simuliert einen bereits vorhandenen Eintrag)
        now_iso = "2026-06-13T00:00:00+00:00"
        import importlib.util as _ilu

        spec = _ilu.spec_from_file_location("import_apollo_leads", _SCRIPT)
        mod = _ilu.module_from_spec(spec)  # type: ignore[arg-type]
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        initial_dict = mod.apollo_row_to_db_dict(SYNTHETIC_ROW_HIGH_QUALITY, now_iso)
        with sqlite3.connect(db_path) as conn:
            cols = ", ".join(initial_dict.keys())
            placeholders = ", ".join("?" for _ in initial_dict)
            conn.execute(
                "INSERT INTO buyer_leads (%s) VALUES (%s)" % (cols, placeholders),
                list(initial_dict.values()),
            )
            conn.commit()

        # Zweiter Import mit gleichem firmenname → Merge
        result = run_import(
            csv_path=_write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_DUPLICATE]),
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=False,
        )

        assert result["inserted"] == 0
        assert result["merged"] == 1

        # DB-Zeilen-Anzahl bleibt 1
        with sqlite3.connect(db_path) as conn:
            count = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
        assert count == 1

    def test_new_record_inserts(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=False,
        )

        assert result["inserted"] == 1
        assert result["merged"] == 0


class TestRunImportLiquidityProvenance:
    """liquidity_score muss 0.0 sein und liquidity_score_json muss apollo_import als source enthalten."""

    def test_inserted_row_has_zero_liquidity(self, tmp_path):
        csv_path = _write_synthetic_csv(tmp_path, [SYNTHETIC_ROW_HIGH_QUALITY])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=False,
        )

        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM buyer_leads LIMIT 1").fetchone()

        assert row is not None
        assert row["liquidity_score"] == pytest.approx(0.0)
        parsed_json = json.loads(row["liquidity_score_json"])
        assert parsed_json.get("source") == "apollo_import"


# ===========================================================================
# Privacy: keine Personennamen im Klartext in Logs (DSGVO-Datenminimierung)
# ===========================================================================


class TestLooksLikeCompany:
    def test_legal_form_marks_company(self):
        assert looks_like_company("Synthetic Luxus GmbH") is True
        assert looks_like_company("Beispiel AG") is True
        assert looks_like_company("Muster UG (haftungsbeschraenkt)") is True

    def test_bare_person_name_is_not_company(self):
        assert looks_like_company("Hans Mustermann") is False
        assert looks_like_company("") is False


class TestMaskPersonName:
    def test_masks_each_token_to_initial(self):
        assert mask_person_name("Hans Mustermann") == "H*** M***"

    def test_empty_name_is_anonymous(self):
        assert mask_person_name("") == "<anonym>"


class TestSafeLogName:
    def test_company_name_logged_in_clear(self):
        assert safe_log_name({"firmenname": "Synthetic Luxus GmbH"}) == "Synthetic Luxus GmbH"

    def test_person_fallback_name_is_masked(self):
        # firmenname == full_name (company_name war leer) -> potenzielle Person
        assert safe_log_name({"firmenname": "Hans Mustermann"}) == "H*** M***"

    def test_missing_name_is_unbekannt(self):
        assert safe_log_name({}) == "Unbekannt"


class TestImportLogsNoPII:
    """run_import darf keinen rechtsformlosen (Personen-)Namen im Klartext loggen."""

    PERSON_FALLBACK_ROW: dict[str, str] = {
        **SYNTHETIC_ROW_HIGH_QUALITY,
        "company_name": "",  # -> firmenname faellt auf full_name zurueck
        "first_name": "Friedrich",
        "last_name": "Geheimhalt",
        "full_name": "Friedrich Geheimhalt",
        "offene_gf_name": "",
        "email": "f.geheimhalt@example.test",
    }

    def test_dry_run_does_not_log_person_name(self, tmp_path, caplog):
        csv_path = _write_synthetic_csv(tmp_path, [self.PERSON_FALLBACK_ROW])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        with caplog.at_level(logging.INFO):
            run_import(
                csv_path=csv_path,
                db_path=db_path,
                suppression_path=sup_path,
                dry_run=True,
            )

        # Klartext-Personenname darf NICHT in den Logs erscheinen ...
        assert "Geheimhalt" not in caplog.text
        assert "Friedrich Geheimhalt" not in caplog.text
        # ... die maskierte Form aber schon (Sample-Log im dry_run).
        assert "F*** G***" in caplog.text

    def test_execute_insert_does_not_log_person_name(self, tmp_path, caplog):
        csv_path = _write_synthetic_csv(tmp_path, [self.PERSON_FALLBACK_ROW])
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        with caplog.at_level(logging.INFO):
            run_import(
                csv_path=csv_path,
                db_path=db_path,
                suppression_path=sup_path,
                dry_run=False,
            )

        assert "Geheimhalt" not in caplog.text
        assert "F*** G***" in caplog.text


class TestSyntheticDryRunOperatorPath:
    """Operator-Pilot: externe synthetische CSV in tmp_path, dry_run=True, kein DB-Write.

    Dieser Test reproduziert den manuellen Befehl
    ``python scripts/import_apollo_leads.py --csv <path> --dry-run``
    in einer isolierten Testumgebung. Er ist die Grundlage fuer die Doku
    ``docs/apollo_synthetic_pilot.md`` und verifiziert, dass:

    1. ein externer CSV-Pfad (nicht im data/feeds/apollo/) akzeptiert wird,
    2. dry_run=True keine Writes auf die uebergebene DB ausfuehrt,
    3. die Summary-Werte (would_import, filtered_out, write_mode)
       der Operator-Erwartung entsprechen.
    """

    SYNTHETIC_PILOT_ROWS: list[dict[str, str]] = [
        {
            **SYNTHETIC_ROW_HIGH_QUALITY,
            "company_name": "Syn Pilot GmbH",
            "first_name": "Max",
            "last_name": "Pilot",
            "full_name": "Max Pilot",
            "offene_gf_name": "Max Pilot",
        },
        {
            **SYNTHETIC_ROW_HIGH_QUALITY,
            "company_name": "Syn Pilot AG",
            "first_name": "",
            "last_name": "",
            "full_name": "",
            "offene_gf_name": "",
            "offene_company_number": "HRB 99999 B",
        },
        {
            **SYNTHETIC_ROW_BELOW_QUALITY,
            "company_name": "Syn Pilot LowQuality GmbH",
        },
    ]

    def test_external_csv_path_is_accepted(self, tmp_path):
        """Externe CSV ausserhalb data/feeds/apollo/ wird gelesen (kein Working-Tree-Clutter)."""
        csv_path = _write_synthetic_csv(tmp_path, self.SYNTHETIC_PILOT_ROWS)
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=True,
        )

        assert result["input_file"] == csv_path.name
        assert result["total"] == len(self.SYNTHETIC_PILOT_ROWS)

    def test_dry_run_does_not_touch_db(self, tmp_path):
        """dry_run=True fuehrt KEINEN Insert/Merge aus; DB-Datei bleibt unmodifiziert."""
        csv_path = _write_synthetic_csv(tmp_path, self.SYNTHETIC_PILOT_ROWS)
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        size_before = db_path.stat().st_size
        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=True,
        )
        size_after = db_path.stat().st_size

        # dry-run summary-Flags
        assert result["dry_run"] == 1
        assert result["write_mode"] == "dry_run"
        assert result["inserted"] == 0
        assert result["merged"] == 0
        # DB-Datei wurde nicht angefasst (kein Insert erzeugt zusaetzliche Pages).
        assert size_after == size_before

    def test_pilot_summary_matches_quality_gate(self, tmp_path):
        """Quality-Gate filtert Sub-Threshold-Zeilen; would_import = total - filtered_out - suppressed."""
        csv_path = _write_synthetic_csv(tmp_path, self.SYNTHETIC_PILOT_ROWS)
        db_path = _create_minimal_db(tmp_path)
        sup_path = _write_suppression(tmp_path, [])

        result = run_import(
            csv_path=csv_path,
            db_path=db_path,
            suppression_path=sup_path,
            dry_run=True,
        )

        # 2 HIGH_QUALITY (quality=7, email_quality=50) + 1 BELOW_QUALITY (quality=0, email_quality=0)
        assert result["total"] == 3
        assert result["filtered_out"] == 1
        assert result["suppressed"] == 0
        assert result["would_import"] == 2
        assert result["missing_signal_columns"] == []
