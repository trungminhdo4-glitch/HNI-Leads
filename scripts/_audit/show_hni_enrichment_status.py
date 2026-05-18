#!/usr/bin/env python3
"""show_hni_enrichment_status.py — Gesamtuebersicht: Leads mit Telefon, Email, risk_score, Graph-Signal."""

import sqlite3
from pathlib import Path

DB = Path(__file__).resolve().parent.parent.parent / "buyer_leads.db"


def main():
    conn = sqlite3.connect(str(DB))
    total = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
    with_tel = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE telefon IS NOT NULL AND telefon != '' AND telefon != 'UNRESOLVED'"
    ).fetchone()[0]
    with_email = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE email IS NOT NULL AND email != ''"
    ).fetchone()[0]
    with_risk = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE risk_score IS NOT NULL AND risk_score > 0"
    ).fetchone()[0]
    with_luxury = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE luxury_score IS NOT NULL AND luxury_score > 0"
    ).fetchone()[0]
    with_olf = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE olf_tier IS NOT NULL AND olf_tier != ''"
    ).fetchone()[0]
    hot = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE olf_tier = 'HOT'"
    ).fetchone()[0]
    warm = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE olf_tier = 'WARM'"
    ).fetchone()[0]
    pool = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE olf_tier = 'POOL'"
    ).fetchone()[0]
    with_gf = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE geschaeftsfuehrer IS NOT NULL AND geschaeftsfuehrer != ''"
    ).fetchone()[0]

    print(f"{'HNI ENRICHMENT STATUS':-^60}")
    print()
    print(f"  Total leads:              {total}")
    print(
        f"  With telephone:           {with_tel} ({with_tel * 100 // total if total else 0}%)"
    )
    print(
        f"  With email:               {with_email} ({with_email * 100 // total if total else 0}%)"
    )
    print(f"  With risk_score:          {with_risk}")
    print(f"  With luxury_score:        {with_luxury}")
    print(f"  With OLF tier:            {with_olf}")
    print(f"    HOT:    {hot}")
    print(f"    WARM:   {warm}")
    print(f"    POOL:   {pool}")
    print(f"  With GF (Graph-ready):    {with_gf}")
    print()

    from datetime import datetime

    last = conn.execute("SELECT MAX(zuletzt_aktualisiert) FROM buyer_leads").fetchone()[
        0
    ]
    print(f"  Last pipeline update:     {last or 'never'}")

    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
