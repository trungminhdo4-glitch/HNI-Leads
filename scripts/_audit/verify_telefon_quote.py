"""verify_telefon_quote.py — Telefon-Quote vor/nach Fallback-Einfuehrung.

Usage:
    python scripts/_audit/verify_telefon_quote.py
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

    total = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
    with_phone = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE telefon IS NOT NULL AND telefon != '' AND telefon != 'UNRESOLVED'"
    ).fetchone()[0]
    without_phone = total - with_phone

    print(f"Total Leads: {total}")
    print(f"Mit Telefon:   {with_phone} ({with_phone * 100 // total if total else 0}%)")
    print(f"Ohne Telefon:  {without_phone}")

    if with_phone > 0:
        print("\nSample Telefone:")
        samples = conn.execute(
            "SELECT firmenname, telefon FROM buyer_leads WHERE telefon IS NOT NULL AND telefon != '' AND telefon != 'UNRESOLVED' LIMIT 10"
        ).fetchall()
        for r in samples:
            print(f"  {r[0][:40]:40s} -> {r[1]}")

    conn.close()

    if with_phone >= 10:
        print("\n  [PASS] Telefon-Quote >= 10")
    elif with_phone >= 5:
        print("\n  [WARN] Telefon-Quote < 10 aber >= 5")
    else:
        print("\n  [FAIL] Telefon-Quote < 5")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
