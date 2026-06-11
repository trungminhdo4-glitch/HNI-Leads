#!/usr/bin/env python3
"""run_ba_backfill.py — Bundesanzeiger-Batch fuer Finanzkennzahlen (Bilanzsumme, Eigenkapital)."""

from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_THIS_DIR))

from legal_osint_tracker.crawlers.bundesanzeiger import BundesanzeigerCrawler

logger = logging.getLogger(__name__)

DB_PATH = _THIS_DIR / "buyer_leads.db"
_DELAY_SEC = 8.0


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="BA-Finanzdaten-Backfill")
    p.add_argument("--limit", type=int, default=30, help="Max. Firmen")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args()


def ensure_ba_finance_columns(conn: sqlite3.Connection) -> None:
    existing = {r[1] for r in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()}
    for col, col_type in [
        ("bilanzsumme_eur", "REAL"),
        ("eigenkapital_eur", "REAL"),
        ("jahresueberschuss_eur", "REAL"),
        ("mitarbeiter_anzahl", "INTEGER"),
    ]:
        if col not in existing:
            conn.execute(f"ALTER TABLE buyer_leads ADD COLUMN {col} {col_type}")


def main() -> int:
    args = _parse_args()

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    ensure_ba_finance_columns(conn)
    conn.commit()

    # Firms without financial data (juristische Personen only)
    rows = conn.execute(
        """
        SELECT register_nr, firmenname, quelle_url FROM buyer_leads
        WHERE entity_type = 'juristische_person'
        AND (bilanzsumme_eur IS NULL)
        ORDER BY firmenname
        LIMIT ?
    """,
        (args.limit,),
    ).fetchall()
    conn.close()

    if not rows:
        print("Keine Firmen ohne Finanzdaten gefunden.")
        return 0

    print(f"BA-Backfill: {len(rows)} Firmen...")
    crawler = BundesanzeigerCrawler()
    found = 0

    for i, row in enumerate(rows):
        firmenname = str(row["firmenname"] or "Unbekannt")
        register_nr = str(row["register_nr"] or "")
        quelle_url = str(row["quelle_url"] or "")

        print(f"[{i + 1}/{len(rows)}] {firmenname[:60]}...", end=" ", flush=True)

        try:
            reports = crawler.get_reports(firmenname)
            if not reports:
                print("Keine BA-Meldungen")
                continue

            # Parse financial data from reports
            bilanz = 0.0
            eigenkapital = 0.0
            jahresueberschuss = 0.0
            mitarbeiter = 0

            for report in reports:
                snippet = (
                    (report.volltext_snippet or "") + " " + (report.kategorie or "")
                )

                import re as _re

                # Bilanzsumme
                bm = _re.search(
                    r"Bilanzsumme[:\s]*([\d.,]+)\s*(?:EUR|€|Euro|Tausend|Tsd|Millionen|Mio)",
                    snippet,
                    _re.IGNORECASE,
                )
                if bm:
                    try:
                        bilanz = float(bm.group(1).replace(".", "").replace(",", "."))
                    except Exception:
                        pass

                # Eigenkapital
                ek = _re.search(
                    r"Eigenkapital[:\s]*([\d.,]+)\s*(?:EUR|€|Euro)",
                    snippet,
                    _re.IGNORECASE,
                )
                if ek:
                    try:
                        eigenkapital = float(
                            ek.group(1).replace(".", "").replace(",", ".")
                        )
                    except Exception:
                        pass

                # Jahresueberschuss
                ju = _re.search(
                    r"(?:Jahresüberschuss|Jahresfehlbetrag)[:\s]*([\-\d.,]+)\s*(?:EUR|€|Euro)",
                    snippet,
                    _re.IGNORECASE,
                )
                if ju:
                    try:
                        jahresueberschuss = float(
                            ju.group(1).replace(".", "").replace(",", ".")
                        )
                    except Exception:
                        pass

                # Mitarbeiter
                ma = _re.search(
                    r"(?:Mitarbeiter|Arbeitnehmer|Beschäftigte)[:\s]*(\d+)",
                    snippet,
                    _re.IGNORECASE,
                )
                if ma:
                    try:
                        mitarbeiter = int(ma.group(1))
                    except Exception:
                        pass

            if any((bilanz, eigenkapital, jahresueberschuss, mitarbeiter)):
                found += 1
                print(
                    f"OK (Bilanz={bilanz:.0f}, EK={eigenkapital:.0f}, JÜ={jahresueberschuss:.0f}, MA={mitarbeiter})"
                )
                if not args.dry_run:
                    conn = sqlite3.connect(str(DB_PATH))
                    conn.execute(
                        """UPDATE buyer_leads SET 
                            bilanzsumme_eur = ?, eigenkapital_eur = ?,
                            jahresueberschuss_eur = ?, mitarbeiter_anzahl = ?,
                            zuletzt_aktualisiert = ?
                        WHERE register_nr = ?""",
                        (
                            bilanz,
                            eigenkapital,
                            jahresueberschuss,
                            mitarbeiter,
                            datetime.now(timezone.utc).isoformat(),
                            register_nr,
                        ),
                    )
                    conn.commit()
                    conn.close()
            else:
                print("Keine Finanzdaten extrahierbar")

        except Exception as exc:
            print(f"Fehler: {exc}")

        time.sleep(_DELAY_SEC)

    print(f"\nFERTIG: {found}/{len(rows)} Firmen mit Finanzdaten.")
    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s"
    )
    raise SystemExit(main())
