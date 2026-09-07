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
        have = {
            row[1] for row in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()
        }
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
            ("ansprechpartner_hash", "TEXT"),
            ("data_source", "TEXT"),
            ("impressum_url", "TEXT"),
            ("northdata_shareholders", "TEXT"),
            ("lobby_interests", "TEXT"),
            ("baukultur_involved", "INTEGER"),
            ("risk_score", "REAL"),
            ("last_news_check", "TEXT"),
            ("is_natural_person", "INTEGER"),
            ("asset_holding_company", "INTEGER"),
            ("luxury_buyer_signal", "INTEGER"),
            ("hni_trust_score", "INTEGER"),
            ("discovered_emails", "TEXT"),
            ("document_authors", "TEXT"),
            ("score_components_json", "TEXT"),
            ("evidence_ids_json", "TEXT"),
            ("contradicting_evidence_json", "TEXT"),
            ("missing_evidence_json", "TEXT"),
        ):
            if col in have:
                continue
            conn.execute(f"ALTER TABLE buyer_leads ADD COLUMN {col} {sql_t}")
        create_indexes(conn)
        conn.commit()


def create_indexes(conn: sqlite3.Connection) -> None:
    """Performance-Indexe fuer buyer_leads (Virgin Error 4)."""
    indexes = (
        "CREATE INDEX IF NOT EXISTS idx_telefon ON buyer_leads(telefon)",
        "CREATE INDEX IF NOT EXISTS idx_register_nr ON buyer_leads(register_nr)",
        "CREATE INDEX IF NOT EXISTS idx_firmenname ON buyer_leads(firmenname)",
        "CREATE INDEX IF NOT EXISTS idx_olf_tier ON buyer_leads(olf_tier)",
    )
    for stmt in indexes:
        conn.execute(stmt)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS ubo (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_name TEXT,
            register_nr TEXT,
            ubo_name TEXT NOT NULL,
            ubo_share TEXT,
            ubo_residence_city TEXT,
            ubo_nationality TEXT,
            source_url TEXT,
            found_at TEXT
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ubo_register_nr ON ubo(register_nr)")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS gesellschafter (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_name TEXT NOT NULL,
            register_nr TEXT,
            name TEXT NOT NULL,
            anteil TEXT,
            einlage TEXT,
            quelle_url TEXT,
            gefunden_am TEXT
        )"""
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ges_register_nr ON gesellschafter(register_nr)"
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS linkedin_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_name TEXT NOT NULL,
            register_nr TEXT,
            gf_name TEXT,
            profil_url TEXT NOT NULL,
            position TEXT,
            found_at TEXT
        )"""
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_li_register_nr ON linkedin_profiles(register_nr)"
    )
