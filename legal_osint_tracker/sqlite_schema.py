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
