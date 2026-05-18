"""verify_email_harvest_persist.py — Prueft ob EmailHarvester-Ergebnisse + Metagoofil-Metadaten in der DB persistiert wurden.

Usage:
    python scripts/_audit/verify_email_harvest_persist.py
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

DB = Path(__file__).resolve().parent.parent.parent / "buyer_leads.db"


def main() -> int:
    if not DB.exists():
        print(f"SKIP: {DB} existiert nicht.")
        return 1

    conn = sqlite3.connect(str(DB))
    conn.row_factory = sqlite3.Row

    cols = [c[1] for c in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()]
    schema_ok = True

    for col in ("discovered_emails", "document_authors"):
        if col in cols:
            print(f"  [OK] Spalte '{col}' existiert in buyer_leads.")
        else:
            print(f"  [FAIL] Spalte '{col}' FEHLT in buyer_leads.")
            schema_ok = False

    with_emails = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE discovered_emails IS NOT NULL AND discovered_emails != ''"
    ).fetchone()[0]
    with_authors = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE document_authors IS NOT NULL AND document_authors != ''"
    ).fetchone()[0]

    print(f"\n  Leads mit discovered_emails: {with_emails}")
    print(f"  Leads mit document_authors: {with_authors}")

    if with_emails > 0:
        samples = conn.execute(
            "SELECT firmenname, discovered_emails FROM buyer_leads WHERE discovered_emails != '' LIMIT 3"
        ).fetchall()
        for r in samples:
            print(f"    {r[0][:40]:40s} -> {r[1][:80]}")

    if with_authors > 0:
        samples = conn.execute(
            "SELECT firmenname, document_authors FROM buyer_leads WHERE document_authors != '' LIMIT 3"
        ).fetchall()
        for r in samples:
            print(f"    {r[0][:40]:40s} -> {r[1][:80]}")

    conn.close()

    col_count = len([c for c in ("discovered_emails", "document_authors") if c in cols])
    print(f"\n  Schema: {col_count}/2 Spalten vorhanden.")
    print(f"  Daten:  {with_emails} Emails, {with_authors} Autoren.")

    success = schema_ok
    if success:
        print("  [PASS] Schema korrekt.")
    else:
        print("  [FAIL] Schema-Problem.")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
