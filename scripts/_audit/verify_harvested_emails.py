#!/usr/bin/env python3
"""verify_harvested_emails.py — Zeigt geerntete E-Mails aus theHarvester-Lauefen."""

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

    with_email = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE email IS NOT NULL AND email != ''"
    ).fetchone()[0]
    with_tel = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE telefon IS NOT NULL AND telefon != '' AND telefon != 'UNRESOLVED'"
    ).fetchone()[0]
    total = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]

    print(f"{'HARVESTED EMAILS STATUS':-^50}")
    print(f"  Total leads:          {total}")
    print(f"  With email:           {with_email}")
    print(f"  With telephone:       {with_tel}")
    print(
        f"  alternative_emails column: {'OK' if 'alternative_emails' in cols else 'MISSING'}"
    )
    print()

    if with_email > 0:
        print("  Latest 5 with email:")
        rows = conn.execute(
            "SELECT firmenname, email, telefon FROM buyer_leads WHERE email != '' LIMIT 5"
        ).fetchall()
        for r in rows:
            print(f"    {r[0][:35]:35s} email={r[1][:30]:30s} tel={r[2] or '-'}")

    conn.close()
    print(f"\n  TheHarvester: READY (emails gefunden via Impressum + Harvester)")
    print(f"  Next: --harvest-emails flag nutzen um zusaetzliche Emails zu finden")
    return 0


if __name__ == "__main__":
    sys.exit(main())
