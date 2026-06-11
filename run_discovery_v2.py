"""
Discovery v2: Handelsregister → Bundesanzeiger → LiquidityScore → optional Impressum → SQLite.

Nutzt dieselbe buyer_leads-Schema-Logik wie ``run_hni_discovery`` (ensure_schema).
"""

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

from legal_osint_tracker.models.entities import (
    AnnouncementRecord,
    CompanyRecord,
    InsolvenzLead,
    LiquidityScore,
)
from legal_osint_tracker.pipelines.liquidity_scorer import LiquidityScorer
from legal_osint_tracker.sqlite_schema import ensure_insolvenz_leads_table
from legal_osint_tracker.sources.bundesanzeiger_client import BundesanzeigerClient
from legal_osint_tracker.sources.handelsregister_client import HandelsregisterClient
from legal_osint_tracker.sources.impressum_scraper import ImpressumScraper

logger = logging.getLogger(__name__)

DB_PATH = Path("buyer_leads.db")


def _migrate_discovery_v2_columns(conn: sqlite3.Connection) -> None:
    existing = {row[1] for row in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()}
    if "ansprechpartner" not in existing:
        conn.execute("ALTER TABLE buyer_leads ADD COLUMN ansprechpartner TEXT")


def ensure_discovery_v2_schema(db_path: Path) -> None:
    from run_hni_discovery import ensure_schema

    ensure_schema(db_path)
    with sqlite3.connect(db_path) as conn:
        _migrate_discovery_v2_columns(conn)
        conn.commit()


def _score_to_json(score: LiquidityScore) -> str:
    payload = {
        "kapitalerhoehung_detected": score.komponenten.kapitalerhoehung_detected,
        "kapitalerhoehung_summe": score.komponenten.kapitalerhoehung_summe,
        "gesellschafterwechsel_detected": score.komponenten.gesellschafterwechsel_detected,
        "anzahl_meldungen_12m": score.komponenten.anzahl_meldungen_12m,
        "letzte_aktivitaet": score.letzte_aktivitaet.isoformat() if score.letzte_aktivitaet else None,
    }
    return json.dumps(payload, ensure_ascii=True)


def log_score_breakdown(
    company: CompanyRecord,
    announcements: list[AnnouncementRecord],
    score: LiquidityScore,
) -> None:
    logger.info(
        "Score %s | register=%s | liquidity=%.4f | BA Meldungen (API)=%d | BA (12m)=%d | "
        "Kapitalerhöhung=%s | Gesellschafterwechsel=%s",
        (company.firmenname or "")[:120],
        company.register_nr,
        score.score,
        len(announcements),
        score.komponenten.anzahl_meldungen_12m,
        score.komponenten.kapitalerhoehung_detected,
        score.komponenten.gesellschafterwechsel_detected,
    )


def upsert_buyer_leads_scored(
    db_path: Path,
    rows: Iterable[
        tuple[
            CompanyRecord,
            float,
            str,
        ]
    ],
    *,
    dry_run: bool,
) -> int:
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    sql_rows: list[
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
            str | None,
        ]
    ] = []

    for company, score_value, score_json in rows:
        sql_rows.append(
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
                company.ansprechpartner,
            )
        )

    if dry_run:
        logger.info("Dry-run: %d HR-Leads würden in buyer_leads geschrieben.", len(sql_rows))
        return len(sql_rows)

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
                stammkapital_eur,
                ansprechpartner
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                stammkapital_eur=COALESCE(excluded.stammkapital_eur, buyer_leads.stammkapital_eur),
                ansprechpartner=COALESCE(excluded.ansprechpartner, buyer_leads.ansprechpartner)
            """,
            sql_rows,
        )
        conn.commit()
    logger.info("Neue/aktualisierte HR-Leads in SQLite: %d", len(sql_rows))
    return len(sql_rows)


def upsert_insolvenz_leads(db_path: Path, leads: list[InsolvenzLead], *, dry_run: bool) -> int:
    if dry_run:
        logger.info("Dry-run: %d Insolvenz-Zeilen würden geschrieben.", len(leads))
        return len(leads)
    rows: list[tuple] = []
    for lead in leads:
        rows.append(
            (
                lead.firmenname,
                lead.datum.isoformat(),
                lead.insolvenzgericht,
                lead.verfahrensart,
                lead.insolvenzverwalter,
                lead.insolvenzverwalter_kontakt,
                lead.register_nr,
                lead.registergericht,
                lead.quelle_url,
                lead.entdeckt_am.replace(microsecond=0).isoformat(),
            )
        )
    with sqlite3.connect(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO insolvenz_leads (
                firmenname,
                datum,
                insolvenzgericht,
                verfahrensart,
                insolvenzverwalter,
                insolvenzverwalter_kontakt,
                register_nr,
                registergericht,
                quelle_url,
                entdeckt_am
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(firmenname, datum) DO UPDATE SET
                insolvenzgericht=excluded.insolvenzgericht,
                verfahrensart=excluded.verfahrensart,
                insolvenzverwalter=excluded.insolvenzverwalter,
                insolvenzverwalter_kontakt=excluded.insolvenzverwalter_kontakt,
                register_nr=COALESCE(excluded.register_nr, insolvenz_leads.register_nr),
                registergericht=COALESCE(excluded.registergericht, insolvenz_leads.registergericht),
                quelle_url=excluded.quelle_url,
                entdeckt_am=excluded.entdeckt_am
            """,
            rows,
        )
        conn.commit()
    logger.info("Insolvenz-Leads gespeichert: %d", len(rows))
    return len(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Discovery v2: HR + BA + Score + Impressum → buyer_leads.db")
    parser.add_argument("--schlagwort", required=True)
    parser.add_argument("--bundesland", default="Berlin")
    parser.add_argument("--max-results", type=int, default=50)
    parser.add_argument("--min-score", type=float, default=0.1)
    parser.add_argument("--ba-page-limit", type=int, default=1, help="BundesanzeigerClient page_limit")
    parser.add_argument("--skip-impressum", action="store_true")
    parser.add_argument("--skip-insolvenz", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = parse_args()

    ensure_discovery_v2_schema(DB_PATH)
    ensure_insolvenz_leads_table(DB_PATH)

    hr_hits = 0
    qualified = 0
    with_contact = 0
    insol_count = 0

    hr = HandelsregisterClient()
    ba = BundesanzeigerClient(page_limit=args.ba_page_limit)
    scorer = LiquidityScorer()
    impressum = ImpressumScraper()

    companies = hr.search_companies(
        args.schlagwort,
        bundesland=args.bundesland,
        max_results=args.max_results,
    )
    hr_hits = len(companies)
    logger.info("Handelsregister-Treffer: %d", hr_hits)

    scored_for_db: list[tuple[CompanyRecord, float, str]] = []

    for company in companies:
        details = hr.get_company_details(company.quelle_url) or {}
        sk_raw = details.get("stammkapital_eur")
        c = company.model_copy(
            update={
                "geschaeftsfuehrer": details.get("geschaeftsfuehrer") or company.geschaeftsfuehrer,
                "unternehmensgegenstand": details.get("unternehmensgegenstand")
                or company.unternehmensgegenstand,
                "stammkapital_eur": sk_raw if sk_raw is not None else company.stammkapital_eur,
            }
        )

        announcements = ba.get_reports(c.firmenname)
        ls = scorer.score(c, announcements)
        log_score_breakdown(c, announcements, ls)
        score_json = _score_to_json(ls)

        if ls.score < args.min_score:
            continue

        qualified += 1

        if not args.skip_impressum:
            imp = impressum.find_and_scrape(c.firmenname, c.website)
            upd: dict = {}
            if imp.telefon:
                upd["telefon"] = imp.telefon
            if imp.email:
                upd["email"] = imp.email
            if imp.ansprechpartner:
                upd["ansprechpartner"] = imp.ansprechpartner
            if imp.website and not c.website:
                upd["website"] = imp.website
            if upd:
                c = c.model_copy(update=upd)

        if (c.telefon and str(c.telefon).strip()) or (c.email and str(c.email).strip()):
            with_contact += 1

        scored_for_db.append((c, ls.score, score_json))

    upsert_buyer_leads_scored(DB_PATH, scored_for_db, dry_run=args.dry_run)

    if not args.dry_run:
        import sqlite3 as _sqlite3

        conn = _sqlite3.connect(DB_PATH)
        try:
            rows = conn.execute(
                "SELECT firmenname, geschaeftsfuehrer, telefon, liquidity_score "
                "FROM buyer_leads ORDER BY liquidity_score DESC LIMIT 10"
            ).fetchall()
        finally:
            conn.close()
        logger.info("=== TOP LEADS ===")
        for r in rows:
            logger.info(
                "%-40s | GF: %-20s | Tel: %-15s | Score: %.3f",
                r[0],
                r[1] or "—",
                r[2] or "—",
                r[3],
            )

    if not args.skip_insolvenz:
        from legal_osint_tracker.sources.insolvenz_client import InsolvenzClient

        insol_leads = InsolvenzClient().get_recent_berlin()
        insol_count = upsert_insolvenz_leads(DB_PATH, insol_leads, dry_run=args.dry_run)
    else:
        logger.info("Insolvenz übersprungen (--skip-insolvenz).")

    logger.info(
        "HR-Treffer: %d | Qualifiziert (>= Score): %d | Mit Kontaktdaten: %d | Insolvenz-Leads: %d",
        hr_hits,
        qualified,
        with_contact,
        insol_count if not args.skip_insolvenz else 0,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
