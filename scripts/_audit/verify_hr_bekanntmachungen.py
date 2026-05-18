"""verify_hr_bekanntmachungen.py — Prueft Gesellschafter-Daten aus HR-Bekanntmachungen.

Usage:
    python scripts/_audit/verify_hr_bekanntmachungen.py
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

    try:
        total = conn.execute("SELECT COUNT(*) FROM gesellschafter").fetchone()[0]
    except sqlite3.OperationalError:
        print("  [FAIL] Tabelle 'gesellschafter' existiert nicht im Schema.")
        conn.close()
        return 1

    print(f"  [OK] Tabelle 'gesellschafter' existiert.")
    print(f"  Gesellschafter gesamt: {total}")

    if total > 0:
        companies = conn.execute(
            "SELECT company_name, COUNT(*) as cnt FROM gesellschafter GROUP BY company_name ORDER BY cnt DESC LIMIT 5"
        ).fetchall()
        print("\n  Top Firmen mit Gesellschaftern:")
        for r in companies:
            print(f"    {r[0][:45]:45s} -> {r[1]} Gesellschafter")

        samples = conn.execute(
            "SELECT company_name, name, anteil FROM gesellschafter LIMIT 10"
        ).fetchall()
        print("\n  Sample Gesellschafter:")
        for r in samples:
            print(f"    {r[0][:35]:35s} | {r[1][:25]:25s} | anteil={r[2] or '-'}")
    else:
        print("\n  Keine Gesellschafter gefunden.")

    conn.close()

    if total >= 5:
        print("\n  [PASS] >= 5 Gesellschafter gefunden.")
    elif total > 0:
        print("\n  [WARN] < 5 Gesellschafter gefunden.")
    else:
        print(
            "\n  [INFO] 0 Gesellschafter — Starte Pipeline mit --include-hr-bekanntmachungen."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
