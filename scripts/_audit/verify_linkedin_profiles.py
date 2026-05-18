"""verify_linkedin_profiles.py — Prueft LinkedIn-Dork-Ergebnisse.

Usage:
    python scripts/_audit/verify_linkedin_profiles.py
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
        total = conn.execute("SELECT COUNT(*) FROM linkedin_profiles").fetchone()[0]
    except sqlite3.OperationalError:
        print("  [FAIL] Tabelle 'linkedin_profiles' existiert nicht.")
        conn.close()
        return 1

    print(f"  [OK] Tabelle 'linkedin_profiles' existiert.")
    print(f"  Profile gesamt: {total}")

    if total > 0:
        companies = conn.execute(
            "SELECT company_name, COUNT(*) as cnt FROM linkedin_profiles GROUP BY company_name LIMIT 5"
        ).fetchall()
        print("\n  LinkedIn Profile:")
        for r in companies:
            print(f"    {r[0][:45]:45s} -> {r[1]} Profile")

        samples = conn.execute(
            "SELECT gf_name, profil_url, position FROM linkedin_profiles LIMIT 10"
        ).fetchall()
        print("\n  Sample Profiles:")
        for r in samples:
            print(f"    {r[0][:25]:25s} | {r[1][:50]:50s} | {r[2] or '-'}")
    else:
        print("\n  Keine LinkedIn-Profile gefunden.")

    conn.close()

    if total >= 10:
        print("\n  [PASS] >= 10 Profile.")
    elif total > 0:
        print("\n  [WARN] < 10 Profile.")
    else:
        print("\n  [INFO] 0 Profile — Starte Pipeline mit --include-linkedin.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
