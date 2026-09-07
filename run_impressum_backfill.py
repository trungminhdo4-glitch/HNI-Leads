#!/usr/bin/env python3
"""run_impressum_backfill.py — Impressum-Backfill für Leads ohne Telefon."""

from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
import time
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_THIS_DIR))

from legal_osint_tracker.models.lead_store import _sqlite_row_to_hni
from legal_osint_tracker.sources.impressum_scraper import ImpressumScraper
from export_to_sheets import update_contact_fields, upsert_single_hni

logger = logging.getLogger(__name__)

DB_PATH = _THIS_DIR / "buyer_leads.db"
_REQUEST_DELAY_SECONDS = 2.5


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Impressum-Backfill")
    p.add_argument("--all", action="store_true", help="Alle Leads ohne Telefon scrapen")
    p.add_argument("--limit", type=int, default=0, help="Max. Anzahl (0 = alle)")
    p.add_argument("--real-time-sheet", action="store_true", help="Sofortiger Sheet-Upsert pro HNI")
    p.add_argument("--dry-run", action="store_true", help="Nur anzeigen, nicht schreiben")
    return p.parse_args()


def _sqlite_row_to_dict(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys()}


def main() -> int:
    args = _parse_args()
    if not args.all and args.limit == 0:
        print("Nutze --all oder --limit N")
        return 1

    scraper = ImpressumScraper()

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row

    query = (
        "SELECT * FROM buyer_leads "
        "WHERE (telefon IS NULL OR telefon = '' OR telefon = 'UNRESOLVED') "
        "AND (is_natural_person IS NULL OR is_natural_person = 0) "
        "ORDER BY firmenname"
    )

    rows = conn.execute(query).fetchall()
    conn.close()

    limit = args.limit if args.limit else len(rows)
    rows = rows[:limit]

    print(f"Backfill: {len(rows)} Firmen ohne Telefon (limit={limit})...")
    found_count = 0
    unresolved_count = 0
    error_count = 0

    for i, row in enumerate(rows):
        rd = _sqlite_row_to_dict(row)
        firmenname = str(rd.get("firmenname") or "Unbekannt")
        website = rd.get("website")
        register_nr = str(rd.get("register_nr") or "")

        print(f"[{i + 1}/{len(rows)}] {firmenname[:60]}...", end=" ", flush=True)

        try:
            imp = scraper.find_and_scrape(firmenname, website)
        except Exception:
            print("NETZFEHLER")
            error_count += 1
            time.sleep(_REQUEST_DELAY_SECONDS)
            continue

        tel = imp.telefon
        email = imp.email

        if tel == "UNRESOLVED":
            unresolved_count += 1
            print("CAPTCHA/UNRESOLVED")
            if not args.dry_run and register_nr:
                conn = sqlite3.connect(str(DB_PATH))
                conn.execute(
                    "UPDATE buyer_leads SET telefon = ? WHERE register_nr = ?",
                    ("UNRESOLVED", register_nr),
                )
                conn.commit()
                conn.close()
        elif tel:
            found_count += 1
            print(f"TEL={tel[:25]}")
            if not args.dry_run and register_nr:
                conn = sqlite3.connect(str(DB_PATH))
                sql = "UPDATE buyer_leads SET telefon = ?"
                params: list = [tel]
                if email:
                    sql += ", email = ?"
                    params.append(email)
                if imp.impressum_url:
                    sql += ", impressum_url = ?"
                    params.append(imp.impressum_url)
                if imp.website and not website:
                    sql += ", website = ?"
                    params.append(imp.website)
                sql += " WHERE register_nr = ?"
                params.append(register_nr)
                conn.execute(sql, params)
                conn.commit()
                conn.close()

            if args.real_time_sheet:
                try:
                    conn2 = sqlite3.connect(str(DB_PATH))
                    conn2.row_factory = sqlite3.Row
                    fresh = conn2.execute(
                        "SELECT * FROM buyer_leads WHERE register_nr = ?",
                        (register_nr,),
                    ).fetchone()
                    conn2.close()
                    if fresh:
                        hni = _sqlite_row_to_hni(_sqlite_row_to_dict(fresh))
                        # Projektion zuerst: nur TEL/EMAIL-Zellen (DB bleibt
                        # canonical truth, Scores/Evidence unangetastet).
                        # Fehlt die Zeile im Sheet, Voll-Upsert aus DB-Wahrheit.
                        res = update_contact_fields([hni], sheet_title="HNI_Leads")
                        if res.get("updated", 0) == 0:
                            upsert_single_hni(hni, sheet_title="HNI_Leads")
                except Exception:
                    logger.exception("Sheet-Upsert fehlgeschlagen fuer %s", firmenname)
        else:
            print("kein Telefon")
            # Auch ohne Telefon: impressum_url und website speichern falls gefunden
            if not args.dry_run and register_nr and (imp.impressum_url or imp.website):
                conn = sqlite3.connect(str(DB_PATH))
                parts = []
                params = []
                if imp.impressum_url:
                    parts.append("impressum_url = ?")
                    params.append(imp.impressum_url)
                if imp.website and not website:
                    parts.append("website = ?")
                    params.append(imp.website)
                if parts:
                    params.append(register_nr)
                    conn.execute(
                        f"UPDATE buyer_leads SET {', '.join(parts)} WHERE register_nr = ?",
                        params,
                    )
                    conn.commit()
                conn.close()

        time.sleep(_REQUEST_DELAY_SECONDS)

    print()
    print(f"FERTIG: {found_count} Telefon, {unresolved_count} UNRESOLVED, {error_count} Fehler")
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    raise SystemExit(main())
