"""Tests fuer scripts/check_push_readiness.py (metadata-only Push-Gate).

Fixiert die Wave-8-Lektion (Commit 34e75c5): die 11 damals untrackten
PII-Artefakt-Klassen muessen vom Checker erkannt werden, und der aktuelle
Index muss sauber sein.
"""
from scripts.check_push_readiness import find_forbidden_tracked, _git_lines

# Exakt die Pfad-Klassen aus dem Wave-8-Befund (damals tracked, heute verboten)
WAVE8_ARTIFACT_PATHS = [
    "scripts/artifacts/e2e_smoke.log",
    "scripts/artifacts/smoke_output.txt",
    "scripts/diagnose_ba_detail_click.log",
    "scripts/e2e_captcha_out.txt",
    "scripts/e2e_output_v3.txt",
    "scripts/last_run_discovery_v2.log",
    "scripts/whisper_config_test_out.txt",
]

LEGITIMATE_PATHS = [
    ".env.example",
    "export_to_sheets.py",
    "legal_osint_tracker/pipelines/export.py",
    "scripts/export_maltego.py",
    "tests/test_export.py",
    "README.md",
]


def test_all_wave8_artifact_classes_are_detected():
    violations = find_forbidden_tracked(WAVE8_ARTIFACT_PATHS)
    flagged_paths = {line.split("  [")[0] for line in violations}
    missing = set(WAVE8_ARTIFACT_PATHS) - flagged_paths
    assert not missing, f"Wave-8-Klassen NICHT erkannt: {sorted(missing)}"


def test_pii_data_classes_are_detected():
    risky = [
        "leads.db",
        "data/leads_export.csv",
        "ergebnisse.jsonl",
        "tr_clean.html",
        "config/session_cookies.json",
        ".env.production",
        "deploy_key.pem",
    ]
    violations = find_forbidden_tracked(risky)
    flagged_paths = {line.split("  [")[0] for line in violations}
    missing = set(risky) - flagged_paths
    assert not missing, f"PII-Klassen NICHT erkannt: {sorted(missing)}"


def test_legitimate_paths_are_not_flagged():
    violations = find_forbidden_tracked(LEGITIMATE_PATHS)
    assert violations == [], f"False Positives: {violations}"


def test_current_index_is_clean():
    """Integrations-Check: der ECHTE Git-Index traegt aktuell keine Verstoesse."""
    tracked = _git_lines("ls-files")
    assert tracked, "git ls-files leer — laeuft der Test im Repo?"
    violations = find_forbidden_tracked(tracked)
    assert violations == [], (
        "Index traegt verbotene Dateien — vor Push beheben:\n" + "\n".join(violations)
    )
