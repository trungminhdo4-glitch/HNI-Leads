#!/usr/bin/env python3
"""verify_schema.py — Prüft ob alle erwarteten Spalten in buyer_leads existieren."""

from pathlib import Path
import sqlite3

DB = Path(__file__).resolve().parent.parent.parent / "buyer_leads.db"

EXPECTED = [
    "register_nr",
    "firmenname",
    "geschaeftsfuehrer",
    "rechtsform",
    "sitz",
    "registergericht",
    "liquidity_score",
    "liquidity_score_json",
    "quelle_url",
    "entdeckt_am",
    "zuletzt_aktualisiert",
    "website",
    "telefon",
    "email",
    "unternehmensgegenstand",
    "stammkapital_eur",
    "ansprechpartner",
    "ansprechpartner_hash",
    "luxury_score",
    "luxury_signals",
    "confidence",
    "entity_type",
    "insolvenz_flag",
    "olf_tier",
    "ba_intent_score",
    "exit_value_eur",
    "exit_event",
    "company_affiliation",
    "role",
    "hinweis",
    "entity_subtype",
    "data_source",
    "impressum_url",
    "northdata_shareholders",
    "lobby_interests",
    "baukultur_involved",
    "risk_score",
    "last_news_check",
]


def main():
    conn = sqlite3.connect(str(DB))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()}
    conn.close()

    ok = 0
    missing = 0
    print(f"{'SCHEMA CHECK':-^60}")
    print(f"DB: {DB}")
    print()
    for c in EXPECTED:
        if c in cols:
            ok += 1
            print(f"  [OK]  {c}")
        else:
            missing += 1
            print(f"  [MISS] {c}")
    print()
    print(f"Result: {ok}/{len(EXPECTED)} OK, {missing} MISSING")
    print(f"Total columns in DB: {len(cols)}")
    return 0 if missing == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
