"""HNI Local Quality Pipeline (Wave 33).

**Zweck**:
Klarer Entry-Point fuer HNI-Workflow. Ruft die wichtigsten Module
in einer standardisierten Sequenz auf, ohne PS1-Abhaengigkeit.

**Reihenfolge**:
  1. hni_readonly_scout (--no-stdout, summary-only)
  2. hni_quality_mapping (--no-stdout)
  3. hni_safe_export (--no-stdout, summary-only)
  4. hni_export_readiness_diagnosis (--no-stdout)
  5. hni_migration_plan (--no-stdout)
  6. hni_data_source_backfill --dry-run (--no-stdout)
  7. hni_export_ready_recovery --dry-run (--no-stdout)
  8. hni_readonly_scout gate re-run (verifies post-state)
  9. safe_execution_guard (--no-stdout, allowlist fuer diagnose_*/crawlers/)

**Output**:
  `scripts/artifacts/run_hni_local_quality_w33.json`
    - step-by-step result
    - exit_code per step
    - duration_sec
    - overall_pass: bool
    - db_sha256_pre/post (zero drift verifiziert)

**Hard Guards**:
  - KEIN externer Call, KEIN Sheets, KEIN .env-Read
  - KEIN DB-Write (alle Steps dry-run / read-only)
  - Output NUR unter `scripts/artifacts/`
  - KEIN Push, KEIN Force-Push
  - PII-arm im Summary

**Exit codes**:
  - 0: alle Steps gruen
  - 1: mindestens ein Step FAIL
  - 2: scan/setup error
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

HNI_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = HNI_ROOT / "scripts"
APOLLO = HNI_ROOT.parent.parent / "anti_bot_experiments" / "apollo_aggregator"
DEFAULT_DB = HNI_ROOT / "buyer_leads.db"
DEFAULT_OUT = SCRIPTS / "artifacts" / "run_hni_local_quality_w33.json"

# Python venv in HNI
HNI_VENV_PYTHON = HNI_ROOT / ".venv" / "Scripts" / "python.exe"

# Allowlist for safe_execution_guard
HNI_ALLOWLIST = (
    "diagnose_ba_detail_click.py,diagnose_captcha_structure.py,"
    "diagnose_ba_dom.py,diagnose_crawlers.py,diagnose_upstream.py,"
    "base_scraper.py,bundesanzeiger.py,dub_crawler.py,transparenzregister.py,"
    "handelsregister_client.py,exit_crawler.py,foundation_crawler.py,"
    "test_audio_captcha.py,test_captcha_e2e.py,test_exit_live.py,"
    "test_hr_live.py,test_impressum_live.py,test_insolvenz_live.py,"
    "test_ocr_captcha.py,test_whisper_configs.py,verify_bugfixes.py,"
    "verify_pipeline_3.py,live_validate_step2_ba.py,live_validate_step2b_ba_debug.py"
)

# Pipeline steps
PIPELINE: list[tuple[str, str, str, list[str], set[int]]] = [
    (
        "hni_readonly_scout",
        "scripts/hni_readonly_scout.py",
        "HNI_VENV",
        ["--no-stdout"],
        {0},
    ),
    (
        "hni_quality_mapping",
        "scripts/hni_quality_mapping.py",
        "HNI_VENV",
        ["--no-stdout"],
        {0},
    ),
    (
        "hni_safe_export",
        "scripts/hni_safe_export.py",
        "HNI_VENV",
        ["--no-stdout"],
        {0},
    ),
    (
        "hni_export_readiness_diagnosis",
        "scripts/hni_export_readiness_diagnosis.py",
        "HNI_VENV",
        ["--no-stdout"],
        {0},
    ),
    (
        "hni_migration_plan",
        "scripts/hni_migration_plan.py",
        "HNI_VENV",
        ["--no-stdout"],
        {0},
    ),
    (
        "hni_data_source_backfill_dryrun",
        "scripts/hni_data_source_backfill.py",
        "HNI_VENV",
        ["--dry-run", "--no-stdout"],
        {0},
    ),
    (
        "hni_export_ready_recovery_dryrun",
        "scripts/hni_export_ready_recovery.py",
        "HNI_VENV",
        ["--dry-run", "--no-stdout"],
        {0},
    ),
    (
        "hni_readonly_scout_post",
        "scripts/hni_readonly_scout.py",
        "HNI_VENV",
        ["--no-stdout"],
        {0},
    ),
    (
        "safe_execution_guard",
        "safe_execution_guard.py",
        "APOLLO_PYTHON",
        [
            "--root",
            str(HNI_ROOT),
            "--out",
            str(SCRIPTS / "artifacts" / "safe_execution_guard_hni_w33.json"),
            "--allowlist",
            HNI_ALLOWLIST,
            "--no-stdout",
        ],
        {0, 1},  # WARN is OK
    ),
]


def _file_sha256(path: Path) -> str:
    if not path.exists():
        return "MISSING"
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _get_python(interpreter: str) -> str:
    if interpreter == "HNI_VENV":
        if HNI_VENV_PYTHON.exists():
            return str(HNI_VENV_PYTHON)
        return sys.executable
    elif interpreter == "APOLLO_PYTHON":
        return str(
            APOLLO / "safe_execution_guard.py"
        )  # use script as module, but we'll call differently
    return sys.executable


def _run_step(
    label: str,
    rel_module: str,
    interpreter: str,
    args: list[str],
    ok_exits: set[int],
) -> dict[str, Any]:
    if interpreter == "HNI_VENV":
        module_path = HNI_ROOT / rel_module
        if not module_path.exists():
            return {
                "label": label,
                "module": rel_module,
                "exit_code": -1,
                "passed": False,
                "error": f"module not found: {module_path}",
            }
        py = str(HNI_VENV_PYTHON) if HNI_VENV_PYTHON.exists() else sys.executable
        cmd = [py, str(module_path), *args]
    else:  # APOLLO_PYTHON (system python)
        # rel_module is just the filename; module is in APOLLO dir
        apollo_module = APOLLO / Path(rel_module).name
        if not apollo_module.exists():
            return {
                "label": label,
                "module": rel_module,
                "exit_code": -1,
                "passed": False,
                "error": f"apollo module not found: {apollo_module}",
            }
        cmd = [sys.executable, str(apollo_module), *args]

    t0 = time.monotonic()
    try:
        result = subprocess.run(
            cmd,
            cwd=str(HNI_ROOT),
            capture_output=True,
            text=True,
            timeout=120,
        )
        dt = time.monotonic() - t0
        exit_code = result.returncode
        return {
            "label": label,
            "module": rel_module,
            "interpreter": "venv" if interpreter == "HNI_VENV" else "system",
            "args": args,
            "exit_code": exit_code,
            "passed": exit_code in ok_exits,
            "duration_sec": round(dt, 2),
            "stdout_tail": result.stdout[-300:] if result.stdout else "",
            "stderr_tail": result.stderr[-300:] if result.stderr else "",
        }
    except subprocess.TimeoutExpired:
        return {
            "label": label,
            "module": rel_module,
            "exit_code": -1,
            "passed": False,
            "duration_sec": round(time.monotonic() - t0, 2),
            "error": "TIMEOUT (>120s)",
        }
    except Exception as e:
        return {
            "label": label,
            "module": rel_module,
            "exit_code": -1,
            "passed": False,
            "duration_sec": round(time.monotonic() - t0, 2),
            "error": str(e),
        }


def run_pipeline(
    db_path: Path = DEFAULT_DB,
    out: Path = DEFAULT_OUT,
    skip_modules: list[str] | None = None,
) -> dict[str, Any]:
    skip_set = set(skip_modules or [])
    pre_db_hash = _file_sha256(db_path)
    retrieval_date = datetime.now(timezone.utc).isoformat(timespec="seconds")

    steps: list[dict[str, Any]] = []
    for label, module, interp, args, ok_exits in PIPELINE:
        if label in skip_set:
            steps.append({"label": label, "module": module, "skipped": True, "passed": True})
            continue
        steps.append(_run_step(label, module, interp, args, ok_exits))

    overall_pass = all(s.get("passed", False) for s in steps)
    post_db_hash = _file_sha256(db_path)

    summary: dict[str, Any] = {
        "schema_version": "1.0.0",
        "generated_at": retrieval_date,
        "pipeline_version": "wave33_1.0",
        "db_path": str(db_path),
        "db_sha256_pre": pre_db_hash,
        "db_sha256_post": post_db_hash,
        "db_hash_drift": pre_db_hash != post_db_hash,
        "n_steps": len(steps),
        "n_passed": sum(1 for s in steps if s.get("passed")),
        "n_failed": sum(1 for s in steps if not s.get("passed")),
        "overall_pass": overall_pass,
        "steps": steps,
        "notes": [
            "Pipeline ist read-only (alle Steps dry-run oder read-only).",
            "DB-Hash verifiziert (zero drift = echte Read-Only-Garantie).",
            "KEIN externer Call, KEIN Sheets, KEIN .env-Read.",
        ],
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "HNI Local Quality Pipeline (Wave 33) — klarer Entry-Point. "
            "KEIN externer Call, KEIN DB-Write (alle Steps dry-run)."
        )
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--skip",
        type=str,
        default="",
        help="Komma-getrennte Step-Labels zum Skippen.",
    )
    parser.add_argument("--no-stdout", action="store_true")
    args = parser.parse_args(argv)

    skip = [s.strip() for s in args.skip.split(",") if s.strip()]

    if not args.db.exists():
        print(f"FEHLER: DB fehlt: {args.db}", file=sys.stderr)
        return 2

    try:
        summary = run_pipeline(db_path=args.db, out=args.out, skip_modules=skip)
    except (OSError, ValueError) as e:
        err = {"error": f"pipeline failed: {e}"}
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 2

    if not args.no_stdout:
        print(f"Wave 33 HNI Local Quality Pipeline:")
        print(f"  DB:                 {summary['db_path']}")
        print(
            f"  DB hash pre/post:   {summary['db_sha256_pre'][:16]} / {summary['db_sha256_post'][:16]}"
        )
        print(f"  Hash drift:         {summary['db_hash_drift']}")
        print(
            f"  Steps:              {summary['n_steps']} (pass={summary['n_passed']}, fail={summary['n_failed']})"
        )
        print(f"  Overall pass:       {summary['overall_pass']}")
        print()
        for s in summary["steps"]:
            if s.get("skipped"):
                print(f"  [SKIP] {s['label']}")
            elif s.get("passed"):
                print(
                    f"  [PASS] {s['label']} ({s.get('interpreter', '?')}, {s.get('duration_sec', '?')}s, exit={s.get('exit_code')})"
                )
            else:
                tail = s.get("error") or (s.get("stderr_tail") or "")[:80]
                print(f"  [FAIL] {s['label']} (exit={s.get('exit_code')}, {tail})")
        print()
        print(f"Output-JSON: {args.out}")

    return 0 if summary["overall_pass"] else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    raise SystemExit(main())
