"""Push-Readiness-Checker fuer das HNI-Repo (metadata-only).

Prueft VOR einem `git push`, dass keine PII-/Runtime-Dateiklassen im Git-Index
liegen (Wave-8-Befund: 11 Artefakte mussten in 34e75c5 untrackt werden).
Liest ausschliesslich Git-METADATEN (ls-files, status, rev-list) — niemals
Dateiinhalte.

Repo-Sichtbarkeit: wird maschinell ueber `gh repo view --json visibility`
(authentifizierte GitHub CLI) verifiziert. Anon-denied reicht NICHT
(Incident 2026-06-08: Repo war PUBLIC). Ohne eingeloggtes `gh` bleibt der
Private-Check manuell.

Aufruf:  python scripts/check_push_readiness.py [--require-private]
Exit:    0 = push-ready (ohne --require-private bleibt Private-Check manuell,
              falls gh nicht verifizieren konnte)
         2 = Blocker gefunden (Ausgabe lesen, NICHT pushen)
         3 = --require-private gesetzt, aber PRIVATE nicht maschinell bestaetigt
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GIT_TIMEOUT_SECONDS = 30
GH_TIMEOUT_SECONDS = 30
EXIT_READY = 0
EXIT_BLOCKED = 2
EXIT_PRIVATE_UNVERIFIED = 3

VISIBILITY_PRIVATE = "private"
VISIBILITY_NOT_PRIVATE = "not_private"
VISIBILITY_UNVERIFIABLE = "unverifiable"

# Dateiklassen, die NIE getrackt sein duerfen (Regex auf Index-Pfade).
# Spiegelt .gitignore + den Wave-8-PII-Befund (Commit 34e75c5).
FORBIDDEN_TRACKED_PATTERNS = [
    (r"^\.env$", ".env (Live-Keys)"),
    (r"^\.env\.(?!example$).+", ".env-Variante (nur .env.example erlaubt)"),
    (r"\.log$", "Runtime-Log (PII-Risiko)"),
    (r"\.(db|sqlite|sqlite3)$", "Datenbank (Lead-PII)"),
    (r"\.csv$", "CSV-Export (Lead-PII)"),
    (r"\.jsonl$", "JSONL-Dump (PII-Risiko)"),
    (r"^data/", "data/-Verzeichnis (Runtime-Daten)"),
    (r"(^|/)tr_.*\.html$", "Transparenzregister-Debug-Dump"),
    (r"^scripts/artifacts/", "Skript-Artefakte (Wave-8-Klasse)"),
    (r"^scripts/.*\.(txt|out)$", "Skript-Output (Wave-8-Klasse, z. B. e2e_*.txt)"),
    (r"(cookies?|credentials?|secret[^/]*)\.json$", "Session-/Credential-JSON"),
    (r"\.(pem|key|pfx|p12)$", "privater Schluessel"),
]


def find_forbidden_tracked(tracked_paths: list[str]) -> list[str]:
    """Gibt Verstoesse als 'pfad  [grund]'-Zeilen zurueck (reine Pfad-Logik, testbar)."""
    violations = []
    for pattern, reason in FORBIDDEN_TRACKED_PATTERNS:
        regex = re.compile(pattern)
        for path in tracked_paths:
            if regex.search(path):
                violations.append("%s  [%s]" % (path, reason))
    return violations


def _git_lines(*args: str) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), *args],
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_SECONDS,
        check=True,
    )
    return [line for line in proc.stdout.splitlines() if line.strip()]


def parse_github_slug(remote_url: str) -> str | None:
    """Extrahiert 'owner/repo' aus einer GitHub-Remote-URL (https oder ssh)."""
    m = re.search(r"github\.com[:/]+([^/]+)/([^/\s]+?)(?:\.git)?/?$", remote_url.strip())
    if not m:
        return None
    return f"{m.group(1)}/{m.group(2)}"


def decide_visibility(gh_exit_code: int, gh_stdout: str, gh_stderr: str) -> tuple[str, str]:
    """Bewertet einen `gh repo view --json visibility`-Aufruf (reine Logik, testbar).

    Returns:
        (status, detail) mit status in {private, not_private, unverifiable}.
        Fail-closed: alles Unklare ist 'unverifiable', NIE 'private'.
    """
    if gh_exit_code != 0:
        first_err = (gh_stderr or "").strip().splitlines()
        return (
            VISIBILITY_UNVERIFIABLE,
            first_err[0] if first_err else f"gh exit {gh_exit_code}",
        )
    try:
        payload = json.loads(gh_stdout or "{}")
    except json.JSONDecodeError:
        return (VISIBILITY_UNVERIFIABLE, "gh-Ausgabe kein JSON")
    visibility = str(payload.get("visibility") or "").strip().upper()
    if not visibility:
        return (VISIBILITY_UNVERIFIABLE, "Feld 'visibility' fehlt in gh-Antwort")
    if visibility == "PRIVATE":
        return (VISIBILITY_PRIVATE, "gh bestaetigt visibility=PRIVATE")
    return (VISIBILITY_NOT_PRIVATE, f"visibility={visibility}")


def check_remote_visibility() -> tuple[str, str]:
    """Maschineller Private-Check via authentifizierter GitHub CLI (`gh`)."""
    try:
        remote_lines = _git_lines("remote", "get-url", "origin")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return (VISIBILITY_UNVERIFIABLE, "kein origin-Remote aufloesbar")
    slug = parse_github_slug(remote_lines[0]) if remote_lines else None
    if not slug:
        return (VISIBILITY_UNVERIFIABLE, "origin ist keine GitHub-URL")
    try:
        proc = subprocess.run(
            ["gh", "repo", "view", slug, "--json", "visibility"],
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        return (VISIBILITY_UNVERIFIABLE, "gh (GitHub CLI) nicht installiert")
    except (subprocess.TimeoutExpired, OSError) as exc:
        return (VISIBILITY_UNVERIFIABLE, f"gh-Aufruf fehlgeschlagen: {type(exc).__name__}")
    return decide_visibility(proc.returncode, proc.stdout, proc.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HNI Push-Readiness-Gate")
    parser.add_argument(
        "--require-private",
        action="store_true",
        help="Exit != 0, wenn PRIVATE nicht maschinell via gh bestaetigt wurde",
    )
    args = parser.parse_args(argv)

    tracked = _git_lines("ls-files")
    violations = find_forbidden_tracked(tracked)
    dirty = _git_lines("status", "--porcelain")
    try:
        ahead = len(_git_lines("rev-list", "origin/main..HEAD"))
    except subprocess.CalledProcessError:
        ahead = -1  # kein origin/main aufloesbar
    visibility_status, visibility_detail = check_remote_visibility()

    print("PUSH-READINESS  (%d getrackte Dateien geprueft)" % len(tracked))
    print("BLOCKER : %d" % len(violations))
    for line in violations:
        print("  ROT  %s" % line)
    print("WARN    : %d dirty Files (werden nicht mitgepusht)" % len(dirty))
    print("INFO    : %s Commits ahead origin/main" % (ahead if ahead >= 0 else "?"))
    if visibility_status == VISIBILITY_PRIVATE:
        print("PRIVATE : maschinell verifiziert (%s)" % visibility_detail)
    elif visibility_status == VISIBILITY_NOT_PRIVATE:
        print("PRIVATE : NEIN — %s (Incident-Klasse 2026-06-08!)" % visibility_detail)
    else:
        print("PRIVATE : nicht maschinell verifizierbar (%s)" % visibility_detail)
        print("MANUELL : GitHub-Web-UI -> Repo MUSS 'Private' zeigen (anon-denied reicht NICHT)")

    if violations:
        print("VERDIKT : NICHT PUSHEN — Blocker zuerst beheben")
        return EXIT_BLOCKED
    if visibility_status == VISIBILITY_NOT_PRIVATE:
        print("VERDIKT : NICHT PUSHEN — Repo ist nicht privat")
        return EXIT_BLOCKED
    if args.require_private and visibility_status != VISIBILITY_PRIVATE:
        print("VERDIKT : NICHT PUSHEN — --require-private gesetzt, PRIVATE unbestaetigt")
        return EXIT_PRIVATE_UNVERIFIED
    if visibility_status == VISIBILITY_PRIVATE:
        print("VERDIKT : push-ready (Private-Gate maschinell bestanden)")
    else:
        print("VERDIKT : push-ready, sobald der manuelle Private-Check bestanden ist")
    return EXIT_READY


if __name__ == "__main__":
    sys.exit(main())
