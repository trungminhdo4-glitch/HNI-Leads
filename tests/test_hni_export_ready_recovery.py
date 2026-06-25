"""Tests fuer hni_export_ready_recovery (Wave 33)."""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

HNI_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HNI_ROOT / "scripts"))

import hni_export_ready_recovery  # noqa: E402
from hni_export_ready_recovery import (  # noqa: E402
    _file_sha256,
    build_email_candidates,
    extract_domain,
    infer_risk_score,
    run_dry_run,
    run_execute_copy,
)


def _fixture_db_with_recovery(path: Path) -> Path:
    """5 Zeilen mit verschiedenen Heuristik-Profilen."""
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE buyer_leads (
            register_nr TEXT, firmenname TEXT, website TEXT, email TEXT,
            telefon TEXT, risk_score REAL, liquidity_score REAL,
            insolvenz_flag INTEGER, last_news_check TEXT
        )"""
    )
    rows = [
        # 1: website vorhanden, kein email -> email_inferred info@co.de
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
        ),
        # 2: website mit subdomain -> co2.de
        ("HRB 2", "Co2", "https://shop.co2.de", "", "+49 30 124", 0.0, 0.5, 0, "2026-04-10"),
        # 3: bereits email -> KEIN inferred (kein Overwrite)
        ("HRB 3", "Co3", "https://co3.de", "real@co3.de", "+49 30 125", 0.0, 0.0, 0, "2026-01-01"),
        # 4: H5 (NULL risk_score + kein news)
        ("HRB 4", "Co4", "", "", "", None, 0.0, 0, ""),
        # 5: H4 sollte greifen (liquidity>0, kein insolvenz, news)
        # ABER risk_score=0.0 hier bereits gesetzt → H4 greift
        ("HRB 5", "Co5", "", "", "", 0.0, 0.5, 0, "2026-05-01"),
        # 6: insolvent → blockiert
        ("HRB 6", "Co6", "", "", "", 0.0, 0.5, 1, "2026-05-01"),
    ]
    conn.executemany("INSERT INTO buyer_leads VALUES (?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return path


# ---------------------------------------------------------------------------
# extract_domain
# ---------------------------------------------------------------------------
def test_extract_domain_basic() -> None:
    assert extract_domain("https://co.de/impressum") == "co.de"
    assert extract_domain("http://co.de") == "co.de"
    assert extract_domain("https://www.co.de/path") == "co.de"
    assert extract_domain("co.de") == "co.de"


def test_extract_domain_subdomain() -> None:
    assert extract_domain("https://shop.co2.de") == "co2.de"
    assert extract_domain("https://www.shop.co3.de/path") == "co3.de"


def test_extract_domain_with_port() -> None:
    assert extract_domain("http://co.de:8080") == "co.de"


def test_extract_domain_invalid() -> None:
    assert extract_domain(None) is None
    assert extract_domain("") is None
    assert extract_domain("not a url") is None
    assert extract_domain("just-text") is None


def test_extract_domain_uppercase() -> None:
    assert extract_domain("HTTPS://WWW.CO.DE") == "co.de"


def test_extract_domain_too_long() -> None:
    assert extract_domain("a" * 600) is None


def test_extract_domain_blocklist() -> None:
    """Blocklist nur fuer build_email_candidates, extract_domain returnt normal."""
    # extract_domain returnt auch gstatic.com
    assert extract_domain("https://gstatic.com/x") == "gstatic.com"


# ---------------------------------------------------------------------------
# build_email_candidates
# ---------------------------------------------------------------------------
def test_build_email_candidates_valid() -> None:
    assert build_email_candidates("co.de") == ["info@co.de", "kontakt@co.de"]


def test_build_email_candidates_blocklist() -> None:
    assert build_email_candidates("gstatic.com") == []
    assert build_email_candidates("google.com") == []
    assert build_email_candidates("wixpress.com") == []


def test_build_email_candidates_none() -> None:
    assert build_email_candidates(None) == []
    assert build_email_candidates("") == []


# ---------------------------------------------------------------------------
# infer_risk_score
# ---------------------------------------------------------------------------
def test_infer_risk_score_h4_liquidity() -> None:
    """H4: risk=0, liquidity>0, kein insolvenz, news -> 0.05-0.30 derived."""
    derived, marker = infer_risk_score(
        liquidity_score=0.5,
        insolvenz_flag=0,
        last_news_check="2026-05-19",
        risk_score_raw=0.0,
    )
    assert derived is not None
    assert 0.05 <= derived <= 0.30
    assert marker == "#derived_from_liquidity_2026"


def test_infer_risk_score_h5_no_news() -> None:
    """H5: risk=NULL, kein news -> 0.05 default."""
    derived, marker = infer_risk_score(
        liquidity_score=0.0,
        insolvenz_flag=0,
        last_news_check=None,
        risk_score_raw=None,
    )
    assert derived == 0.05
    assert marker == "#no_news_check"


def test_infer_risk_score_blocked_insolvenz() -> None:
    """H4 nicht wenn insolvenz_flag."""
    derived, marker = infer_risk_score(
        liquidity_score=0.5,
        insolvenz_flag=1,
        last_news_check="2026-05-19",
        risk_score_raw=0.0,
    )
    assert derived is None


def test_infer_risk_score_skips_positive() -> None:
    """Wenn risk_score bereits > 0: keine Inferenz noetig."""
    derived, marker = infer_risk_score(
        liquidity_score=0.5,
        insolvenz_flag=0,
        last_news_check="2026-05-19",
        risk_score_raw=0.5,
    )
    assert derived is None
    assert marker is None


# ---------------------------------------------------------------------------
# run_dry_run / run_execute_copy
# ---------------------------------------------------------------------------
def test_run_dry_run_does_not_mutate(tmp_path: Path) -> None:
    db_path = _fixture_db_with_recovery(tmp_path / "test.db")
    pre_hash = _file_sha256(db_path)
    result = run_dry_run(db_path)
    post_hash = _file_sha256(db_path)
    assert pre_hash == post_hash
    # Erwartungen:
    # 1: email inferred (has website, no email)
    # 2: email inferred (has website)
    # 3: KEIN email inferred (already has email)
    # 4: KEIN email (no website) + H5 risk
    # 5: H4 risk (liquidity>0, news, no insolvenz)
    # 6: blocked (insolvenz)
    assert result["n_email_inferred"] == 2
    # Wave 34: H4 (3) + H5 (1) + R2 (1, row 3 hat telefon) = 5
    assert result["n_risk_score_inferred"] == 5
    assert result["n_risk_score_inferred_h4_liquidity"] == 3
    assert result["n_risk_score_inferred_h5_no_news"] == 1
    assert result["n_risk_score_inferred_r2_phone_signal"] == 1
    assert result["n_risk_score_inferred_blocked_insolvenz"] == 1


def test_run_execute_copy_creates_columns_and_writes(tmp_path: Path) -> None:
    src = _fixture_db_with_recovery(tmp_path / "src.db")
    target = tmp_path / "target.db"
    pre_src_hash = _file_sha256(src)
    result = run_execute_copy(src, target)
    # target muss existieren
    assert target.exists()
    # Spalten müssen vorhanden sein
    conn = sqlite3.connect(str(target))
    cur = conn.execute("PRAGMA table_info(buyer_leads)")
    cols = {r[1] for r in cur.fetchall()}
    conn.close()
    assert "email_inferred" in cols
    assert "email_inferred_marker" in cols
    assert "risk_score_inferred" in cols
    assert "risk_score_inferred_marker" in cols
    # 2 email + 5 risk (Wave 34: 3 H4 + 1 H5 + 1 R2) = 7 writes
    assert result["n_written"] == 7
    # src darf nicht mutiert sein
    post_src_hash = _file_sha256(src)
    assert pre_src_hash == post_src_hash


def test_run_execute_copy_safety_guard_prod_db(tmp_path: Path) -> None:
    """target_db == prod-DB → ValueError."""
    src = _fixture_db_with_recovery(tmp_path / "src.db")
    try:
        run_execute_copy(src, hni_export_ready_recovery.DEFAULT_DB)
    except ValueError as e:
        assert "darf NICHT die echte buyer_leads.db" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_run_execute_copy_safety_guard_same_path(tmp_path: Path) -> None:
    """src == target → ValueError."""
    src = _fixture_db_with_recovery(tmp_path / "src.db")
    try:
        run_execute_copy(src, src)
    except ValueError as e:
        assert "src_db == target_db" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_max_leads_zero_raises(tmp_path: Path) -> None:
    db = _fixture_db_with_recovery(tmp_path / "test.db")
    try:
        run_dry_run(db, max_leads=0)
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")
