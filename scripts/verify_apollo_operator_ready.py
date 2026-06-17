"""Read-only Verifier fuer die Apollo-Operator-Readiness im HNI-Projekt.

Prueft NUR, ob die Bausteine fuer einen Apollo-Dry-Run operativ vorhanden sind:
  - feeds/apollo/contract.py mit assert_feeder_contract() (fail-closed)
  - scripts/import_apollo_leads.py mit run_import() + dry-run-Default
  - docs/apollo_synthetic_pilot.md (Operator-Doku)
  - tests/test_apollo_feed_contract.py (Contract-Tests)
  - tests/test_import_apollo_leads.py::TestSyntheticDryRunOperatorPath (Pilot-Tests)

Optional: fuehrt einen synthetischen Dry-Run aus (kein DB-Write, kein --execute),
wenn --synthetic-csv <PFAD> uebergeben wird. NIEMALS echte Apollo-CSV.

Aufruf:
    .venv/Scripts/python.exe scripts/verify_apollo_operator_ready.py
    .venv/Scripts/python.exe scripts/verify_apollo_operator_ready.py --json
    .venv/Scripts/python.exe scripts/verify_apollo_operator_ready.py --synthetic-csv D:/temp/hni_apollo/synthetic.csv --json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# Erwartete Dateipfade (relativ zu ROOT, injizierbar fuer Tests).
DEFAULT_REQUIRED_FILES: dict[str, str] = {
    "feeds/apollo/contract.py": "Apollo Feeder Contract (fail-closed header validation)",
    "feeds/apollo/__init__.py": "Apollo feeds package init",
    "scripts/import_apollo_leads.py": "Apollo Import Script (dry-run default)",
    "docs/apollo_synthetic_pilot.md": "Apollo Operator Pilot Documentation",
    "tests/test_apollo_feed_contract.py": "Apollo Feeder Contract Tests",
    "tests/test_import_apollo_leads.py": "Apollo Import Tests (incl. SyntheticDryRunOperatorPath)",
}


def _check_files(ROOT: Path) -> dict[str, dict[str, Any]]:
    """Prueft alle erforderlichen Dateien und sammelt Metadaten."""
    results: dict[str, dict[str, Any]] = {}
    for rel_path, description in DEFAULT_REQUIRED_FILES.items():
        full = ROOT / rel_path
        item: dict[str, Any] = {
            "path": rel_path,
            "description": description,
            "exists": full.is_file(),
        }
        if item["exists"]:
            try:
                item["size_bytes"] = full.stat().st_size
            except OSError:
                item["size_bytes"] = None
        results[rel_path] = item
    return results


def _check_contract_public_api(ROOT: Path) -> dict[str, Any]:
    """Laedt feeds.apollo.contract und prueft die kritische Public-API."""
    spec_path = ROOT / "feeds" / "apollo" / "contract.py"
    result: dict[str, Any] = {
        "module_path": str(spec_path.relative_to(ROOT)),
        "loadable": False,
        "public_api_present": {},
    }
    if not spec_path.is_file():
        return result
    try:
        spec = importlib.util.spec_from_file_location("feeds_apollo_contract", spec_path)
        if spec is None or spec.loader is None:
            return result
        mod = importlib.util.module_from_spec(spec)
        sys.modules["feeds_apollo_contract"] = mod
        spec.loader.exec_module(mod)
        result["loadable"] = True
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
            result["public_api_present"][name] = hasattr(mod, name)
    except Exception as exc:
        result["load_error"] = f"{type(exc).__name__}: {exc}"
    return result


def _check_dry_run_script(ROOT: Path) -> dict[str, Any]:
    """Prueft, dass scripts/import_apollo_leads.py als Modul laedt + run_import hat."""
    spec_path = ROOT / "scripts" / "import_apollo_leads.py"
    result: dict[str, Any] = {
        "script_path": str(spec_path.relative_to(ROOT)),
        "loadable": False,
        "has_run_import": False,
    }
    if not spec_path.is_file():
        return result
    try:
        spec = importlib.util.spec_from_file_location("hni_import_apollo_leads", spec_path)
        if spec is None or spec.loader is None:
            return result
        mod = importlib.util.module_from_spec(spec)
        sys.modules["hni_import_apollo_leads"] = mod
        spec.loader.exec_module(mod)
        result["loadable"] = True
        result["has_run_import"] = hasattr(mod, "run_import")
        result["has_dry_run_default"] = getattr(
            getattr(mod, "_build_parser", lambda: None)(), "_dry_run_action", None
        )
        result["has_execute_flag"] = hasattr(
            getattr(mod, "_build_parser", lambda: None)(), "_execute_action"
        )
        result["has_safe_log_name"] = hasattr(mod, "safe_log_name")
    except Exception as exc:
        result["load_error"] = f"{type(exc).__name__}: {exc}"
    return result


def _check_tests(ROOT: Path) -> dict[str, Any]:
    """Prueft Existenz + ungefaehre Test-Klassen-Dichte (Suche nach Namen)."""
    result: dict[str, Any] = {}
    contract_test = ROOT / "tests" / "test_apollo_feed_contract.py"
    import_test = ROOT / "tests" / "test_import_apollo_leads.py"
    result["contract_test_exists"] = contract_test.is_file()
    result["import_test_exists"] = import_test.is_file()
    if import_test.is_file():
        text = import_test.read_text(encoding="utf-8", errors="replace")
        result["has_synthetic_dryrun_test_class"] = "TestSyntheticDryRunOperatorPath" in text
    else:
        result["has_synthetic_dryrun_test_class"] = False
    if contract_test.is_file():
        text = contract_test.read_text(encoding="utf-8", errors="replace")
        result["has_assert_feeder_contract_test"] = "assert_feeder_contract" in text
    else:
        result["has_assert_feeder_contract_test"] = False
    return result


def _check_documentation(ROOT: Path) -> dict[str, Any]:
    """Prueft die Doku auf Schluessel-Sections."""
    doc_path = ROOT / "docs" / "apollo_synthetic_pilot.md"
    result: dict[str, Any] = {
        "doc_exists": doc_path.is_file(),
        "has_command_section": False,
        "has_owner_action_section": False,
        "has_dry_run_default_callout": False,
    }
    if not doc_path.is_file():
        return result
    text = doc_path.read_text(encoding="utf-8", errors="replace")
    lowered = text.lower()
    result["has_command_section"] = "--dry-run" in lowered or "dry-run" in lowered
    result["has_owner_action_section"] = "owner" in lowered and "dsgvo" in lowered
    result["has_dry_run_default_callout"] = "default" in lowered and "dry-run" in lowered
    return result


def _run_synthetic_dry_run(ROOT: Path, csv_path: Path) -> dict[str, Any]:
    """Fuehrt run_import() mit dry_run=True aus, ohne DB-Writes.

    Gibt den Run-Result-Dict zurueck (vom Skript produziert). NIEMALS echte Daten.
    """
    spec_path = ROOT / "scripts" / "import_apollo_leads.py"
    result: dict[str, Any] = {
        "synthetic_csv": str(csv_path),
        "executed": False,
    }
    if not spec_path.is_file():
        return result
    if not csv_path.is_file():
        result["error"] = f"synthetic_csv not found: {csv_path}"
        return result
    try:
        spec = importlib.util.spec_from_file_location("hni_import_apollo_leads_dryrun", spec_path)
        if spec is None or spec.loader is None:
            return result
        mod = importlib.util.module_from_spec(spec)
        sys.modules["hni_import_apollo_leads_dryrun"] = mod
        spec.loader.exec_module(mod)
        run_result = mod.run_import(
            csv_path=csv_path,
            db_path=None,  # dry_run → keine DB noetig
            suppression_path=None,
            dry_run=True,
        )
        result["executed"] = True
        result["run_summary"] = {
            k: run_result.get(k)
            for k in (
                "total",
                "filtered_out",
                "suppressed",
                "would_import",
                "inserted",
                "merged",
                "tier_missing",
                "degraded_count",
                "missing_signal_columns",
                "write_mode",
                "dry_run",
            )
        }
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def build_report(
    ROOT: Path,
    *,
    synthetic_csv: Optional[Path] = None,
    required_files: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """Baut den vollstaendigen Readiness-Report."""
    if required_files is None:
        required_files = DEFAULT_REQUIRED_FILES
    files_result = _check_files(ROOT)
    contract = _check_contract_public_api(ROOT)
    script = _check_dry_run_script(ROOT)
    tests = _check_tests(ROOT)
    docs = _check_documentation(ROOT)
    dry_run = _run_synthetic_dry_run(ROOT, synthetic_csv) if synthetic_csv is not None else None

    # Readiness-Bewertung
    all_files_present = all(item["exists"] for item in files_result.values())
    contract_ok = contract.get("loadable") and all(
        contract.get("public_api_present", {}).get(n, False)
        for n in (
            "APOLLO_CRITICAL_COLUMNS",
            "APOLLO_NAME_COLUMNS",
            "APOLLO_SIGNAL_COLUMNS",
            "APOLLO_KNOWN_COLUMNS",
            "validate_header",
            "assert_feeder_contract",
            "is_feeder_healthy",
            "ApolloFeederContractError",
        )
    )
    script_ok = script.get("loadable") and script.get("has_run_import")
    tests_ok = (
        tests.get("contract_test_exists")
        and tests.get("import_test_exists")
        and tests.get("has_synthetic_dryrun_test_class")
        and tests.get("has_assert_feeder_contract_test")
    )
    docs_ok = (
        docs.get("doc_exists")
        and docs.get("has_command_section")
        and docs.get("has_owner_action_section")
    )
    is_ready = all([all_files_present, contract_ok, script_ok, tests_ok, docs_ok])

    # Fehlende Pfade
    missing = [path for path, item in files_result.items() if not item["exists"]]

    return {
        "is_ready": is_ready,
        "missing_files": missing,
        "files": files_result,
        "contract": contract,
        "script": script,
        "tests": tests,
        "documentation": docs,
        "synthetic_dry_run": dry_run,
        "checks": {
            "all_required_files_present": all_files_present,
            "contract_public_api_ok": contract_ok,
            "script_loadable_with_run_import": script_ok,
            "tests_present_and_complete": tests_ok,
            "documentation_present_and_complete": docs_ok,
        },
    }


def render_console(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("=== HNI Apollo Operator-Readiness ===")
    lines.append(f"is_ready: {report['is_ready']}  missing_files: {len(report['missing_files'])}")
    for check_name, ok in report["checks"].items():
        mark = "OK" if ok else "FAIL"
        lines.append(f"  [{mark}] {check_name}")
    lines.append("")
    if report["missing_files"]:
        lines.append("Missing files:")
        for m in report["missing_files"]:
            lines.append(f"  - {m}")
        lines.append("")
    if report["synthetic_dry_run"]:
        dry = report["synthetic_dry_run"]
        lines.append(f"Synthetic dry-run executed: {dry.get('executed')}")
        if dry.get("run_summary"):
            for k, v in dry["run_summary"].items():
                lines.append(f"  {k}: {v}")
        if dry.get("error"):
            lines.append(f"  error: {dry['error']}")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="HNI Apollo Operator-Readiness (read-only).")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output als JSON.",
    )
    parser.add_argument(
        "--synthetic-csv",
        type=Path,
        default=None,
        help="Optional: fuehre einen synthetischen Dry-Run mit dieser CSV aus.",
    )
    args = parser.parse_args(argv)

    report = build_report(ROOT, synthetic_csv=args.synthetic_csv)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    else:
        print(render_console(report))
    return 0 if report["is_ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
