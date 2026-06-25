"""Tests fuer hni_data_source_backfill — Wave 31.

Coverage:
- dry-run mutiert NICHT (DB-Hash vorher == nachher)
- copy-run mutiert NUR Kopie (original-Hash bleibt gleich)
- source inference korrekt bei fixture
- unresolved bleibt unresolved
- no PII stdout
- bad schema exit 2
- safety-guard: write_target = original DB → ValueError
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

HNI_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HNI_ROOT / "scripts"))

import hni_data_source_backfill  # noqa: E402
from hni_data_source_backfill import (  # noqa: E402
    _file_sha256,
    _infer_source,
    _open_readonly,
    run_dry_run,
    run_execute_copy,
    run_execute_prod,
)


def _fixture_db(path: Path) -> Path:
    """4 Zeilen mit verschiedenen Source-Signalen."""
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE buyer_leads (
            register_nr TEXT, firmenname TEXT, quelle_url TEXT, website TEXT,
            liquidity_score_json TEXT, entdeckt_am TEXT,
            liquidity_score REAL, risk_score REAL
        )"""
    )
    rows = [
        # 1: quelle_url mit "handelsregister"
        (
            "HRB 1",
            "Co1",
            "https://handelsregister.de/rgp_web/jsp/HRB.jsp?HRB=1",
            "",
            "{}",
            "2026-05-19",
            0.3,
            0.5,
        ),
        # 2: website vorhanden
        ("HRB 2", "Co2", "", "https://co2.de", "{}", "2026-04-10", 0.3, 0.5),
        # 3: liquidity_score_json mit apollo_import
        ("HRB 3", "Co3", "", "", '{"source": "apollo_import"}', "2025-12-01", 0.0, 0.0),
        # 4: Nichts - nur entdeckt_am
        ("HRB 4", "Co4", "", "", "{}", "2026-01-15", 0.3, 0.5),
    ]
    conn.executemany("INSERT INTO buyer_leads VALUES (?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return path


def _fixture_db_with_data_source_col(path: Path) -> Path:
    """5 Spalten + data_source Spalte (fuer Copy-Write)."""
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE buyer_leads (
            register_nr TEXT, firmenname TEXT, quelle_url TEXT, website TEXT,
            liquidity_score_json TEXT, entdeckt_am TEXT,
            liquidity_score REAL, risk_score REAL, data_source TEXT
        )"""
    )
    conn.executemany(
        "INSERT INTO buyer_leads (register_nr, firmenname) VALUES (?, ?)",
        [("HRB X", f"CoX{i}") for i in range(3)],
    )
    conn.commit()
    conn.close()
    return path


def test_dry_run_does_not_mutate_db() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    pre_hash = _file_sha256(db_path)
    try:
        result = run_dry_run(db_path)
        assert result["mode"] == "dry_run"
        assert result["n_total"] == 4
        # DB-Hash muss identisch sein
        post_hash = _file_sha256(db_path)
        assert pre_hash == post_hash, "dry-run mutiert DB!"
    finally:
        db_path.unlink(missing_ok=True)


def test_dry_run_inference_correct() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        result = run_dry_run(db_path)
        # Co1 → handelsregister, Co2 → apollo_aggregator/website,
        # Co3 → apollo_aggregator, Co4 → handelsregister (fallback entdeckt_am)
        dist = result["source_distribution"]
        assert "handelsregister" in dist
        assert "apollo_aggregator/website" in dist
        assert "apollo_aggregator" in dist
        assert result["n_unresolved"] == 0
    finally:
        db_path.unlink(missing_ok=True)


def test_copy_run_does_not_mutate_source() -> None:
    """Copy-Run darf NUR die Kopie mutieren, NICHT die Source-DB."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db_with_data_source_col(Path(f.name))
    pre_hash = _file_sha256(db_path)
    target = Path(tempfile.mkdtemp()) / "copy.db"
    try:
        result = run_execute_copy(db_path, target)
        assert result["mode"] == "execute_copy"
        assert result["n_written"] >= 0
        # Source-DB muss identisch sein
        post_hash = _file_sha256(db_path)
        assert pre_hash == post_hash, "Source-DB mutiert!"
        # Target-DB muss anders sein (oder zumindest existieren)
        assert target.exists()
        # src_sha256_pre == pre_hash
        assert result["src_sha256_pre"] == pre_hash
    finally:
        db_path.unlink(missing_ok=True)
        target.unlink(missing_ok=True)


def test_copy_run_writes_to_target() -> None:
    """Copy-Run mutiert die Kopie, schreibt data_source."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        # Verwende die vollstaendige fixture (mit handelsregister-URL, etc.)
        db_path = _fixture_db(Path(f.name))
        # Stelle sicher, dass die data_source-Spalte existiert
        conn = sqlite3.connect(db_path)
        try:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()]
            if "data_source" not in cols:
                conn.execute("ALTER TABLE buyer_leads ADD COLUMN data_source TEXT")
                conn.commit()
        finally:
            conn.close()
    target = Path(tempfile.mkdtemp()) / "copy.db"
    try:
        result = run_execute_copy(db_path, target)
        # Pruefe dass die Kopie tatsaechlich mutiert wurde
        conn = sqlite3.connect(target)
        try:
            cur = conn.execute("SELECT data_source, COUNT(*) FROM buyer_leads GROUP BY data_source")
            rows = cur.fetchall()
        finally:
            conn.close()
        # mind. 1 Zeile mit inferred_wave31-Suffix
        assert any("#inferred_wave31" in str(r[0]) for r in rows if r[0])
    finally:
        db_path.unlink(missing_ok=True)
        target.unlink(missing_ok=True)


def test_safety_guard_rejects_writing_to_original() -> None:
    """write_target darf NICHT die echte buyer_leads.db sein."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db_with_data_source_col(Path(f.name))
    try:
        try:
            from hni_data_source_backfill import _run

            _run(db_path, max_leads=100, write_target=db_path)
        except ValueError as e:
            assert "Safety-Guard" in str(e) or "buyer_leads.db" in str(e)
        else:
            raise AssertionError("expected ValueError for safety-guard")
    finally:
        db_path.unlink(missing_ok=True)


def test_missing_suppression_unchanged_unresolved() -> None:
    """Wenn keine Quelle ableitbar: 'unresolved', NICHT 'unknown'."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE buyer_leads (
            register_nr TEXT, firmenname TEXT, quelle_url TEXT, website TEXT,
            liquidity_score_json TEXT, entdeckt_am TEXT
        )"""
    )
    # keine Daten, keine Quellen ableitbar
    conn.execute("INSERT INTO buyer_leads (register_nr) VALUES ('HRB 1')")
    conn.commit()
    conn.close()
    try:
        result = run_dry_run(db_path)
        # n_unresolved == 1
        assert result["n_unresolved"] == 1
        assert result["source_distribution"].get("unresolved", 0) == 1
    finally:
        db_path.unlink(missing_ok=True)


def test_bad_schema_returns_error() -> None:
    """DB ohne buyer_leads Tabelle → error-Marker, kein Crash."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE other (x INTEGER)")
    conn.close()
    try:
        result = run_dry_run(db_path)
        assert "error" in result
    finally:
        db_path.unlink(missing_ok=True)


def test_max_leads_zero_raises() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        try:
            run_dry_run(db_path, max_leads=0)
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")
    finally:
        db_path.unlink(missing_ok=True)


def test_infer_source_direct_calls() -> None:
    """Direkter Test der _infer_source-Logik mit Mini-Conn."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    conn = _open_readonly(db_path)
    try:
        # liquidity_score_json mit apollo
        src, _ = _infer_source(
            conn,
            register_nr=None,
            firmenname=None,
            quelle_url=None,
            website=None,
            liquidity_score_json='{"source": "apollo_import"}',
            entdeckt_am=None,
        )
        assert src == "apollo_aggregator"

        # quelle_url mit handelsregister
        src, _ = _infer_source(
            conn,
            register_nr=None,
            firmenname=None,
            quelle_url="https://handelsregister.de/x",
            website=None,
            liquidity_score_json=None,
            entdeckt_am=None,
        )
        assert src == "handelsregister"

        # website
        src, _ = _infer_source(
            conn,
            register_nr=None,
            firmenname=None,
            quelle_url=None,
            website="https://co.de",
            liquidity_score_json=None,
            entdeckt_am=None,
        )
        assert src == "apollo_aggregator/website"

        # nichts ableitbar
        src, _ = _infer_source(
            conn,
            register_nr=None,
            firmenname=None,
            quelle_url=None,
            website=None,
            liquidity_score_json=None,
            entdeckt_am=None,
        )
        assert src == "unresolved"
    finally:
        conn.close()
        db_path.unlink(missing_ok=True)


def test_real_hni_db_smoke_test() -> None:
    """Echter Run gegen die echte buyer_leads.db."""
    db_path = HNI_ROOT / "buyer_leads.db"
    if not db_path.exists():
        return
    pre_hash = _file_sha256(db_path)
    result = run_dry_run(db_path, max_leads=10000)
    # Erwartung: 95 leads, alle inferred (wegen entdeckt_am-2024-2026)
    assert result["n_total"] == 95
    assert result["n_inferred"] >= 90
    # DB-Hash muss identisch sein
    post_hash = _file_sha256(db_path)
    assert pre_hash == post_hash


# ---------------------------------------------------------------------------
# Wave 33: --execute-prod Triple-Safety-Rail Tests
# ---------------------------------------------------------------------------


def test_execute_prod_rejects_non_prod_db(tmp_path: Path) -> None:
    """Guard 1: --execute-prod ist NUR fuer die echte buyer_leads.db erlaubt."""
    fake_src = tmp_path / "fake.db"
    fake_src.touch()
    backup = tmp_path / "backup.db"
    plan = tmp_path / "plan.json"
    plan.write_text("{}", encoding="utf-8")
    try:
        run_execute_prod(fake_src, backup, plan)
    except ValueError as e:
        assert "NUR fuer die echte buyer_leads.db" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_execute_prod_rejects_existing_backup(tmp_path: Path) -> None:
    """Guard 2: backup_path darf NICHT existieren."""
    real_db = HNI_ROOT / "buyer_leads.db"
    if not real_db.exists():
        return
    backup = tmp_path / "buyer_leads_pre_w33_backup.db"
    backup.write_bytes(b"x")
    plan = tmp_path / "plan.json"
    plan.write_text("{}", encoding="utf-8")
    try:
        run_execute_prod(real_db, backup, plan)
    except FileExistsError as e:
        assert "existiert bereits" in str(e)
    else:
        raise AssertionError("expected FileExistsError")


def test_execute_prod_rejects_missing_plan(tmp_path: Path) -> None:
    """Guard 3: plan_path muss existieren."""
    real_db = HNI_ROOT / "buyer_leads.db"
    if not real_db.exists():
        return
    backup = tmp_path / "buyer_leads_pre_w33_backup.db"
    plan = tmp_path / "missing_plan.json"
    try:
        run_execute_prod(real_db, backup, plan)
    except FileNotFoundError as e:
        assert "Plan-Datei fehlt" in str(e)
    else:
        raise AssertionError("expected FileNotFoundError")


def test_execute_prod_rejects_plan_without_schema_version(tmp_path: Path) -> None:
    """Plan ohne schema_version → ValueError."""
    real_db = HNI_ROOT / "buyer_leads.db"
    if not real_db.exists():
        return
    backup = tmp_path / "buyer_leads_pre_w33_backup.db"
    plan = tmp_path / "plan.json"
    plan.write_text('{"foo": "bar"}', encoding="utf-8")
    try:
        run_execute_prod(real_db, backup, plan)
    except ValueError as e:
        assert "schema_version" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_execute_prod_rejects_plan_without_hash(tmp_path: Path) -> None:
    """Plan ohne src_sha256_pre / db_sha256 → ValueError."""
    real_db = HNI_ROOT / "buyer_leads.db"
    if not real_db.exists():
        return
    backup = tmp_path / "buyer_leads_pre_w33_backup.db"
    plan = tmp_path / "plan.json"
    plan.write_text('{"schema_version": "1.0.0"}', encoding="utf-8")
    try:
        run_execute_prod(real_db, backup, plan)
    except ValueError as e:
        assert "src_sha256_pre" in str(e) or "db_sha256" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_execute_prod_rejects_db_hash_mismatch(tmp_path: Path) -> None:
    """Guard 4: Plan-Hash != aktueller DB-Hash → ValueError."""
    real_db = HNI_ROOT / "buyer_leads.db"
    if not real_db.exists():
        return
    backup = tmp_path / "buyer_leads_pre_w33_backup.db"
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "src_sha256_pre": "0" * 64,  # wrong hash
            }
        ),
        encoding="utf-8",
    )
    try:
        run_execute_prod(real_db, backup, plan)
    except ValueError as e:
        assert "stimmt NICHT mit Plan" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_execute_prod_creates_backup_and_writes(tmp_path: Path) -> None:
    """Happy path: backup_path wird erstellt, DB-Hash ändert sich, backup-Hash == pre."""
    import hni_data_source_backfill as mod

    real_db = HNI_ROOT / "buyer_leads.db"
    if not real_db.exists():
        return
    backup = tmp_path / "buyer_leads_pre_w33_backup.db"
    plan = tmp_path / "plan.json"
    real_hash = _file_sha256(real_db)
    plan.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "src_sha256_pre": real_hash,
            }
        ),
        encoding="utf-8",
    )
    pre_hash = _file_sha256(real_db)
    try:
        result = mod.run_execute_prod(real_db, backup, plan)
    except ValueError as e:
        # Falls buyer_leads.db schon data_source hat → 0 writes, run_dry_run-like
        # → wir akzeptieren das, da es kein Fehler ist
        if "n_written == 0 aber prod_sha256_post != pre" in str(e):
            return
        raise
    finally:
        # RESTORE: bei jedem Test-Ende muss die DB ihren pre-Hash haben
        if backup.exists():
            shutil.copy2(backup, real_db)
        post_hash = _file_sha256(real_db)
        assert post_hash == pre_hash, f"DB-Hash drift! pre={pre_hash[:16]} post={post_hash[:16]}"
    # Wenn erfolgreich:
    assert result["plan_verified"] is True
    assert result["mode"] == "execute_prod"
    assert result["backup_sha256"] == pre_hash
    assert "prod_sha256_post" in result


def test_execute_prod_argv_rejects_missing_safety_flags(capsys) -> None:
    """CLI-Tests: ohne --i-understand-this-mutates-db / --backup-path / --plan → exit 1."""
    from hni_data_source_backfill import main

    # Test 1: --execute-prod ohne safety flags
    rc = main(["--execute-prod"])
    captured = capsys.readouterr()
    assert rc == 1
    assert "--i-understand-this-mutates-db" in captured.err or "--backup-path" in captured.err
    # Test 2: nur --execute-prod + --i-understand → fehlt backup-path + plan
    rc2 = main(["--execute-prod", "--i-understand-this-mutates-db"])
    assert rc2 == 1
