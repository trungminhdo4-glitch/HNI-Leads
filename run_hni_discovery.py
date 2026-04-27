"""
run_hni_discovery.py — Eigenständiger HNI-Lead-Generator

Architektur (korrekt):
    Dieser Orchestrator ist UNABHÄNGIG vom Home-owner-scrapper.
    Er generiert einen eigenen Pool von Käufer-Leads (HNIs / liquide Firmen),
    der erst im Management-Tool mit dem Inventar-Pool des Scrapers zusammengeführt wird.

Datenfluss:
    1. BundesanzeigerCrawler.scan_recent_publications()
       → Breiter Scan nach Kapitalerhöhungen / Gesellschafterwechsel (letzte N Tage)
       → Output: List[AnnouncementRecord] mit Firmenname-Kandidaten

    2. HandelsregisterCrawler.search_by_name()
       → HR-Lookup für jeden Firmenname-Kandidaten
       → Filter: nur aktive Firmen im Ziel-Bundesland
       → Output: List[CompanyRecord]

    3. LiquidityScorer.score()
       → Berechnet Liquiditäts-Score aus Bundesanzeiger-Meldungen
       → Filter: score >= LIQUIDITY_THRESHOLD (Standard: 0.7)

    4. SQLite-Datenbank (buyer_leads.db)
       → Speichert qualifizierte Käufer-Leads idempotent (UPSERT via register_nr)
       → Tabelle: buyer_leads

Verwendung:
    # Standard-Scan (letzte 7 Tage, Berlin)
    python3 run_hni_discovery.py

    # Erweiterter Scan (letzte 30 Tage, Bayern)
    python3 run_hni_discovery.py --tage 30 --bundesland Bayern

    # Dry-Run (kein Playwright, kein HR-Lookup, nur Logging)
    python3 run_hni_discovery.py --dry-run

    # Nur bestimmte Kategorien
    python3 run_hni_discovery.py --kategorien GmbH_UG AG_SE

Abhängigkeiten:
    pip install -e '.[scraping,nlp]'
    playwright install chromium
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).parent))

from crawlers.bundesanzeiger import BundesanzeigerCrawler, KATEGORIE_IDS
from crawlers.handelsregister import HandelsregisterCrawler
from models.entities import AnnouncementRecord, CompanyRecord, LiquidityScore
from pipelines.liquidity_scorer import LiquidityScorer

# ---------------------------------------------------------------------------
# Konfiguration
# ---------------------------------------------------------------------------

LIQUIDITY_THRESHOLD: float = 0.70
DEFAULT_BUNDESLAND: str = "Berlin"
DEFAULT_TAGE: int = 7
DEFAULT_DB_PATH: str = "buyer_leads.db"
LOG_FILE: str = "hni_discovery.log"

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("hni_discovery")


# ---------------------------------------------------------------------------
# Fehler-Taxonomie (typisierte Exceptions)
# ---------------------------------------------------------------------------

class TransientNetworkError(Exception):
    """Vorübergehender Netzwerkfehler — Retry sinnvoll."""


class RateLimitError(Exception):
    """HTTP 429 oder CAPTCHA — Batch abbrechen."""


class ParsingError(Exception):
    """DOM-Änderung oder unerwartetes HTML-Format — kein Retry."""


def _classify_exception(exc: Exception) -> Exception:
    """Klassifiziert eine generische Exception in die typisierte Taxonomie."""
    msg = str(exc).lower()
    if "429" in msg or "rate limit" in msg or "captcha" in msg or "too many" in msg:
        typed = RateLimitError(str(exc))
        typed.__cause__ = exc
        return typed
    if "timeout" in msg or "connection" in msg or "network" in msg or "refused" in msg:
        typed = TransientNetworkError(str(exc))
        typed.__cause__ = exc
        return typed
    typed = ParsingError(str(exc))
    typed.__cause__ = exc
    return typed


# ---------------------------------------------------------------------------
# Datenbank
# ---------------------------------------------------------------------------

def init_db(db_path: str) -> sqlite3.Connection:
    """
    Initialisiert die SQLite-Datenbank und erstellt die buyer_leads-Tabelle
    falls sie noch nicht existiert.

    Schema-Entscheidungen:
    - register_nr als PRIMARY KEY: Idempotenz bei wiederholten Scans.
    - liquidity_score_json: Vollständige ScoreKomponenten als JSON für spätere Analyse.
    - entdeckt_am: Timestamp der ersten Entdeckung (wird bei UPSERT nicht überschrieben).
    - zuletzt_aktualisiert: Timestamp des letzten Updates.
    """
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")  # Bessere Concurrent-Read-Performance
    conn.execute("""
        CREATE TABLE IF NOT EXISTS buyer_leads (
            register_nr          TEXT PRIMARY KEY,
            firmenname           TEXT NOT NULL,
            rechtsform           TEXT,
            sitz                 TEXT,
            registergericht      TEXT,
            status               TEXT,
            liquidity_score      REAL NOT NULL,
            liquidity_score_json TEXT,
            letzte_aktivitaet    TEXT,
            quelle_url           TEXT,
            entdeckt_am          TEXT NOT NULL DEFAULT (datetime('now')),
            zuletzt_aktualisiert TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS discovery_runs (
            run_id          INTEGER PRIMARY KEY AUTOINCREMENT,
            gestartet_am    TEXT NOT NULL,
            abgeschlossen_am TEXT,
            kategorien      TEXT,
            bundesland      TEXT,
            tage            INTEGER,
            neue_leads      INTEGER DEFAULT 0,
            aktualisierte_leads INTEGER DEFAULT 0,
            fehler          INTEGER DEFAULT 0
        )
    """)
    conn.commit()
    logger.info("Datenbank initialisiert: %s", db_path)
    return conn


def upsert_buyer_lead(
    conn: sqlite3.Connection,
    company: CompanyRecord,
    score: LiquidityScore,
) -> bool:
    """
    Schreibt einen qualifizierten Käufer-Lead in die Datenbank.

    UPSERT-Logik:
    - Neuer Lead: INSERT mit entdeckt_am = jetzt.
    - Bestehender Lead: UPDATE score und zuletzt_aktualisiert, entdeckt_am bleibt.

    Returns:
        True wenn neuer Lead, False wenn Update eines bestehenden Leads.
    """
    score_json = json.dumps({
        "kapitalerhoehung_detected": score.komponenten.kapitalerhoehung_detected,
        "kapitalerhoehung_summe": score.komponenten.kapitalerhoehung_summe,
        "gesellschafterwechsel_detected": score.komponenten.gesellschafterwechsel_detected,
        "presse_exit_signal": score.komponenten.presse_exit_signal,
        "anzahl_meldungen_12m": score.komponenten.anzahl_meldungen_12m,
    })

    existing = conn.execute(
        "SELECT register_nr FROM buyer_leads WHERE register_nr = ?",
        (company.register_nr,),
    ).fetchone()

    now_iso = datetime.now(UTC).isoformat()

    if existing:
        conn.execute("""
            UPDATE buyer_leads SET
                liquidity_score      = ?,
                liquidity_score_json = ?,
                letzte_aktivitaet    = ?,
                zuletzt_aktualisiert = ?
            WHERE register_nr = ?
        """, (
            score.score,
            score_json,
            score.letzte_aktivitaet.isoformat() if score.letzte_aktivitaet else None,
            now_iso,
            company.register_nr,
        ))
        conn.commit()
        return False
    else:
        conn.execute("""
            INSERT INTO buyer_leads (
                register_nr, firmenname, rechtsform, sitz, registergericht,
                status, liquidity_score, liquidity_score_json, letzte_aktivitaet,
                quelle_url, entdeckt_am, zuletzt_aktualisiert
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            company.register_nr,
            company.firmenname,
            company.rechtsform,
            company.sitz,
            company.registergericht,
            company.status,
            score.score,
            score_json,
            score.letzte_aktivitaet.isoformat() if score.letzte_aktivitaet else None,
            company.quelle_url,
            now_iso,
            now_iso,
        ))
        conn.commit()
        return True


# ---------------------------------------------------------------------------
# Kernlogik
# ---------------------------------------------------------------------------

def group_announcements_by_company(
    announcements: List[AnnouncementRecord],
) -> Dict[str, List[AnnouncementRecord]]:
    """
    Gruppiert AnnouncementRecords nach firmenname für den HR-Lookup.

    Deduplizierung: Gleicher firmenname → gleiche Gruppe (case-insensitive).
    """
    grouped: Dict[str, List[AnnouncementRecord]] = {}
    for record in announcements:
        key = record.firmenname.strip().lower()
        if key not in grouped:
            grouped[key] = []
        grouped[key].append(record)
    return grouped


def run_discovery(
    kategorien: Optional[List[str]],
    bundesland: str,
    tage: int,
    db_path: str,
    dry_run: bool = False,
    max_pages: int = 1,
) -> None:
    """
    Hauptfunktion des HNI-Discovery-Orchestrators.

    Args:
        kategorien: Bundesanzeiger-Kategorien für den Scan.
        bundesland: Ziel-Bundesland für den HR-Filter.
        tage: Anzahl der Tage zurück für den BA-Scan.
        db_path: Pfad zur SQLite-Datenbank.
        dry_run: Wenn True, werden keine Playwright-Instanzen gestartet.
                 Nützlich für Tests und CI/CD.
    """
    conn = init_db(db_path)
    scorer = LiquidityScorer()

    run_start = datetime.now(UTC).isoformat()
    run_id: Optional[int] = None

    # Discovery-Run in DB protokollieren
    cursor = conn.execute("""
        INSERT INTO discovery_runs (gestartet_am, kategorien, bundesland, tage)
        VALUES (?, ?, ?, ?)
    """, (run_start, json.dumps(kategorien), bundesland, tage))
    conn.commit()
    run_id = cursor.lastrowid

    neue_leads = 0
    aktualisierte_leads = 0
    fehler = 0

    try:
        # ------------------------------------------------------------------
        # Phase 1: Bundesanzeiger Broad-Scan
        # ------------------------------------------------------------------
        if dry_run:
            logger.info("[DRY-RUN] Phase 1 übersprungen — kein Playwright.")
            announcements: List[AnnouncementRecord] = []
        else:
            logger.info(
                "Phase 1: Bundesanzeiger Broad-Scan | tage=%d | max_pages=%d",
                tage, max_pages,
            )
            try:
                ba_crawler = BundesanzeigerCrawler(headless=True)
                announcements = ba_crawler.scan_recent_publications(
                    kategorien=kategorien,
                    tage=tage,
                    max_pages=max_pages,
                )
                logger.info("Phase 1 abgeschlossen | Meldungen=%d", len(announcements))
            except Exception as exc:
                typed_exc = _classify_exception(exc)
                if isinstance(typed_exc, RateLimitError):
                    logger.error("Rate-Limit beim Bundesanzeiger — Batch abgebrochen: %s", exc)
                    return
                logger.error("Fehler beim BA-Scan: %s", exc)
                announcements = []

        if not announcements:
            logger.warning("Keine Meldungen gefunden — Discovery beendet.")
            return

        # ------------------------------------------------------------------
        # Phase 2: Handelsregister-Lookup (Firmenname → CompanyRecord)
        # ------------------------------------------------------------------
        grouped = group_announcements_by_company(announcements)
        logger.info(
            "Phase 2: HR-Lookup | Eindeutige Firmen=%d | Bundesland=%s",
            len(grouped),
            bundesland,
        )

        if dry_run:
            logger.info("[DRY-RUN] Phase 2 übersprungen — kein Playwright.")
            return

        with HandelsregisterCrawler(headless=True) as hr_crawler:
            for firmenname_lower, firma_announcements in grouped.items():
                firmenname = firma_announcements[0].firmenname  # Original-Schreibweise

                try:
                    company_records = hr_crawler.search_by_name(
                        name=firmenname,
                        bundesland=bundesland,
                        max_results=3,
                    )

                    if not company_records:
                        logger.debug(
                            "Kein HR-Treffer | firmenname='%s' | bundesland='%s'",
                            firmenname,
                            bundesland,
                        )
                        continue

                    # Ersten aktiven Treffer verwenden
                    company: Optional[CompanyRecord] = next(
                        (c for c in company_records if c.status == "aktiv"),
                        company_records[0],  # Fallback: erster Treffer
                    )

                    # ----------------------------------------------------------
                    # Phase 3: LiquidityScorer
                    # ----------------------------------------------------------
                    score = scorer.score(company, firma_announcements)

                    if score.score < LIQUIDITY_THRESHOLD:
                        logger.debug(
                            "Score unter Threshold | firmenname='%s' | score=%.2f < %.2f",
                            firmenname,
                            score.score,
                            LIQUIDITY_THRESHOLD,
                        )
                        continue

                    # ----------------------------------------------------------
                    # Phase 4: Datenbank-Upsert
                    # ----------------------------------------------------------
                    is_new = upsert_buyer_lead(conn, company, score)

                    if is_new:
                        neue_leads += 1
                        logger.info(
                            "NEUER LEAD | firmenname='%s' | register_nr='%s' | score=%.2f",
                            company.firmenname,
                            company.register_nr,
                            score.score,
                        )
                    else:
                        aktualisierte_leads += 1
                        logger.info(
                            "LEAD AKTUALISIERT | firmenname='%s' | score=%.2f",
                            company.firmenname,
                            score.score,
                        )

                except Exception as exc:
                    typed_exc = _classify_exception(exc)
                    fehler += 1

                    if isinstance(typed_exc, RateLimitError):
                        logger.error(
                            "Rate-Limit beim HR-Lookup — Batch abgebrochen: %s", exc
                        )
                        break
                    elif isinstance(typed_exc, TransientNetworkError):
                        logger.warning(
                            "Netzwerkfehler bei '%s' — übersprungen: %s", firmenname, exc
                        )
                        continue
                    else:
                        logger.warning(
                            "Parsing-Fehler bei '%s' — übersprungen: %s", firmenname, exc
                        )
                        continue

    finally:
        # Discovery-Run abschließen
        if run_id is not None:
            conn.execute("""
                UPDATE discovery_runs SET
                    abgeschlossen_am    = ?,
                    neue_leads          = ?,
                    aktualisierte_leads = ?,
                    fehler              = ?
                WHERE run_id = ?
            """, (
                datetime.now(UTC).isoformat(),
                neue_leads,
                aktualisierte_leads,
                fehler,
                run_id,
            ))
            conn.commit()

        conn.close()

        logger.info(
            "Discovery abgeschlossen | Neue Leads=%d | Aktualisiert=%d | Fehler=%d",
            neue_leads,
            aktualisierte_leads,
            fehler,
        )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="HNI-Lead-Generator: Eigenständiger Bundesanzeiger-Scan nach liquiden Firmen.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Beispiele:
  python3 run_hni_discovery.py
  python3 run_hni_discovery.py --tage 30 --bundesland Bayern
  python3 run_hni_discovery.py --kategorien GmbH_UG AG_SE --dry-run
  python3 run_hni_discovery.py --db buyer_leads_prod.db
        """,
    )
    parser.add_argument(
        "--kategorien",
        nargs="+",
        choices=list(KATEGORIE_IDS.keys()),
        default=None,
        help=(
            "Bundesanzeiger-Kategorien für den Scan. "
            f"Standard: GmbH_UG, AG_SE, Personengesellschaften. "
            f"Verfügbar: {', '.join(KATEGORIE_IDS.keys())}"
        ),
    )
    parser.add_argument(
        "--bundesland",
        default=DEFAULT_BUNDESLAND,
        help=f"Ziel-Bundesland für den HR-Filter (Standard: {DEFAULT_BUNDESLAND}).",
    )
    parser.add_argument(
        "--tage",
        type=int,
        default=DEFAULT_TAGE,
        help=f"Anzahl der Tage zurück für den BA-Scan (Standard: {DEFAULT_TAGE}).",
    )
    parser.add_argument(
        "--db",
        default=DEFAULT_DB_PATH,
        help=f"Pfad zur SQLite-Datenbank (Standard: {DEFAULT_DB_PATH}).",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=LIQUIDITY_THRESHOLD,
        help=f"Mindest-Liquidity-Score für Qualifizierung (Standard: {LIQUIDITY_THRESHOLD}).",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=1,
        dest="max_pages",
        help="Maximale Seiten pro Kategorie im BA-Scan (Standard: 1 ≈ 20 Ergebnisse). "
             "Für Produktions-Scans: 5 (≈ 100 Ergebnisse, ~15-20 Min.).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Kein Playwright, kein HR-Lookup — nur Logging. Für Tests und CI/CD.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()

    # Threshold aus CLI übernehmen
    LIQUIDITY_THRESHOLD = args.threshold

    run_discovery(
        kategorien=args.kategorien,
        bundesland=args.bundesland,
        tage=args.tage,
        db_path=args.db,
        dry_run=args.dry_run,
        max_pages=args.max_pages,
    )
