"""Push-Readiness-Checker fuer das HNI-Repo (metadata-only).

Prueft VOR einem `git push`, dass keine PII-/Runtime-Dateiklassen im Git-Index
liegen (Wave-8-Befund: 11 Artefakte mussten in 34e75c5 untrackt werden).
Liest ausschliesslich Git-METADATEN (ls-files, status, rev-list) — niemals
Dateiinhalte. Die Repo-Sichtbarkeit (PRIVATE) kann offline NICHT geprueft
werden und bleibt ein manueller Pflichtschritt (Incident 2026-06-08:
anon-denied != private).

Aufruf:  python scripts/check_push_readiness.py
Exit:    0 = push-ready (manueller Private-Check bleibt Pflicht)
         2 = Blocker gefunden (Ausgabe lesen, NICHT pushen)
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GIT_TIMEOUT_SECONDS = 30
EXIT_READY = 0
EXIT_BLOCKED = 2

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


def main() -> int:
    tracked = _git_lines("ls-files")
    violations = find_forbidden_tracked(tracked)
    dirty = _git_lines("status", "--porcelain")
    try:
        ahead = len(_git_lines("rev-list", "origin/main..HEAD"))
    except subprocess.CalledProcessError:
        ahead = -1  # kein origin/main aufloesbar

    print("PUSH-READINESS  (%d getrackte Dateien geprueft)" % len(tracked))
    print("BLOCKER : %d" % len(violations))
    for line in violations:
        print("  ROT  %s" % line)
    print("WARN    : %d dirty Files (werden nicht mitgepusht)" % len(dirty))
    print("INFO    : %s Commits ahead origin/main" % (ahead if ahead >= 0 else "?"))
    print("MANUELL : GitHub-Web-UI -> Repo MUSS 'Private' zeigen (anon-denied reicht NICHT)")

    if violations:
        print("VERDIKT : NICHT PUSHEN — Blocker zuerst beheben")
        return EXIT_BLOCKED
    print("VERDIKT : push-ready, sobald der manuelle Private-Check bestanden ist")
    return EXIT_READY


if __name__ == "__main__":
    sys.exit(main())
