#!/usr/bin/env python3
"""Container-Readiness fuer HNI Leads (Docker HEALTHCHECK + Server-Smoke).

Prueft ausschliesslich billige lokale Fakten, KEINE Live-APIs:
  1. Python-Version im Container-Supportfenster (3.11 <= v < 3.13, mechanize/deutschland-Gotcha)
  2. Settings laden ohne Exception (config_loader, Defaults + Baked-Prod-Overlay)
  3. State-Verzeichnis (DB-Pfad, Kuzu-Pfad, HNI_LOG_DIR) existiert und ist beschreibbar
  4. KUZU_RESET_GRAPH ist nicht aktiv (kein versehentlicher Graph-Wipe)
  5. legal_osint_tracker wird aus /app aufgeloest (Source shadowt site-packages-Duplikat)

Exit 0 = READY, Exit 1 = NOT READY (Grund auf stderr). Druckt NIEMALS Secret-Werte,
nur Pfade, Versionen und Booleans.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_ROOT = Path("/app")
if APP_ROOT.is_dir() and str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


def _fail(reason: str) -> int:
    print(f"NOT READY: {reason}", file=sys.stderr, flush=True)
    return 1


def main() -> int:
    if not ((3, 11) <= sys.version_info[:2] < (3, 13)):
        return _fail(f"python version out of window: {sys.version.split()[0]} (need 3.11-3.12)")

    try:
        import legal_osint_tracker  # noqa: F401
        from legal_osint_tracker.config.config_loader import (
            get_buyer_leads_db_path,
            get_settings,
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(f"settings import failed: {type(exc).__name__}")

    try:
        settings = get_settings()
        db_path = get_buyer_leads_db_path()
    except Exception as exc:  # noqa: BLE001
        return _fail(f"settings load failed: {type(exc).__name__}")

    try:
        import legal_osint_tracker as pkg

        pkg_file = Path(pkg.__file__ or "").resolve()
    except Exception:  # noqa: BLE001
        pkg_file = Path("?")
    if APP_ROOT.is_dir() and not str(pkg_file).startswith(str(APP_ROOT)):
        return _fail(f"package resolves outside /app: {pkg_file}")

    kuzu_raw = ((settings.get("kuzu") or {}).get("db_path") or "").strip()
    log_dir = Path(os.environ.get("HNI_LOG_DIR", "").strip() or "unset")
    candidates = [db_path.parent, Path(kuzu_raw) if kuzu_raw else None, log_dir]
    for cand in candidates:
        if cand is None or str(cand) == "unset":
            continue
        try:
            cand.mkdir(parents=True, exist_ok=True)
        except Exception as exc:  # noqa: BLE001
            return _fail(f"state dir not creatable: {cand} ({type(exc).__name__})")
        if not os.access(cand, os.W_OK):
            return _fail(f"state dir not writable: {cand}")

    if os.environ.get("KUZU_RESET_GRAPH", "").strip().lower() in ("1", "true", "yes"):
        return _fail("KUZU_RESET_GRAPH is active (wipe gate must stay off)")

    print(
        "READY "
        f"py={sys.version.split()[0]} "
        f"db_dir={db_path.parent} kuzu={kuzu_raw or 'default'} log_dir={log_dir}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
