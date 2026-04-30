"""SQLite-Hilfen für ``buyer_leads.db`` (ohne Änderungen an ``run_hni_discovery.py``)."""

from __future__ import annotations

import sqlite3
from pathlib import Path


def ensure_insolvenz_leads_table(db_path: Path | str) -> None:
    """Legt ``insolvenz_leads`` an (idempotent)."""
    p = Path(db_path)
    with sqlite3.connect(p) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS insolvenz_leads (
                firmenname           TEXT NOT NULL,
                datum                TEXT NOT NULL,
                insolvenzgericht     TEXT,
                verfahrensart        TEXT,
                insolvenzverwalter   TEXT,
                insolvenzverwalter_kontakt TEXT,
                register_nr          TEXT,
                registergericht      TEXT,
                quelle_url           TEXT,
                entdeckt_am          TEXT,
                PRIMARY KEY (firmenname, datum)
            )
            """
        )
        conn.commit()


def ensure_buyer_leads_hni_profile_columns(db_path: Path | str) -> None:
    """Additive Spalten für HNI-Profile in ``buyer_leads`` (idempotent, ALTER TABLE)."""
    p = Path(db_path)
    with sqlite3.connect(p) as conn:
        have = {row[1] for row in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()}
        for col, sql_t in (
            ("luxury_score", "REAL"),
            ("luxury_signals", "TEXT"),
            ("confidence", "REAL"),
            ("entity_type", "TEXT"),
            ("insolvenz_flag", "INTEGER"),
            ("olf_tier", "TEXT"),
            ("ba_intent_score", "REAL"),
            ("exit_value_eur", "REAL"),
            ("exit_event", "TEXT"),
            ("company_affiliation", "TEXT"),
            ("role", "TEXT"),
            ("hinweis", "TEXT"),
            ("entity_subtype", "TEXT"),
        ):
            if col in have:
                continue
            conn.execute(f"ALTER TABLE buyer_leads ADD COLUMN {col} {sql_t}")
        conn.commit()
