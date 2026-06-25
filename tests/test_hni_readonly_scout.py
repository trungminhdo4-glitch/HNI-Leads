"""Tests fuer hni_readonly_scout — Wave 28 + Gate (Wave 29).

Coverage:
- _open_readonly: PRAGMA query_only enforced, missing DB
- scout_hni_quality: aggregat-Metriken auf In-Memory-DB
- n_export_ready, n_manual_review Berechnung
- no PII im Output (nur Spaltennamen + Counts)
- read-only: nach scout kann kein INSERT ausgefuehrt werden
- run_hni_quality_gate (Wave 29): Hard-Failure + Warning-Pfade
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

HNI_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HNI_ROOT / "scripts"))

import hni_readonly_scout  # noqa: E402  full module access for monkeypatch
from hni_readonly_scout import (  # noqa: E402
    _open_readonly,
    run_hni_quality_gate,
    scout_hni_quality,
)


def _fixture_db(path: Path) -> Path:
    """Erstellt eine Test-DB mit 5 Zeilen in buyer_leads."""
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE buyer_leads (
            register_nr TEXT, firmenname TEXT, telefon TEXT, email TEXT,
            risk_score REAL, last_news_check TEXT, data_source TEXT,
            liquidity_score REAL, confidence REAL, insolvenz_flag INTEGER,
            is_natural_person INTEGER
        )"""
    )
    rows = [
        # 1: Export-ready (phone+email+risk+register)
        ("HRB 1", "Co1", "+49 30 1", "info@co1.de", 0.5, "2026-01-01", "apollo", 0.3, 0.8, 0, 0),
        # 2: Missing phone
        ("HRB 2", "Co2", "", "info@co2.de", 0.4, "2026-01-01", "apollo", 0.3, 0.8, 0, 0),
        # 3: Missing email
        ("HRB 3", "Co3", "+49 30 3", "", 0.6, "2026-01-01", "apollo", 0.4, 0.7, 0, 0),
        # 4: Natural person
        ("HRB 4", "Co4", "+49 30 4", "info@co4.de", 0.5, "", "apollo", None, 0.8, 0, 1),
        # 5: Insolvenz
        ("HRB 5", "Co5", "+49 30 5", "info@co5.de", 0.5, "2026-01-01", "apollo", 0.3, 0.8, 1, 0),
    ]
    conn.executemany("INSERT INTO buyer_leads VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return path


# ------------------------------------------------------------------
# _open_readonly
# ------------------------------------------------------------------
def test_open_readonly_enforces_query_only() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.close()
    try:
        ro = _open_readonly(db_path)
        try:
            with ro:
                # INSERT muss fehlschlagen
                try:
                    ro.execute("INSERT INTO t VALUES (1)")
                    raise AssertionError("INSERT sollte fehlschlagen")
                except sqlite3.Error:
                    pass
        finally:
            ro.close()
    finally:
        db_path.unlink(missing_ok=True)


def test_open_readonly_missing_raises() -> None:
    try:
        _open_readonly(Path("/nonexistent/db.db"))
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("expected FileNotFoundError")


# ------------------------------------------------------------------
# scout_hni_quality
# ------------------------------------------------------------------
def test_scout_aggregates() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        s = scout_hni_quality(db_path, output_path=None)
        assert s["n_total"] == 5
        assert s["n_with_phone"] == 4  # Co1, Co3, Co4, Co5
        assert s["n_with_email"] == 4  # Co1, Co2, Co4, Co5
        # Export-ready: phone+email+risk_score+register_nr.
        # Co1, Co4, Co5 haben alle 4. Co2 hat kein phone, Co3 hat kein email.
        assert s["n_export_ready"] == 3
        # Co4 (natural_person=1, liquidity=NULL) → manual_review
        assert s["n_manual_review"] == 1
        assert s["n_insolvenz_flag"] == 1
        assert s["n_natural_person"] == 1
    finally:
        db_path.unlink(missing_ok=True)


def test_scout_no_pii() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        s = scout_hni_quality(db_path, output_path=None)
        # PII-Felder duerfen NICHT als Key im Output sein
        for pii in (
            "firmenname",
            "telefon",
            "email",
            "ansprechpartner",
            "register_nr",
        ):
            assert pii not in s, f"PII im Output: {pii}"
    finally:
        db_path.unlink(missing_ok=True)


def test_scout_empty_db() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE buyer_leads (id INTEGER)")
    conn.close()
    try:
        s = scout_hni_quality(db_path, output_path=None)
        assert s["n_total"] == 0
        assert s["n_with_phone"] == 0
    finally:
        db_path.unlink(missing_ok=True)


def test_scout_db_without_buyer_leads() -> None:
    """DB ohne buyer_leads Tabelle: n_total=0, kein Crash."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE other (x INTEGER)")
    conn.close()
    try:
        s = scout_hni_quality(db_path, output_path=None)
        assert s["n_total"] == 0
        assert s["tables"] == ["other"]
    finally:
        db_path.unlink(missing_ok=True)


# ------------------------------------------------------------------
# run_hni_quality_gate (Wave 29)
# ------------------------------------------------------------------
def test_gate_pass_with_healthy_data() -> None:
    """Healthy summary → passed=True, exit_code=0."""
    summary = {
        "db_path": "/tmp/x.db",
        "n_total": 50,
        "tables": ["buyer_leads"],
        "n_export_ready": 10,
        "n_missing_data_source": 0,
        "n_natural_person": 5,
        "n_insolvenz_flag": 0,
        "supp_list_exists": True,
    }
    g = run_hni_quality_gate(summary)
    assert g["passed"] is True
    assert g["exit_code"] == 0
    assert g["hard_failures"] == []


def test_gate_warn_when_n_export_ready_zero() -> None:
    """n_export_ready=0 ist warning, kein hard_fail (Datenlage)."""
    summary = {
        "db_path": "/tmp/x.db",
        "n_total": 50,
        "tables": ["buyer_leads"],
        "n_export_ready": 0,
        "n_missing_data_source": 50,
        "n_natural_person": 0,
        "n_insolvenz_flag": 0,
        "supp_list_exists": True,
    }
    g = run_hni_quality_gate(summary)
    assert g["passed"] is True  # keine hard_failures
    assert any("n_export_ready=0" in w for w in g["warnings"])


def test_gate_warn_missing_suppression_list() -> None:
    """Fehlende suppression_list.json → warning (Owner-Aktion)."""
    summary = {
        "db_path": "/tmp/x.db",
        "n_total": 50,
        "tables": ["buyer_leads"],
        "n_export_ready": 10,
        "n_missing_data_source": 0,
        "n_natural_person": 0,
        "n_insolvenz_flag": 0,
        "supp_list_exists": False,
    }
    g = run_hni_quality_gate(summary)
    assert g["passed"] is True  # warning only
    assert any("suppression_list.json FEHLT" in w for w in g["warnings"])
    # Owner-Hinweis auf example.json
    assert any("suppression_list.example.json" in w for w in g["warnings"])


def test_gate_warn_natural_person() -> None:
    """Natural-Person Leads → warning (DSGVO-Art-21-Empfehlung)."""
    summary = {
        "db_path": "/tmp/x.db",
        "n_total": 50,
        "tables": ["buyer_leads"],
        "n_export_ready": 10,
        "n_missing_data_source": 0,
        "n_natural_person": 20,
        "n_insolvenz_flag": 0,
        "supp_list_exists": True,
    }
    g = run_hni_quality_gate(summary)
    assert any("n_natural_person=20" in w for w in g["warnings"])


def test_gate_hard_fail_empty_db() -> None:
    """n_total=0 + keine tables → hard_fail, exit_code=2 (DB nicht lesbar)."""
    summary = {
        "db_path": "/tmp/missing.db",
        "n_total": 0,
        "tables": [],
        "n_export_ready": 0,
        "n_missing_data_source": 0,
        "n_natural_person": 0,
        "n_insolvenz_flag": 0,
        "supp_list_exists": False,
    }
    g = run_hni_quality_gate(summary)
    assert g["passed"] is False
    assert g["exit_code"] == 2
    assert any(f.get("rule") == "n_total_positive" for f in g["hard_failures"])


def test_gate_hard_fail_db_path_missing() -> None:
    """summary.db_path leer → hard_fail."""
    summary = {
        "db_path": None,
        "n_total": 50,
        "tables": ["buyer_leads"],
        "n_export_ready": 10,
        "n_missing_data_source": 0,
        "n_natural_person": 0,
        "n_insolvenz_flag": 0,
        "supp_list_exists": True,
    }
    g = run_hni_quality_gate(summary)
    assert g["passed"] is False
    assert any(f.get("rule") == "db_path_missing" for f in g["hard_failures"])


def test_gate_real_hni_db_wave_28_state() -> None:
    """Gate gegen echte HNI-DB (Stand 2026-06-23): passed, 3-4 warnings.

    Wave 31: Suppression-List existiert jetzt (init via --init-suppression-list),
    also nur 3 warnings: n_export_ready, n_missing_data_source, n_natural_person.
    """
    db_path = HNI_ROOT / "buyer_leads.db"
    if not db_path.exists():
        return  # Skip wenn DB fehlt (CI-Edge-Case)
    s = scout_hni_quality(db_path, output_path=None)
    g = run_hni_quality_gate(s)
    # Erwartung: passed=True
    assert g["passed"] is True
    assert g["exit_code"] == 0
    assert len(g["warnings"]) >= 2  # mind. 2 warnings: n_export_ready, n_natural_person
    # (Wave 33: data_source ist jetzt befuellt → 3. warning entfaellt)
    # Wave 31: Suppression-List existiert, also suppression_list-FEHLT-Warning
    # darf NICHT mehr da sein
    if s.get("supp_list_exists"):
        assert not any("suppression_list.json FEHLT" in w for w in g["warnings"])


# ------------------------------------------------------------------
# Wave 30: --init-suppression-list + malformed + strict
# ------------------------------------------------------------------
def test_init_suppression_list_creates_file(tmp_path, monkeypatch) -> None:
    """Init erstellt leere/structurkonforme Datei ohne PII."""
    from pathlib import Path
    import json
    import tempfile
    import subprocess
    import sys

    # Daten-Subdir in tmp_path statt HNI_ROOT/data
    fake_data = tmp_path / "data"
    fake_data.mkdir(parents=True, exist_ok=True)

    # Patch HNI_ROOT in hni_readonly_scout Modul
    import hni_readonly_scout

    monkeypatch.setattr(hni_readonly_scout, "HNI_ROOT", tmp_path)
    monkeypatch.setattr(
        hni_readonly_scout, "DEFAULT_SUPP_LIST", fake_data / "suppression_list.json"
    )

    rc = hni_readonly_scout._init_suppression_list()
    assert rc == 0
    target = fake_data / "suppression_list.json"
    assert target.exists()
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["entries"] == []
    assert "last_updated" in data
    # No PII keywords in file
    raw = target.read_text(encoding="utf-8").lower()
    for pii in ("email", "telefon", "name", "address"):
        assert pii not in raw or pii in ("_schema",)  # erlaubt nur in schema key


def test_init_suppression_list_does_not_overwrite(tmp_path, monkeypatch) -> None:
    """Init ueberschreibt vorhandene Datei NICHT."""
    import hni_readonly_scout

    fake_data = tmp_path / "data"
    fake_data.mkdir(parents=True, exist_ok=True)
    target = fake_data / "suppression_list.json"
    target.write_text("ALREADY_EXISTS", encoding="utf-8")
    monkeypatch.setattr(hni_readonly_scout, "HNI_ROOT", tmp_path)
    monkeypatch.setattr(hni_readonly_scout, "DEFAULT_SUPP_LIST", target)

    rc = hni_readonly_scout._init_suppression_list()
    assert rc == 0
    assert target.read_text(encoding="utf-8") == "ALREADY_EXISTS"


def test_gate_malformed_suppression_hard_fail() -> None:
    """Malformed suppression_list.json → hard_fail in Gate."""
    summary = {
        "db_path": "/tmp/x.db",
        "n_total": 50,
        "tables": ["buyer_leads"],
        "n_export_ready": 10,
        "n_missing_data_source": 0,
        "n_natural_person": 0,
        "n_insolvenz_flag": 0,
        "supp_list_exists": True,
        "supp_list_malformed": "unerwartete Struktur: int (erwartet list oder dict)",
    }
    g = hni_readonly_scout.run_hni_quality_gate(summary)
    assert g["passed"] is False
    assert any(f.get("rule") == "supp_list_malformed" for f in g["hard_failures"])


def test_gate_strict_mode_promotes_warnings_to_failures() -> None:
    """--strict: warnings werden zu hard_failures."""
    summary = {
        "db_path": "/tmp/x.db",
        "n_total": 50,
        "tables": ["buyer_leads"],
        "n_export_ready": 0,  # warning
        "n_missing_data_source": 50,  # warning
        "n_natural_person": 5,  # warning
        "n_insolvenz_flag": 0,
        "supp_list_exists": False,  # warning
    }
    # non-strict: passed, 4 warnings
    g_soft = hni_readonly_scout.run_hni_quality_gate(summary, strict=False)
    assert g_soft["passed"] is True
    assert len(g_soft["warnings"]) >= 3
    assert len(g_soft["hard_failures"]) == 0

    # strict: not passed, 4 hard_failures
    g_strict = hni_readonly_scout.run_hni_quality_gate(summary, strict=True)
    assert g_strict["passed"] is False
    assert g_strict["strict_mode"] is True
    assert len(g_strict["warnings"]) == 0
    assert len(g_strict["hard_failures"]) >= 3
    assert g_strict["exit_code"] == 1
    assert any(f.get("rule") == "warning_in_strict" for f in g_strict["hard_failures"])


def test_gate_with_empty_suppression_list_soft_passes() -> None:
    """Leere aber existente suppression_list.json → soft pass."""
    summary = {
        "db_path": "/tmp/x.db",
        "n_total": 50,
        "tables": ["buyer_leads"],
        "n_export_ready": 10,
        "n_missing_data_source": 0,
        "n_natural_person": 0,
        "n_insolvenz_flag": 0,
        "supp_list_exists": True,
        "supp_list_size": 0,
    }
    g = hni_readonly_scout.run_hni_quality_gate(summary)
    assert g["passed"] is True
    # KEIN warning ueber fehlende suppression_list mehr
    assert not any("suppression_list.json FEHLT" in w for w in g["warnings"])
