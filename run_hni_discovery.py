from __future__ import annotations

import warnings

warnings.warn(
    "This pipeline version is deprecated. Use run_discovery_v3.py instead.",
    DeprecationWarning,
    stacklevel=1,
)

import argparse
import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from legal_osint_tracker.crawlers.bundesanzeiger import run as bundesanzeiger_run
from legal_osint_tracker.models.entities import AnnouncementRecord, CompanyRecord
from legal_osint_tracker.pipelines.liquidity_scorer import LiquidityScorer

logger = logging.getLogger(__name__)

DB_PATH = Path("buyer_leads.db")

_EXTRA_BUYER_LEADS_COLUMNS: tuple[tuple[str, str], ...] = (
    ("website", "TEXT"),
    ("telefon", "TEXT"),
    ("email", "TEXT"),
    ("unternehmensgegenstand", "TEXT"),
    ("stammkapital_eur", "REAL"),
)


def _migrate_buyer_leads_columns(conn: sqlite3.Connection) -> None:
    existing = {row[1] for row in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()}
    for col, sql_type in _EXTRA_BUYER_LEADS_COLUMNS:
        if col in existing:
            continue
        conn.execute(f"ALTER TABLE buyer_leads ADD COLUMN {col} {sql_type}")


def ensure_schema(db_path: Path) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS buyer_leads (
                register_nr TEXT PRIMARY KEY,
                firmenname TEXT NOT NULL,
                geschaeftsfuehrer TEXT,
                rechtsform TEXT,
                sitz TEXT,
                registergericht TEXT,
                liquidity_score REAL NOT NULL,
                liquidity_score_json TEXT NOT NULL,
                quelle_url TEXT,
                entdeckt_am TEXT NOT NULL,
                zuletzt_aktualisiert TEXT NOT NULL,
                website TEXT,
                telefon TEXT,
                email TEXT,
                unternehmensgegenstand TEXT,
                stammkapital_eur REAL
            )
            """
        )
        _migrate_buyer_leads_columns(conn)
        conn.commit()


def _score_record(
    scorer: LiquidityScorer,
    company: CompanyRecord,
    announcements: list[AnnouncementRecord],
) -> tuple[float, str]:
    score = scorer.score(company, announcements)
    payload = {
        "kapitalerhoehung_detected": score.komponenten.kapitalerhoehung_detected,
        "kapitalerhoehung_summe": score.komponenten.kapitalerhoehung_summe,
        "gesellschafterwechsel_detected": score.komponenten.gesellschafterwechsel_detected,
        "anzahl_meldungen_12m": score.komponenten.anzahl_meldungen_12m,
        "letzte_aktivitaet": score.letzte_aktivitaet.isoformat() if score.letzte_aktivitaet else None,
    }
    return score.score, json.dumps(payload, ensure_ascii=True)


def upsert_buyer_leads(
    db_path: Path,
    companies: Iterable[CompanyRecord],
    *,
    min_score: float,
    dry_run: bool,
) -> int:
    scorer = LiquidityScorer()
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    rows: list[
        tuple[
            str,
            str,
            str | None,
            str,
            str,
            str,
            float,
            str,
            str,
            str,
            str,
            str | None,
            str | None,
            str | None,
            str | None,
            float | None,
        ]
    ] = []

    for company in companies:
        score_value, score_json = _score_record(scorer, company, [])
        if score_value < min_score:
            continue
        rows.append(
            (
                company.register_nr,
                company.firmenname,
                company.geschaeftsfuehrer,
                company.rechtsform,
                company.sitz,
                company.registergericht,
                score_value,
                score_json,
                company.quelle_url,
                now_iso,
                now_iso,
                company.website,
                company.telefon,
                company.email,
                company.unternehmensgegenstand,
                company.stammkapital_eur,
            )
        )

    if dry_run:
        logger.info("Dry-run: %d Leads würden gespeichert.", len(rows))
        return len(rows)

    with sqlite3.connect(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO buyer_leads (
                register_nr,
                firmenname,
                geschaeftsfuehrer,
                rechtsform,
                sitz,
                registergericht,
                liquidity_score,
                liquidity_score_json,
                quelle_url,
                entdeckt_am,
                zuletzt_aktualisiert,
                website,
                telefon,
                email,
                unternehmensgegenstand,
                stammkapital_eur
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(register_nr) DO UPDATE SET
                firmenname=excluded.firmenname,
                geschaeftsfuehrer=COALESCE(excluded.geschaeftsfuehrer, buyer_leads.geschaeftsfuehrer),
                rechtsform=excluded.rechtsform,
                sitz=excluded.sitz,
                registergericht=excluded.registergericht,
                liquidity_score=excluded.liquidity_score,
                liquidity_score_json=excluded.liquidity_score_json,
                quelle_url=excluded.quelle_url,
                zuletzt_aktualisiert=excluded.zuletzt_aktualisiert,
                website=COALESCE(excluded.website, buyer_leads.website),
                telefon=COALESCE(excluded.telefon, buyer_leads.telefon),
                email=COALESCE(excluded.email, buyer_leads.email),
                unternehmensgegenstand=COALESCE(excluded.unternehmensgegenstand, buyer_leads.unternehmensgegenstand),
                stammkapital_eur=COALESCE(excluded.stammkapital_eur, buyer_leads.stammkapital_eur)
            """,
            rows,
        )
        conn.commit()
    logger.info("Neue/aktualisierte Leads in SQLite: %d", len(rows))
    return len(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="HNI Discovery nach buyer_leads.db")
    parser.add_argument("--max-pages", type=int, default=1)
    parser.add_argument("--min-score", type=float, default=0.3)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--kategorien", nargs="*", default=[])
    return parser.parse_args()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = parse_args()
    ensure_schema(DB_PATH)
    if args.kategorien:
        logger.info("Hinweis: --kategorien ist aktuell ein no-op mit BA-Run-Wrapper.")
    companies = bundesanzeiger_run(max_pages=args.max_pages)
    logger.info("BA-Crawl lieferte %d Firmen.", len(companies))
    count = upsert_buyer_leads(
        DB_PATH,
        companies,
        min_score=args.min_score,
        dry_run=args.dry_run,
    )
    logger.info("Fertig. Persistierte Leads=%d", count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
