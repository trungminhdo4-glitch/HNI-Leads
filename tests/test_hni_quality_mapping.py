"""Tests fuer hni_quality_mapping (Wave 30, read-only).

Coverage:
- map_lead_quality: per-Lead-Kategorisierung
- Suppression-Lookup: leer, list[str], dict-format
- Kein PII im Output
- Defensive: missing Spalten, kaputte DB
- DoS-Hardening: max_leads cap enforced
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
from pathlib import Path

HNI_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HNI_ROOT / "scripts"))

from hni_quality_mapping import (  # noqa: E402
    _compute_quality_score,
    _load_suppression_set,
    map_lead_quality,
)


def _fixture_db(path: Path) -> Path:
    """5-Zeilen-Fixture: 1 export-ready, 1 natural, 1 missing, 1 stale, 1 suppressed."""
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
        # 1: export-ready (phone+email+risk>0+register)
        ("HRB 1", "Co1", "+49 30 1", "info@co1.de", 0.5, "2026-01-01", "apollo", 0.3, 0.8, 0, 0),
        # 2: Natural person + missing liquidity
        ("HRB 2", "Co2", "+49 30 2", "info@co2.de", 0.4, "", "apollo", None, 0.8, 0, 1),
        # 3: Missing contact
        ("HRB 3", "Co3", "", "", 0.6, "2026-01-01", "apollo", 0.4, 0.7, 0, 0),
        # 4: Stale risk_score
        ("HRB 4", "Co4", "+49 30 4", "info@co4.de", 0.0, "2026-01-01", "apollo", 0.3, 0.8, 0, 0),
        # 5: Missing data_source + missing contact
        ("HRB 5", "Co5", "", "", 0.5, "2026-01-01", "", 0.3, 0.8, 0, 0),
    ]
    conn.executemany("INSERT INTO buyer_leads VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return path


def _supp_json(path: Path, content) -> Path:
    path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return path


# ------------------------------------------------------------------
# map_lead_quality: aggregierte Counts
# ------------------------------------------------------------------
def test_map_complete_lead_export_ready() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        result = map_lead_quality(db_path, suppression_list_path=Path("/nonexistent.json"))
        assert result["n_total"] == 5
        # export_ready: phone+email+risk>0+register_nr
        # → Co1 (alles voll), Co2 (alles voll, aber natural+kein liq)
        # Co3 (kein telefon/email), Co4 (risk=0.0), Co5 (kein telefon/email) → NICHT
        assert result["n_per_category"]["export_ready"] == 2  # Co1 + Co2
        assert result["n_per_category"]["manual_review"] == 1  # Co2 (natural + missing liq)
        assert result["n_per_category"]["missing_data_source"] == 1  # Co5
        assert result["n_per_category"]["missing_contact"] == 2  # Co3 + Co5
        assert result["n_per_category"]["natural_person_review"] == 1  # Co2
        assert result["n_per_category"]["risk_score_stale"] == 1  # Co4
        assert result["n_per_category"]["suppressed"] == 0
        assert 0 <= result["mean_quality_score"] <= 100
    finally:
        db_path.unlink(missing_ok=True)


def test_map_no_data_source() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        result = map_lead_quality(db_path, suppression_list_path=Path("/nonexistent.json"))
        # Co5 hat data_source="" → missing_data_source
        assert result["n_per_category"]["missing_data_source"] == 1
    finally:
        db_path.unlink(missing_ok=True)


def test_map_natural_person() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        result = map_lead_quality(db_path, suppression_list_path=Path("/nonexistent.json"))
        # Co2 hat is_natural_person=1
        assert result["n_per_category"]["natural_person_review"] == 1
        assert result["n_per_category"]["manual_review"] == 1
    finally:
        db_path.unlink(missing_ok=True)


def test_map_no_contact() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        result = map_lead_quality(db_path, suppression_list_path=Path("/nonexistent.json"))
        # Co3 + Co5: kein telefon UND kein email
        assert result["n_per_category"]["missing_contact"] == 2
    finally:
        db_path.unlink(missing_ok=True)


def test_map_stale_risk_score() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        result = map_lead_quality(db_path, suppression_list_path=Path("/nonexistent.json"))
        # Co4 hat risk_score=0.0
        assert result["n_per_category"]["risk_score_stale"] == 1
    finally:
        db_path.unlink(missing_ok=True)


# ------------------------------------------------------------------
# Suppression-List
# ------------------------------------------------------------------
def test_map_suppression_hit_list() -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w", encoding="utf-8") as f:
        supp = _supp_json(Path(f.name), ["co1"])
    try:
        result = map_lead_quality(db_path, suppression_list_path=supp)
        # Co1 hat firmenname="Co1" (NICHT in supp) aber register_nr="HRB 1" (auch nicht)
        # "co1" matcht firmenname.lower()="co1" → suppressed
        assert result["n_per_category"]["suppressed"] == 1
        assert result["supp_list_size"] == 1
    finally:
        db_path.unlink(missing_ok=True)
        supp.unlink(missing_ok=True)


def test_map_suppression_dict_format() -> None:
    """suppression_list.json kann auch dict mit 'entries' key sein."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w", encoding="utf-8") as f:
        supp = _supp_json(
            Path(f.name),
            {
                "version": 1,
                "entries": ["co3"],
            },
        )
    try:
        result = map_lead_quality(db_path, suppression_list_path=supp)
        # Co3 firmenname="Co3" lower="co3" → match
        assert result["n_per_category"]["suppressed"] == 1
    finally:
        db_path.unlink(missing_ok=True)
        supp.unlink(missing_ok=True)


def test_map_suppression_missing_file() -> None:
    """Fehlende suppression_list.json → supp_list_size=0, suppressed=0, kein Crash."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        result = map_lead_quality(db_path, suppression_list_path=Path("/nonexistent/x.json"))
        assert result["n_per_category"]["suppressed"] == 0
        assert result["supp_list_size"] == 0
    finally:
        db_path.unlink(missing_ok=True)


def test_map_suppression_malformed() -> None:
    """Kaputte JSON → leere Set, kein Crash."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w", encoding="utf-8") as f:
        supp = Path(f.name)
        supp.write_text("NOT JSON {{{", encoding="utf-8")
    try:
        result = map_lead_quality(db_path, suppression_list_path=supp)
        assert result["supp_list_size"] == 0
        assert result["n_per_category"]["suppressed"] == 0
    finally:
        db_path.unlink(missing_ok=True)
        supp.unlink(missing_ok=True)


# ------------------------------------------------------------------
# PII-Protection
# ------------------------------------------------------------------
def test_map_no_pii_in_output() -> None:
    """Output-Keys duerfen KEINE PII-Spalten enthalten."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        result = map_lead_quality(db_path, suppression_list_path=Path("/nonexistent.json"))
        for pii in ("firmenname", "telefon", "email", "ansprechpartner", "name"):
            assert pii not in result, f"PII key in output: {pii}"
    finally:
        db_path.unlink(missing_ok=True)


# ------------------------------------------------------------------
# Defensive
# ------------------------------------------------------------------
def test_map_missing_buyer_leads_table() -> None:
    """DB ohne buyer_leads → error, n_total=0."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE other (x INTEGER)")
    conn.close()
    try:
        result = map_lead_quality(db_path, suppression_list_path=Path("/nonexistent.json"))
        assert "error" in result
        assert result["n_total"] == 0
    finally:
        db_path.unlink(missing_ok=True)


def test_map_max_leads_enforced() -> None:
    """max_leads cap wirkt (DoS-Hardening)."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        result = map_lead_quality(
            db_path,
            suppression_list_path=Path("/nonexistent.json"),
            max_leads=2,
        )
        assert result["n_total"] == 2  # nur 2 statt 5
        assert result["max_leads_used"] == 2
    finally:
        db_path.unlink(missing_ok=True)


def test_map_max_leads_zero_raises() -> None:
    """max_leads=0 → ValueError."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = _fixture_db(Path(f.name))
    try:
        try:
            map_lead_quality(db_path, max_leads=0)
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")
    finally:
        db_path.unlink(missing_ok=True)


# ------------------------------------------------------------------
# Score-Bucket
# ------------------------------------------------------------------
def test_compute_quality_score_pure() -> None:
    """Pure-Function-Test des Score-Algorithmus."""
    # Co1: nur export_ready → 50+20=70
    assert _compute_quality_score({"export_ready"}) == 70
    # Co2: manual+nat → 50-10-5=35
    assert _compute_quality_score({"manual_review", "natural_person_review"}) == 35
    # Suppressed → 50-100 = -50 → floor 0
    assert _compute_quality_score({"suppressed"}) == 0
    # Everything missing → floor 0
    s = _compute_quality_score(
        {
            "missing_contact",
            "missing_data_source",
            "risk_score_stale",
            "manual_review",
            "natural_person_review",
            "suppressed",
        }
    )
    assert s == 0


# ------------------------------------------------------------------
# _load_suppression_set edge cases
# ------------------------------------------------------------------
def test_load_suppression_list_of_strings() -> None:
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w", encoding="utf-8") as f:
        path = _supp_json(Path(f.name), ["foo", "BAR", ""])
    try:
        s = _load_suppression_set(path)
        assert "foo" in s
        assert "bar" in s  # lowercased
        assert "" not in s  # empty skipped
    finally:
        path.unlink(missing_ok=True)


def test_load_suppression_list_of_dicts() -> None:
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w", encoding="utf-8") as f:
        path = _supp_json(
            Path(f.name),
            [
                {"company": "GmbH X", "name": "Max"},
                {"email": "test@example.com"},
            ],
        )
    try:
        s = _load_suppression_set(path)
        assert "gmbh x" in s
        assert "max" in s
        assert "test@example.com" in s
    finally:
        path.unlink(missing_ok=True)
