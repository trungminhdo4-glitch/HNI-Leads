#!/usr/bin/env python3
"""verify_graph_fallback.py — Testet Graph-Fallback auf SQLite mit einer Beispiel-Firma."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from legal_osint_tracker.pipelines.company_graph import CompanyGraph
import sqlite3

DB = Path(__file__).resolve().parent.parent.parent / "buyer_leads.db"


def main():
    print(f"{'GRAPH FALLBACK TEST':-^60}")
    print(f"DB: {DB}")
    print()

    conn = sqlite3.connect(str(DB))
    row = conn.execute(
        "SELECT register_nr, firmenname, geschaeftsfuehrer FROM buyer_leads "
        "WHERE geschaeftsfuehrer IS NOT NULL AND geschaeftsfuehrer != '' LIMIT 1"
    ).fetchone()

    if not row:
        print("  WARN: Kein Lead mit GF in DB — Fallback kann nicht getestet werden.")
        conn.close()
        return 0

    reg, name, gf = row
    print(f"  Test-Firma: {name} ({reg})")
    print(f"  GF: {gf[:60]}")
    print()

    class FakeConn:
        def run(self, q, p):
            raise RuntimeError("Kuzu not available (simulated)")

        def execute_write(self, q, p):
            pass

    graph = CompanyGraph(FakeConn())
    connected = graph._sqlite_connected_fallback(reg)

    print(f"  Connected companies via GF (SQLite fallback): {len(connected)}")
    for c in connected[:5]:
        print(
            f"    {c.get('firmenname', '?')[:40]:40s} reg={c.get('register_nr', '?')}"
        )
    print()
    print(f"  Fallback functional: {'YES' if connected else 'PARTIAL (no matches)'}")

    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
