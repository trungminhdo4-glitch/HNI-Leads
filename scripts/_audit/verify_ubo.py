#!/usr/bin/env python3
"""verify_ubo.py — Zeigt UBO-Daten pro Firma (falls Transparenzregister gelaufen)."""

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
    total = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]

    ubo_table_exists = False
    try:
        conn.execute("SELECT COUNT(*) FROM ubo")
        ubo_table_exists = True
    except sqlite3.OperationalError:
        pass

    print(f"{'UBO STATUS':-^50}")
    print(f"  Total companies:      {total}")
    print(
        f"  ubo table:            {'EXISTS' if ubo_table_exists else 'NOT YET (use --include-ubo)'}"
    )
    print()

    if ubo_table_exists:
        ubo_count = conn.execute("SELECT COUNT(*) FROM ubo").fetchone()[0]
        print(f"  Total UBO records:    {ubo_count}")
        if ubo_count > 0:
            rows = conn.execute(
                "SELECT company_name, ubo_name, ubo_share, ubo_residence_city FROM ubo LIMIT 5"
            ).fetchall()
            for r in rows:
                print(
                    f"    {r[0][:25]:25s} UBO={r[1][:25]:25s} share={r[2]} city={r[3]}"
                )

    natural = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE is_natural_person = 1"
    ).fetchone()[0]
    asset = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE asset_holding_company = 1"
    ).fetchone()[0]
    print(f"  Natural persons:      {natural}")
    print(f"  Asset holding cos:    {asset}")

    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
