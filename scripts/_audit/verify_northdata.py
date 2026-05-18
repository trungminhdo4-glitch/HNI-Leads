"""verify_northdata.py — NorthData Shareholder-Daten in buyer_leads pruefen.

Usage:
    python scripts/_audit/verify_northdata.py
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

DB = Path(__file__).resolve().parent.parent.parent / "buyer_leads.db"


def main() -> int:
    if not DB.exists():
        print(f"SKIP: {DB} existiert nicht.")
        return 1

    conn = sqlite3.connect(str(DB))
    conn.row_factory = sqlite3.Row

    total = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE northdata_shareholders IS NOT NULL AND northdata_shareholders != ''"
    ).fetchone()[0]

    print(f"  Leads mit NorthData-Daten: {total}")

    if total > 0:
        samples = conn.execute(
            "SELECT firmenname, northdata_shareholders FROM buyer_leads WHERE northdata_shareholders != '' LIMIT 5"
        ).fetchall()
        for r in samples:
            try:
                data = json.loads(r[1]) if isinstance(r[1], str) else r[1]
                sh_count = len(data.get("shareholders", []))
                net_count = len(data.get("related_companies", []))
                print(
                    f"    {r[0][:40]:40s} | {sh_count} shareholders, {net_count} related"
                )
            except Exception:
                print(f"    {r[0][:40]:40s} | (parse error)")
    else:
        print("\n  Keine NorthData-Daten gefunden.")

    conn.close()

    if total >= 5:
        print("\n  [PASS] >= 5 Leads mit NorthData-Daten.")
    elif total > 0:
        print("\n  [WARN] < 5 Leads mit NorthData-Daten.")
    else:
        print("\n  [INFO] 0 Daten — Starte Pipeline mit --include-northdata.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
