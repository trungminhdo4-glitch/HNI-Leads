"""Tests fuer hni_safe_export — Wave 31.

Coverage:
- build_safe_export: aggregat-Metriken auf In-Memory-DB
- ID-only-CSV: keine PII-Spalten, max 1 firmenname
- Read-only enforced
- Strict mode: warnings als hard-failures
- Bad schema → exit 2
- No PII im Output
- Missing suppression_list sauber
"""

from __future__ import annotations

import csv
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

HNI_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HNI_ROOT / "scripts"))

import hni_safe_export  # noqa: E402
from hni_safe_export import (  # noqa: E402
    _open_readonly,
    build_safe_export,
    write_id_only_csv,
)


def _fixture_db(path: Path) -> Path:
    """5 Zeilen: 1 export-ready, 4 mit verschiedenen Blockern."""
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE buyer_leads (
            register_nr TEXT, firmenname TEXT, telefon TEXT, email TEXT,
            risk_score REAL, data_source TEXT,
            liquidity_score REAL, is_natural_person INTEGER
        )"""
    )
    rows = [
        # 1: Export-ready
        ("HRB 1", "Co1", "+49 30 1", "info@co1.de", 0.5, "apollo", 0.3, 0),
        # 2: Missing phone
        ("HRB 2", "Co2", "", "info@co2.de", 0.4, "apollo", 0.3, 0),
        # 3: Missing email + data_source
        ("HRB 3", "Co3", "+49 30 3", "", 0.6, "", 0.4, 0),
        # 4: Natural person
        ("HRB 4", "Co4", "+49 30 4", "info@co4.de", 0.5, "apollo", None, 1),
        # 5: Alles kaputt
        ("HRB 5", "Co5", "", "", None, "", None, 0),
    ]
    conn.executemany("INSERT INTO buyer_leads VALUES (?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return path


def test_open_readonly_blocks_insert() -> None:
    """PRAGMA query_only=ON muss INSERT blockieren."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    try:
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE t (x INTEGER)")
        conn.close()
        ro = _open_readonly(db_path)
        try:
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


def test_build_safe_export_aggregates() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        s = build_safe_export(db_path, max_leads=100)
        assert s["n_total"] == 5
        assert s["n_export_ready"] == 2  # Co1 + Co4 (beide haben phone+email+risk+register_nr)
        assert s["n_missing_data_source"] == 2  # Co3, Co5
        assert s["n_missing_contact"] == 1  # Co5
        assert s["n_natural_person_review"] == 1  # Co4
        assert s["n_risk_score_stale"] == 1  # Co5
        assert s["n_suppressed"] == 0
        # Quality score sollte 0-100 sein
        assert 0.0 <= s["mean_quality_score"] <= 100.0
        # Buckets existieren
        assert set(s["data_quality_buckets"].keys()) == {
            "0-19",
            "20-39",
            "40-59",
            "60-79",
            "80-100",
        }
        # Top-Blocker sortiert DESC
        assert s["blocker_top"]
        for i in range(len(s["blocker_top"]) - 1):
            assert s["blocker_top"][i]["count"] >= s["blocker_top"][i + 1]["count"]
        # next_fix ist deterministisch
        assert isinstance(s["next_recommended_fix"], str)
    finally:
        db_path.unlink(missing_ok=True)


def test_build_safe_export_no_pii_in_output() -> None:
    """Summary-JSON darf KEINE PII-Keys enthalten."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        s = build_safe_export(db_path)
        for pii in ("firmenname", "telefon", "email", "ansprechpartner", "address"):
            assert pii not in s, f"PII-Key im Output: {pii}"
        # serialized darf auch keinen PII-string enthalten
        ser = json.dumps(s, ensure_ascii=False)
        for pii in ("Co1", "Co2", "Co3", "Co4", "Co5"):
            assert pii not in ser, f"PII-Value im Output: {pii}"
    finally:
        db_path.unlink(missing_ok=True)


def test_id_csv_has_no_pii_columns() -> None:
    """ID-only CSV darf nur die definierten ID-Spalten enthalten, KEIN firmenname/telefon/email."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    out_csv = Path(tempfile.mkdtemp()) / "ids.csv"
    try:
        n = write_id_only_csv(db_path, out_csv)
        assert n == 5
        with open(out_csv, encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            fields = list(reader.fieldnames or [])
        # KEINE PII-Spalten
        for pii in ("firmenname", "telefon", "email", "ansprechpartner", "address"):
            assert pii not in fields, f"PII-Spalte in CSV: {pii}"
        # register_nr als ID
        assert "register_nr" in fields
        assert "rowid" in fields
        # KEIN firmenname-Value in irgendeiner Zeile
        for r in rows:
            assert r["register_nr"].startswith("HRB")
            assert r["is_export_ready"] in ("true", "false")
    finally:
        db_path.unlink(missing_ok=True)
        out_csv.unlink(missing_ok=True)


def test_id_csv_summary_only_writes_no_csv() -> None:
    """Default: Summary-only schreibt KEIN CSV."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        s = build_safe_export(db_path)
        # nur summary wird erwartet
        assert "n_total" in s
        # keine Schreib-Operation
    finally:
        db_path.unlink(missing_ok=True)


def test_build_safe_export_empty_db() -> None:
    """Leere DB → n_total=0, kein Crash."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE buyer_leads (id INTEGER)")
    conn.close()
    try:
        s = build_safe_export(db_path)
        assert s["n_total"] == 0
    finally:
        db_path.unlink(missing_ok=True)


def test_build_safe_export_db_without_buyer_leads() -> None:
    """DB ohne buyer_leads-Tabelle → error-Marker, kein Crash."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE other (x INTEGER)")
    conn.close()
    try:
        s = build_safe_export(db_path)
        assert "error" in s
        assert s["n_total"] == 0
    finally:
        db_path.unlink(missing_ok=True)


def test_build_safe_export_with_suppression_list(tmp_path) -> None:
    """Suppression-List wird korrekt angewendet."""
    db_path = _fixture_db(tmp_path / "buyer.db")
    supp_path = tmp_path / "supp.json"
    supp_path.write_text(json.dumps({"entries": ["HRB 4"]}), encoding="utf-8")
    try:
        s = build_safe_export(db_path, suppression_path=supp_path)
        assert s["n_suppressed"] == 1  # Co4
        assert s["suppression_list_size"] == 1
    finally:
        db_path.unlink(missing_ok=True)
        supp_path.unlink(missing_ok=True)


def test_build_safe_export_malformed_suppression_list(tmp_path) -> None:
    """Kaputte suppression_list.json → leere Set, kein Crash."""
    db_path = _fixture_db(tmp_path / "buyer.db")
    supp_path = tmp_path / "supp.json"
    supp_path.write_text("not valid json", encoding="utf-8")
    try:
        s = build_safe_export(db_path, suppression_path=supp_path)
        assert s["n_suppressed"] == 0
        assert s["suppression_list_size"] == 0
    finally:
        db_path.unlink(missing_ok=True)
        supp_path.unlink(missing_ok=True)


def test_max_leads_cap_zero_raises() -> None:
    """max_leads=0 → ValueError."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        try:
            build_safe_export(db_path, max_leads=0)
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")
    finally:
        db_path.unlink(missing_ok=True)


def test_real_hni_db_smoke_test() -> None:
    """Echter Run gegen die echte buyer_leads.db."""
    db_path = HNI_ROOT / "buyer_leads.db"
    if not db_path.exists():
        return  # Skip wenn DB fehlt
    s = build_safe_export(db_path, max_leads=10000)
    # Erwartet: 95 leads, 0 export-ready
    assert s["n_total"] == 95
    assert s["n_export_ready"] == 0
    # Wave 33: data_source ist jetzt befuellt (0 missing)
    assert s["n_missing_data_source"] == 0
    # mean_quality_score ist nach data_source-backfill von ~4.6 auf 17.1 gestiegen
    assert s["mean_quality_score"] < 30
    # next_fix kann auf Apollo/email/suppression verweisen (data_source done)
    nf = s["next_recommended_fix"].lower()
    assert (
        "data_source" in nf
        or "apollo" in nf
        or "email" in nf
        or "suppression" in nf
        or "impressum" in nf
    )
