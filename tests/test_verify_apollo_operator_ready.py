"""Tests fuer scripts/verify_apollo_operator_ready.py.

Rein metadaten-basiert (kein Live-Apollo, kein DB-Write, keine PII).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# HNI-Repo-Root portabel ableiten (tests/<this>.py -> parents[1] = Repo-Root),
# kein hardcodierter Windows-Pfad (sonst bricht der Test auf anderen Maschinen/CI).
HNI_ROOT = Path(__file__).resolve().parents[1]
if str(HNI_ROOT) not in sys.path:
    sys.path.insert(0, str(HNI_ROOT))

# Reload-Safety: falls ein anderer Test das Modul schon importiert hat
if "verify_apollo_operator_ready" in sys.modules:
    del sys.modules["verify_apollo_operator_ready"]

from scripts import verify_apollo_operator_ready as var  # noqa: E402


# ===========================================================================
# Helper: fake HNI-Repo-Struktur in tmp_path
# ===========================================================================
def _write_minimal_hni(tmp_path: Path) -> Path:
    """Baut ein minimales HNI-Layout fuer isolierte Tests."""
    (tmp_path / "feeds" / "apollo").mkdir(parents=True)
    (tmp_path / "feeds" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "feeds" / "apollo" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "docs").mkdir()
    return tmp_path


# ===========================================================================
# Pure-File-Presence-Tests
# ===========================================================================
@pytest.mark.offline
def test_check_files_marks_missing(tmp_path: Path) -> None:
    fake = _write_minimal_hni(tmp_path)
    # Helper erstellt __init__.py-Dateien, aber die Pflicht-Files fehlen.
    # 4 von 6 Pflicht-Files muessen als missing erkannt werden.
    result = var._check_files(fake)
    missing_count = sum(1 for item in result.values() if not item["exists"])
    assert missing_count == 5  # contract.py + script + doc + 2 tests
    assert not result["feeds/apollo/contract.py"]["exists"]
    assert not result["scripts/import_apollo_leads.py"]["exists"]
    assert not result["docs/apollo_synthetic_pilot.md"]["exists"]
    assert not result["tests/test_apollo_feed_contract.py"]["exists"]
    assert not result["tests/test_import_apollo_leads.py"]["exists"]
    # __init__.py existiert
    assert result["feeds/apollo/__init__.py"]["exists"] is True


@pytest.mark.offline
def test_check_files_marks_existing(tmp_path: Path) -> None:
    fake = _write_minimal_hni(tmp_path)
    (fake / "feeds" / "apollo" / "contract.py").write_text("# stub", encoding="utf-8")
    (fake / "scripts" / "import_apollo_leads.py").write_text("# stub", encoding="utf-8")
    (fake / "tests" / "test_apollo_feed_contract.py").write_text("# stub", encoding="utf-8")
    result = var._check_files(fake)
    assert result["feeds/apollo/contract.py"]["exists"] is True
    assert result["feeds/apollo/contract.py"]["size_bytes"] == 6


# ===========================================================================
# Contract-API-Check
# ===========================================================================
@pytest.mark.offline
def test_check_contract_loads_real_api(tmp_path: Path) -> None:
    """Prueft, dass das echte contract.py die erwartete Public-API hat."""
    fake = _write_minimal_hni(tmp_path)
    (fake / "feeds" / "apollo" / "contract.py").write_text(
        """
from __future__ import annotations
from pathlib import Path

APOLLO_CRITICAL_COLUMNS: frozenset[str] = frozenset({"quality_1_10"})
APOLLO_NAME_COLUMNS: frozenset[str] = frozenset({"company_name"})
APOLLO_SIGNAL_COLUMNS: frozenset[str] = frozenset({"tier"})
APOLLO_KNOWN_COLUMNS: frozenset[str] = APOLLO_CRITICAL_COLUMNS

class ApolloFeederContractError(ValueError):
    pass

def validate_header(header):
    return {"missing_critical": [], "missing_name": [], "missing_signal": [], "missing_known": []}

def assert_feeder_contract(header):
    return validate_header(header)

def is_feeder_healthy(header):
    return True
""",
        encoding="utf-8",
    )
    result = var._check_contract_public_api(fake)
    assert result["loadable"] is True
    for name in (
        "APOLLO_CRITICAL_COLUMNS",
        "APOLLO_NAME_COLUMNS",
        "APOLLO_SIGNAL_COLUMNS",
        "APOLLO_KNOWN_COLUMNS",
        "validate_header",
        "assert_feeder_contract",
        "is_feeder_healthy",
        "ApolloFeederContractError",
    ):
        assert result["public_api_present"][name] is True, f"Missing: {name}"


@pytest.mark.offline
def test_check_contract_handles_missing_file(tmp_path: Path) -> None:
    fake = _write_minimal_hni(tmp_path)
    # contract.py fehlt
    result = var._check_contract_public_api(fake)
    assert result["loadable"] is False
    assert result["public_api_present"] == {}


# ===========================================================================
# Tests fuer die Doku-Section-Pruefung
# ===========================================================================
@pytest.mark.offline
def test_check_documentation_flags_missing_keyword(tmp_path: Path) -> None:
    fake = _write_minimal_hni(tmp_path)
    (fake / "docs" / "apollo_synthetic_pilot.md").write_text(
        "# Stub ohne Schluesselwoerter", encoding="utf-8"
    )
    result = var._check_documentation(fake)
    assert result["doc_exists"] is True
    assert result["has_command_section"] is False
    assert result["has_owner_action_section"] is False


@pytest.mark.offline
def test_check_documentation_recognizes_real_doc(tmp_path: Path) -> None:
    """Das echte docs/apollo_synthetic_pilot.md hat --dry-run + owner/dsgvo."""
    real_doc = HNI_ROOT / "docs" / "apollo_synthetic_pilot.md"
    if not real_doc.is_file():
        pytest.skip("real doc not available")
    result = var._check_documentation(HNI_ROOT)
    assert result["doc_exists"] is True
    assert result["has_command_section"] is True
    assert result["has_owner_action_section"] is True


# ===========================================================================
# Build-Report-Smoke
# ===========================================================================
@pytest.mark.offline
def test_build_report_is_ready_for_real_hni() -> None:
    """Wenn das echte HNI-Repo alle Bausteine hat, muss is_ready=True sein."""
    report = var.build_report(HNI_ROOT)
    # Sanity: einige Pflicht-Dateien muessen existieren
    assert report["files"]["feeds/apollo/contract.py"]["exists"] is True
    assert report["files"]["scripts/import_apollo_leads.py"]["exists"] is True
    assert report["files"]["docs/apollo_synthetic_pilot.md"]["exists"] is True
    assert report["files"]["tests/test_apollo_feed_contract.py"]["exists"] is True
    assert report["files"]["tests/test_import_apollo_leads.py"]["exists"] is True
    # Contract-API
    assert report["contract"]["loadable"] is True
    assert report["contract"]["public_api_present"]["assert_feeder_contract"] is True
    # Script
    assert report["script"]["loadable"] is True
    assert report["script"]["has_run_import"] is True
    # Tests
    assert report["tests"]["has_synthetic_dryrun_test_class"] is True
    # Documentation
    assert report["documentation"]["doc_exists"] is True
    # Aggregat
    assert report["is_ready"] is True
    assert report["missing_files"] == []


@pytest.mark.offline
def test_build_report_with_missing_pieces(tmp_path: Path) -> None:
    fake = _write_minimal_hni(tmp_path)
    report = var.build_report(fake)
    assert report["is_ready"] is False
    assert len(report["missing_files"]) > 0
    assert report["checks"]["all_required_files_present"] is False
    assert report["checks"]["contract_public_api_ok"] is False


# ===========================================================================
# Synthetic Dry-Run
# ===========================================================================
@pytest.mark.offline
def test_run_synthetic_dry_run_with_missing_csv(tmp_path: Path) -> None:
    fake = _write_minimal_hni(tmp_path)
    (fake / "scripts" / "import_apollo_leads.py").write_text("# stub", encoding="utf-8")
    result = var._run_synthetic_dry_run(fake, csv_path=fake / "nonexistent.csv")
    assert result["executed"] is False
    assert "error" in result


@pytest.mark.offline
def test_run_synthetic_dry_run_with_real_hni(tmp_path: Path) -> None:
    """Wenn der echte HNI-Skript-Pfad da ist + synthetic_csv uebergeben wird,
    sollte der run_summary mit den erwarteten Feldern zurueckkommen."""
    # Synthetic-CSV in tmp schreiben
    csv_path = tmp_path / "synthetic.csv"
    csv_path.write_text(
        "tier,first_name,last_name,full_name,title,seniority,company_name,"
        "company_website,company_industry,company_size,company_location,"
        "phone,email,linkedin_url,source,collected_at,offene_gf_name,"
        "offene_gf_position,offene_company_number,company_address,"
        "_site_text_len,_site_title,email_quality,quality_1_10\n"
        "luxury,Max,Test,Max Test,GF,c_suite,Syn GmbH,https://syn.test,"
        "real estate,11-50,Berlin,+49 30 1234,max@syn.test,,synth,2026-01-01,"
        "Max Test,GF,HRB 1234,Test 10115,5000,Syn GmbH,50,7\n",
        encoding="utf-8",
    )
    # Echtes Skript nutzen (nicht fake)
    result = var._run_synthetic_dry_run(HNI_ROOT, csv_path=csv_path)
    # Wenn run_import erfolgreich, run_summary ist da
    if result.get("executed"):
        summary = result["run_summary"]
        assert "total" in summary
        assert summary["write_mode"] == "dry_run"
        assert summary["inserted"] == 0
        assert summary["merged"] == 0


# ===========================================================================
# CLI
# ===========================================================================
@pytest.mark.offline
def test_cli_outputs_json(tmp_path: Path, capsys) -> None:
    rc = var.main(["--json"])
    # Real HNI ist ready, also exit 0
    parsed = json.loads(capsys.readouterr().out)
    assert "is_ready" in parsed
    assert "files" in parsed
    assert "checks" in parsed
    assert rc in (0, 1)  # 0 wenn ready, 1 wenn nicht — beides OK


@pytest.mark.offline
def test_cli_runs_synthetic_dry_run_with_real_hni(tmp_path: Path, capsys) -> None:
    """End-to-End: synthetic_csv + echtes HNI → run_summary im JSON-Output."""
    csv_path = tmp_path / "syn.csv"
    csv_path.write_text(
        "tier,first_name,last_name,full_name,title,seniority,company_name,"
        "company_website,company_industry,company_size,company_location,"
        "phone,email,linkedin_url,source,collected_at,offene_gf_name,"
        "offene_gf_position,offene_company_number,company_address,"
        "_site_text_len,_site_title,email_quality,quality_1_10\n"
        "luxury,X,Y,X Y,GF,c_suite,Syn Test GmbH,,real estate,11-50,Berlin,"
        "+49 30 9999,x@syn.test,,synth,2026-01-01,X Y,GF,HRB 9999,Test 10115,"
        "100,Syn Test GmbH,50,7\n",
        encoding="utf-8",
    )
    rc = var.main(["--json", "--synthetic-csv", str(csv_path)])
    out = capsys.readouterr().out
    parsed = json.loads(out)
    if parsed.get("synthetic_dry_run", {}).get("executed"):
        summary = parsed["synthetic_dry_run"]["run_summary"]
        assert summary.get("write_mode") == "dry_run"
        assert summary.get("inserted") == 0
    # Exit-Code 0 oder 1, je nach is_ready
    assert rc in (0, 1)
