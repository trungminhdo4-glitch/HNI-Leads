#!/usr/bin/env python3
"""verify_natural_persons.py — Zeigt natuerliche Personen + Asset Holding Companies."""

import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
DB = PROJECT_ROOT / "buyer_leads.db"


def main() -> int:
    if not DB.exists():
        print("FAIL: DB not found")
        return 1

    conn = sqlite3.connect(str(DB))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()}

    natural = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE is_natural_person = 1"
    ).fetchone()[0]
    asset = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE asset_holding_company = 1"
    ).fetchone()[0]
    luxury = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE luxury_buyer_signal = 1"
    ).fetchone()[0]

    print(f"{'NATURAL PERSONS + ASSET HOLDINGS':-^55}")
    print(
        f"  is_natural_person:      {'OK' if 'is_natural_person' in cols else 'MISSING'}"
    )
    print(
        f"  asset_holding_company:  {'OK' if 'asset_holding_company' in cols else 'MISSING'}"
    )
    print(
        f"  luxury_buyer_signal:    {'OK' if 'luxury_buyer_signal' in cols else 'MISSING'}"
    )
    print()
    print(f"  Natural persons:        {natural}")
    print(f"  Asset holding cos:      {asset}")
    print(f"  Luxury buyer signals:   {luxury}")
    print()

    if natural > 0:
        rows = conn.execute(
            "SELECT firmenname, rechtsform FROM buyer_leads WHERE is_natural_person = 1 LIMIT 5"
        ).fetchall()
        print("  Sample natural persons:")
        for r in rows:
            print(f"    {r[0][:40]:40s} {r[1] or '(keine Rechtsform)'}")

    if asset > 0:
        rows = conn.execute(
            "SELECT firmenname FROM buyer_leads WHERE asset_holding_company = 1 LIMIT 5"
        ).fetchall()
        print("  Sample asset holdings:")
        for r in rows:
            print(f"    {r[0]}")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
