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


# ---------------------------------------------------------------------------
# Maschineller Private-Check (gh repo view --json visibility) — fail-closed
# ---------------------------------------------------------------------------
def test_parse_github_slug_variants():
    from scripts.check_push_readiness import parse_github_slug

    assert parse_github_slug("https://github.com/owner/repo.git") == "owner/repo"
    assert parse_github_slug("https://github.com/owner/repo") == "owner/repo"
    assert parse_github_slug("git@github.com:owner/repo.git") == "owner/repo"
    assert parse_github_slug("https://gitlab.com/owner/repo.git") is None
    assert parse_github_slug("") is None


def test_decide_visibility_private_only_on_explicit_private():
    from scripts.check_push_readiness import (
        VISIBILITY_NOT_PRIVATE,
        VISIBILITY_PRIVATE,
        decide_visibility,
    )

    status, _ = decide_visibility(0, '{"visibility": "PRIVATE"}', "")
    assert status == VISIBILITY_PRIVATE
    status, detail = decide_visibility(0, '{"visibility": "PUBLIC"}', "")
    assert status == VISIBILITY_NOT_PRIVATE
    assert "PUBLIC" in detail
    # INTERNAL (GH Enterprise) ist NICHT private im Sinne des Gates
    status, _ = decide_visibility(0, '{"visibility": "INTERNAL"}', "")
    assert status == VISIBILITY_NOT_PRIVATE


def test_decide_visibility_fails_closed_on_errors():
    """Auth-Fehler, kaputtes JSON, fehlendes Feld => unverifiable, NIE private."""
    from scripts.check_push_readiness import (
        VISIBILITY_UNVERIFIABLE,
        decide_visibility,
    )

    status, detail = decide_visibility(1, "", "gh: To get started with GitHub CLI, run gh auth login")
    assert status == VISIBILITY_UNVERIFIABLE
    assert "auth login" in detail
    status, _ = decide_visibility(0, "kein json", "")
    assert status == VISIBILITY_UNVERIFIABLE
    status, _ = decide_visibility(0, "{}", "")
    assert status == VISIBILITY_UNVERIFIABLE
    status, _ = decide_visibility(0, '{"visibility": ""}', "")
    assert status == VISIBILITY_UNVERIFIABLE


def test_main_blocks_when_repo_not_private(monkeypatch, capsys):
    import scripts.check_push_readiness as cpr

    monkeypatch.setattr(
        cpr, "check_remote_visibility", lambda: (cpr.VISIBILITY_NOT_PRIVATE, "visibility=PUBLIC")
    )
    rc = cpr.main([])
    out = capsys.readouterr().out
    assert rc == cpr.EXIT_BLOCKED
    assert "NICHT PUSHEN" in out


def test_main_require_private_gates_on_unverifiable(monkeypatch, capsys):
    import scripts.check_push_readiness as cpr

    monkeypatch.setattr(
        cpr, "check_remote_visibility", lambda: (cpr.VISIBILITY_UNVERIFIABLE, "gh nicht eingeloggt")
    )
    rc = cpr.main(["--require-private"])
    assert rc == cpr.EXIT_PRIVATE_UNVERIFIED
    # Ohne --require-private bleibt es push-ready mit manuellem Pflichtschritt
    rc = cpr.main([])
    out = capsys.readouterr().out
    assert rc == cpr.EXIT_READY
    assert "MANUELL" in out


def test_main_passes_gate_when_machine_verified_private(monkeypatch, capsys):
    import scripts.check_push_readiness as cpr

    monkeypatch.setattr(
        cpr, "check_remote_visibility", lambda: (cpr.VISIBILITY_PRIVATE, "gh bestaetigt")
    )
    rc = cpr.main(["--require-private"])
    out = capsys.readouterr().out
    assert rc == cpr.EXIT_READY
    assert "maschinell" in out
