#!/usr/bin/env python3
"""verify_hni_trust.py — Min/Max/Verteilung des HNI Trust Scores."""

import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DB = PROJECT_ROOT / "buyer_leads.db"


def main() -> int:
    if not DB.exists():
        print("FAIL: DB not found")
        return 1

    conn = sqlite3.connect(str(DB))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()}

    if "hni_trust_score" not in cols:
        print("FAIL: hni_trust_score column missing")
        conn.close()
        return 1

    total = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
    with_trust = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE hni_trust_score IS NOT NULL"
    ).fetchone()[0]
    min_t = (
        conn.execute(
            "SELECT MIN(hni_trust_score) FROM buyer_leads WHERE hni_trust_score IS NOT NULL"
        ).fetchone()[0]
        or 0
    )
    max_t = (
        conn.execute(
            "SELECT MAX(hni_trust_score) FROM buyer_leads WHERE hni_trust_score IS NOT NULL"
        ).fetchone()[0]
        or 0
    )
    avg_t = (
        conn.execute(
            "SELECT AVG(hni_trust_score) FROM buyer_leads WHERE hni_trust_score IS NOT NULL"
        ).fetchone()[0]
        or 0
    )

    buckets: dict[str, int] = {
        "0-10": 0,
        "11-25": 0,
        "26-50": 0,
        "51-75": 0,
        "76-100": 0,
    }
    for row in conn.execute(
        "SELECT hni_trust_score FROM buyer_leads WHERE hni_trust_score IS NOT NULL"
    ).fetchall():
        s = row[0] or 0
        if s <= 10:
            buckets["0-10"] += 1
        elif s <= 25:
            buckets["11-25"] += 1
        elif s <= 50:
            buckets["26-50"] += 1
        elif s <= 75:
            buckets["51-75"] += 1
        else:
            buckets["76-100"] += 1

    print(f"{'HNI TRUST SCORE AUDIT':-^50}")
    print(f"  Column:       OK")
    print(f"  Total leads:  {total}")
    print(f"  With score:   {with_trust}")
    print(f"  Min: {min_t}  Max: {max_t}  Avg: {avg_t:.0f}")
    print()
    print("  Distribution:")
    for b, c in buckets.items():
        bar = "#" * max(1, c) if c else "-"
        print(f"    {b:>7}: {c:3d} {bar}")

    sample = conn.execute(
        "SELECT firmenname, liquidity_score, luxury_score, asset_holding_company, "
        "is_natural_person, hni_trust_score FROM buyer_leads "
        "WHERE hni_trust_score IS NOT NULL ORDER BY hni_trust_score DESC LIMIT 5"
    ).fetchall()
    if sample:
        print("\n  Top 5 Trust Scores:")
        for r in sample:
            print(
                f"    {r[0][:35]:35s} trust={r[5]:3d} liq={r[1]:.2f} lux={r[2]:.2f} asset={r[3]} nat={r[4]}"
            )

    conn.close()
    print(
        f"\n  Plausibility: {'PLAUSIBLE' if max_t <= 100 and min_t >= 0 else 'SUSPECT'}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
