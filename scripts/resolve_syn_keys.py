#!/usr/bin/env python3
"""Offline: SYN-* Company-Knoten per Fuzzy-Match mit echten HR-Nummern zusammenführen."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

# Repo-Root auf den Pfad legen
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from legal_osint_tracker.config.config_loader import get_settings
from legal_osint_tracker.kuzu_syn_resolve import resolve_syn_keys
from legal_osint_tracker.logging_setup import ensure_project_file_logging


def main() -> int:
    ensure_project_file_logging()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(description="Resolve SYN-* Company nodes in Kùzu to canonical register_nr")
    p.add_argument(
        "--db",
        type=str,
        default="",
        help="Kùzu database path or directory (default: settings kuzu.db_path)",
    )
    p.add_argument("--dry-run", action="store_true", help="Print actions without writing")
    p.add_argument(
        "--reset-graph",
        action="store_true",
        help="Bei Legacy-Kùzu-Schema graph.kuzu löschen und neu aufbauen",
    )
    args = p.parse_args()
    db_arg = str(args.db).strip()
    if db_arg:
        db_path: str | Path = db_arg
    else:
        db_path = str((get_settings().get("kuzu") or {}).get("db_path") or "./data/kuzu")
    for line in resolve_syn_keys(
        db_path, dry_run=bool(args.dry_run), reset_graph=bool(args.reset_graph)
    ):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
