#!/usr/bin/env python3
"""verify_risk_score.py — Zeigt Leads mit risk_score, letzte Aktualisierung."""

from pathlib import Path
import sqlite3

DB = Path(__file__).resolve().parent.parent.parent / "buyer_leads.db"


def main():
    conn = sqlite3.connect(str(DB))
    total = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
    with_risk = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE risk_score IS NOT NULL AND risk_score > 0"
    ).fetchone()[0]
    null_risk = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE risk_score IS NULL OR risk_score = 0"
    ).fetchone()[0]

    print(f"{'RISK_SCORE STATUS':-^60}")
    print(f"DB: {DB}")
    print()
    print(f"  Total leads:               {total}")
    print(f"  With risk_score > 0:       {with_risk}")
    print(f"  Without risk_score (0/NULL): {null_risk}")
    print()

    if with_risk > 0:
        print(f"  Top 5 riskiest:")
        rows = conn.execute(
            "SELECT firmenname, risk_score, last_news_check FROM buyer_leads "
            "WHERE risk_score > 0 ORDER BY risk_score DESC LIMIT 5"
        ).fetchall()
        for r in rows:
            print(
                f"    {r[0][:40]:40s} risk={r[1]:.2f}  last_checked={r[2] or 'never'}"
            )
    else:
        print("  HINWEIS: Keine Leads mit risk_score > 0.")
        print(
            "  Pipeline mit --include-negative-news starten, um Risikodaten zu sammeln."
        )

    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
