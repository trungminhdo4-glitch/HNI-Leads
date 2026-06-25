"""Tests fuer Wave 34 HNI/Apollo Triple-Safety-Rail + neue Features.

P2: import_apollo_leads.py --execute-prod
P3: hni_export_ready_recovery.py --execute-prod + R1-R4
P5: apollo_import_blockers_w34.py (separate test file)
P6: safe_execution_guard.py tracked + staged checks (separate test file)
"""

from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

HNI_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HNI_ROOT / "scripts"))

import hni_export_ready_recovery  # noqa: E402
from hni_export_ready_recovery import infer_risk_score  # noqa: E402


# ---------------------------------------------------------------------------
# R1-R4 Tests (Wave 34)
# ---------------------------------------------------------------------------
def test_rule_r1_source_verified() -> None:
    """R1: risk=0.0 + data_source validiert + jur. Person + nicht insolvent -> 0.08."""
    derived, marker = infer_risk_score(
        liquidity_score=0.0,
        insolvenz_flag=0,
        last_news_check="",
        risk_score_raw=0.0,
        data_source="handelsregister",
        telefon="",
        website="",
        is_natural_person=0,
    )
    assert derived == 0.08
    assert marker == "#source_verified"


def test_rule_r2_phone_positive_signal() -> None:
    """R2: risk=0.0 + telefon + jur. Person -> 0.05 (auch ohne data_source)."""
    derived, marker = infer_risk_score(
        liquidity_score=0.0,
        insolvenz_flag=0,
        last_news_check="",
        risk_score_raw=0.0,
        data_source="",
        telefon="+49 30 12345",
        website="",
        is_natural_person=0,
    )
    assert derived == 0.05
    assert marker == "#phone_positive_signal"


def test_rule_r3_website_positive_signal() -> None:
    """R3: risk=0.0 + website + jur. Person -> 0.05."""
    derived, marker = infer_risk_score(
        liquidity_score=0.0,
        insolvenz_flag=0,
        last_news_check="",
        risk_score_raw=0.0,
        data_source="",
        telefon="",
        website="https://co2.de",
        is_natural_person=0,
    )
    assert derived == 0.05
    assert marker == "#website_positive_signal"


def test_rule_r4_liquidity_missing_stale_zero() -> None:
    """R4: risk=0.0 + liquidity=NULL + jur. Person -> 0.05."""
    derived, marker = infer_risk_score(
        liquidity_score=None,
        insolvenz_flag=0,
        last_news_check="",
        risk_score_raw=0.0,
        data_source="",
        telefon="",
        website="",
        is_natural_person=0,
    )
    assert derived == 0.05
    assert marker == "#liquidity_missing_stale_zero"


def test_rule_natural_person_blocked() -> None:
    """is_natural_person=1 → keine R1-R4 Inferenz."""
    derived, marker = infer_risk_score(
        liquidity_score=0.0,
        insolvenz_flag=0,
        last_news_check="",
        risk_score_raw=0.0,
        data_source="handelsregister",
        telefon="+49 30 123",
        website="https://co.de",
        is_natural_person=1,
    )
    assert derived is None
    assert marker is None


def test_rule_insolvenz_blocks() -> None:
    """insolvenz=1 → keine R1-R4 Inferenz."""
    derived, marker = infer_risk_score(
        liquidity_score=0.0,
        insolvenz_flag=1,
        last_news_check="",
        risk_score_raw=0.0,
        data_source="handelsregister",
        telefon="+49 30 123",
        website="https://co.de",
        is_natural_person=0,
    )
    assert derived is None
    assert marker is None


def test_rule_unresolved_data_source_blocks() -> None:
    """data_source='unresolved' → R1 nicht; R2/R3/R4 greifen weiter."""
    derived, marker = infer_risk_score(
        liquidity_score=0.0,
        insolvenz_flag=0,
        last_news_check="",
        risk_score_raw=0.0,
        data_source="unresolved",
        telefon="+49 30 123",
        website="",
        is_natural_person=0,
    )
    # R1 blockt (unresolved ≠ valid), R2 fires (telefon)
    assert derived == 0.05
    assert marker == "#phone_positive_signal"


# ---------------------------------------------------------------------------
# DOMAIN_BLOCKLIST Tests (Wave 34)
# ---------------------------------------------------------------------------
def test_domain_blocklist_creditreform() -> None:
    """creditreform.de ist jetzt in DOMAIN_BLOCKLIST."""
    assert "creditreform.de" in hni_export_ready_recovery.DOMAIN_BLOCKLIST


def test_domain_blocklist_dnb() -> None:
    assert "dnb.com" in hni_export_ready_recovery.DOMAIN_BLOCKLIST


def test_domain_blocklist_companyhouse() -> None:
    assert "companyhouse.de" in hni_export_ready_recovery.DOMAIN_BLOCKLIST


def test_domain_blocklist_northdata() -> None:
    """northdata.de + northdata.com sind blockiert."""
    assert "northdata.de" in hni_export_ready_recovery.DOMAIN_BLOCKLIST
    assert "northdata.com" in hni_export_ready_recovery.DOMAIN_BLOCKLIST


def test_build_email_candidates_blocked_creditreform() -> None:
    """creditreform.de → leere Kandidaten-Liste."""
    cands = hni_export_ready_recovery.build_email_candidates("creditreform.de")
    assert cands == []


# ---------------------------------------------------------------------------
# run_execute_prod Tests (Wave 34 Triple-Safety-Rail)
# ---------------------------------------------------------------------------
def _fixture_db_with_recovery(path: Path) -> Path:
    """5 Zeilen mit verschiedenen Heuristik-Profilen (juristische Personen)."""
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE buyer_leads (
            register_nr TEXT, firmenname TEXT, website TEXT, email TEXT,
            telefon TEXT, risk_score REAL, liquidity_score REAL,
            insolvenz_flag INTEGER, last_news_check TEXT,
            data_source TEXT, is_natural_person INTEGER
        )"""
    )
    rows = [
        (
            "HRB 1",
            "Co1",
            "https://www.co1.de/impressum",
            "",
            "+49 30 123",
            0.0,
            0.3,
            0,
            "2026-05-19",
            "handelsregister",
            0,
        ),
        (
            "HRB 2",
            "Co2",
            "https://shop.co2.de",
            "",
            "+49 30 124",
            0.0,
            0.5,
            0,
            "2026-04-10",
            "handelsregister",
            0,
        ),
        (
            "HRB 3",
            "Co3",
            "https://co3.de",
            "real@co3.de",
            "+49 30 125",
            0.0,
            0.0,
            0,
            "2026-01-01",
            "handelsregister",
            0,
        ),
        ("HRB 4", "Co4", "", "", "", 0.0, 0.0, 0, "", "handelsregister", 0),
        ("HRB 5", "Co5", "", "", "", 0.0, 0.5, 0, "2026-05-01", "handelsregister", 0),
    ]
    conn.executemany("INSERT INTO buyer_leads VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return path


def test_execute_prod_requires_i_understand(tmp_path: Path) -> None:
    """run_execute_prod ohne i_understand → ValueError."""
    db = _fixture_db_with_recovery(tmp_path / "test.db")
    backup = tmp_path / "backup.db"
    plan = tmp_path / "plan.json"
    try:
        hni_export_ready_recovery.run_execute_prod(db, backup, plan, i_understand=False)
    except ValueError as e:
        assert "i-understand" in str(e).lower() or "i_understand" in str(e).lower()
    else:
        raise AssertionError("expected ValueError")


def test_execute_prod_requires_plan_file(tmp_path: Path) -> None:
    """run_execute_prod ohne plan_path → FileNotFoundError."""
    db = _fixture_db_with_recovery(tmp_path / "test.db")
    backup = tmp_path / "backup.db"
    try:
        hni_export_ready_recovery.run_execute_prod(
            db, backup, tmp_path / "nonexistent.json", i_understand=True
        )
    except FileNotFoundError as e:
        assert "Plan-File" in str(e)
    else:
        raise AssertionError("expected FileNotFoundError")


def test_execute_prod_backup_must_not_exist(tmp_path: Path) -> None:
    """backup_path existiert bereits → FileExistsError."""
    db = _fixture_db_with_recovery(tmp_path / "test.db")
    target_sha = hashlib.sha256(db.read_bytes()).hexdigest()
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "db_sha256": target_sha,
                "n_risk_inferred_max": 5,
            }
        )
    )
    backup = tmp_path / "existing_backup.db"
    backup.write_text("placeholder")  # existiert bereits
    try:
        hni_export_ready_recovery.run_execute_prod(db, backup, plan, i_understand=True)
    except FileExistsError as e:
        assert "backup_path" in str(e)
    else:
        raise AssertionError("expected FileExistsError")


def test_execute_prod_plan_missing_required_field(tmp_path: Path) -> None:
    """Plan-JSON fehlt Pflichtfeld → ValueError."""
    db = _fixture_db_with_recovery(tmp_path / "test.db")
    backup = tmp_path / "backup_new.db"
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps({"schema_version": "1.0.0"})
    )  # db_sha256 + n_risk_inferred_max fehlen
    try:
        hni_export_ready_recovery.run_execute_prod(db, backup, plan, i_understand=True)
    except ValueError as e:
        assert "Pflichtfeld" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_execute_prod_plan_sha_mismatch(tmp_path: Path) -> None:
    """Plan-db_sha256 != target_sha → ValueError."""
    db = _fixture_db_with_recovery(tmp_path / "test.db")
    backup = tmp_path / "backup_new.db"
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "db_sha256": "WRONG_HASH",
                "n_risk_inferred_max": 5,
            }
        )
    )
    try:
        hni_export_ready_recovery.run_execute_prod(db, backup, plan, i_understand=True)
    except ValueError as e:
        assert "weicht" in str(e) or "ab" in str(e).lower()
    else:
        raise AssertionError("expected ValueError")


def test_execute_prod_happy_path_idempotent(tmp_path: Path) -> None:
    """Happy-Path: backup+plan OK, write erfolgt, hash-invariants erfüllt."""
    db = _fixture_db_with_recovery(tmp_path / "test.db")
    backup = tmp_path / "backup_w34.db"
    plan = tmp_path / "plan_w34.json"
    target_sha = hashlib.sha256(db.read_bytes()).hexdigest()
    plan.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "db_sha256": target_sha,
                "n_risk_inferred_max": 5,
            }
        )
    )
    pre_hash = hashlib.sha256(db.read_bytes()).hexdigest()
    result = hni_export_ready_recovery.run_execute_prod(db, backup, plan, i_understand=True)
    assert result["mode"] == "execute_prod"
    assert result["backup_path"] == str(backup)
    assert result["target_sha256_pre"] == pre_hash
    # 5 inferred writes (3 H4 + 1 H5 + 1 R2) → hash MUSS sich ändern
    assert result["target_sha256_delta"] == "changed"
    assert result["plan_verified"] is True
    assert result["n_written"] >= 5
    # Original-DB wurde mutiert (das ist OK für execute_prod auf Kopie)
    post_hash = hashlib.sha256(db.read_bytes()).hexdigest()
    assert post_hash != pre_hash
