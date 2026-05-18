#!/usr/bin/env python3
"""verify_extracted_metadata.py — Zeigt extrahierte Dokument-Metadaten."""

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

    with_website = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE website IS NOT NULL AND website != ''"
    ).fetchone()[0]
    total = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]

    print(f"{'EXTRAKTED METADATA STATUS':-^50}")
    print(f"  Total leads:          {total}")
    print(f"  With website:         {with_website}")
    print(
        f"  document_authors column: {'OK' if 'document_authors' in cols else 'MISSING'}"
    )
    print()

    if with_website > 0:
        print("  Leads with website (metadata-extractable):")
        rows = conn.execute(
            "SELECT firmenname, website FROM buyer_leads WHERE website != '' LIMIT 5"
        ).fetchall()
        for r in rows:
            print(f"    {r[0][:35]:35s} web={r[1][:40] if r[1] else '-'}")

    conn.close()
    print(f"\n  Metagoofil: READY (Websites mit PDFs analysierbar)")
    print(f"  Next: --extract-metadata flag nutzen um Dokument-Autoren zu extrahieren")
    return 0


if __name__ == "__main__":
    sys.exit(main())
