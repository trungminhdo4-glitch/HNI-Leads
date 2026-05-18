#!/usr/bin/env python3
"""verify_risk_score_e2e.py — Brute-Force: risk_score schreiben + zurücklesen."""

import sqlite3
import sys
from pathlib import Path
from datetime import datetime, timezone

DB_PATH = Path(__file__).resolve().parent.parent.parent / "buyer_leads.db"


def main() -> int:
    if not DB_PATH.exists():
        print("FAIL: DB nicht gefunden")
        return 1

    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.execute(
        "SELECT register_nr, firmenname FROM buyer_leads WHERE register_nr IS NOT NULL LIMIT 1"
    )
    row = cur.fetchone()
    if not row:
        print("FAIL: Keine Firma mit register_nr in DB")
        conn.close()
        return 1

    reg_nr, name = row
    print(f"Testfirma: {name} ({reg_nr})")

    before = conn.execute(
        "SELECT risk_score, last_news_check FROM buyer_leads WHERE register_nr = ?",
        (reg_nr,),
    ).fetchone()
    print(f"  Vorher:  risk_score={before[0]}, last_news_check={before[1]}")

    now_iso = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "UPDATE buyer_leads SET risk_score = ?, last_news_check = ? WHERE register_nr = ?",
        (0.75, now_iso, reg_nr),
    )
    conn.commit()

    after = conn.execute(
        "SELECT risk_score, last_news_check FROM buyer_leads WHERE register_nr = ?",
        (reg_nr,),
    ).fetchone()
    print(f"  Nachher: risk_score={after[0]}, last_news_check={after[1]}")
    conn.close()

    if after[0] == 0.75 and after[1] == now_iso:
        print("RESULT: PASS — risk_score gespeichert + zurückgelesen")
        return 0
    else:
        print("RESULT: FAIL — risk_score nicht korrekt persistiert")
        return 1


if __name__ == "__main__":
    sys.exit(main())
