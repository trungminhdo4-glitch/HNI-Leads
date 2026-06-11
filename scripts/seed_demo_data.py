"""
Schreibt realistische (aber fiktive) Demo-Firmen durch die Pipeline ins Sheet.
Aufruf: python -m scripts.seed_demo_data
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime

import argparse

from legal_osint_tracker.logging_setup import ensure_project_file_logging
from legal_osint_tracker.models.entities import CompanyRecord
from legal_osint_tracker.models.kuzu_connector import KuzuConnector
from legal_osint_tracker.pipelines.graph_builder import GraphBuilder
from legal_osint_tracker.pipelines.lead_sheet import dashboard_sheet_sync
from legal_osint_tracker.pipelines.liquidity_scorer import LiquidityScorer

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("seed")

DEMO_COMPANIES: list[dict] = [
    {
        "name": "Schoeneberg Vermoegensverwaltung GmbH",
        "register_nr": "HRB 200001 B",
        "sitz": "Berlin",
        "branche": "Vermoegensverwaltung",
        "umsatz_eur": 8_500_000.0,
        "eigenkapital_eur": 3_200_000.0,
        "bilanzsumme_eur": 12_000_000.0,
        "gewinn_verlust_eur": 750_000.0,
        "geschaeftsjahr": "2024",
        "veroeffentlichungsdatum": date(2025, 6, 15),
        "quelle_url": "https://demo.example.com/1",
        "geschaeftsfuehrer": "Anna Schmidt (Demo)",
    },
    {
        "name": "Charlottenburg Immobilien Holding AG",
        "register_nr": "HRB 200002 B",
        "sitz": "Berlin",
        "branche": "Immobilien",
        "umsatz_eur": 22_000_000.0,
        "eigenkapital_eur": 15_000_000.0,
        "bilanzsumme_eur": 45_000_000.0,
        "gewinn_verlust_eur": 3_100_000.0,
        "geschaeftsjahr": "2024",
        "veroeffentlichungsdatum": date(2025, 5, 20),
        "quelle_url": "https://demo.example.com/2",
        "geschaeftsfuehrer": "Dr. Klaus Weber (Demo)",
    },
    {
        "name": "Prenzlauer Tech Solutions GmbH",
        "register_nr": "HRB 200003 B",
        "sitz": "Berlin",
        "branche": "IT-Dienstleistungen",
        "umsatz_eur": 4_200_000.0,
        "eigenkapital_eur": 900_000.0,
        "bilanzsumme_eur": 5_500_000.0,
        "gewinn_verlust_eur": 320_000.0,
        "geschaeftsjahr": "2024",
        "veroeffentlichungsdatum": date(2025, 7, 1),
        "quelle_url": "https://demo.example.com/3",
    },
    {
        "name": "Mitte Capital Beteiligungen GmbH und Co. KG",
        "register_nr": "HRA 200004 B",
        "sitz": "Berlin",
        "branche": "Holding",
        "umsatz_eur": 0.0,
        "eigenkapital_eur": 8_000_000.0,
        "bilanzsumme_eur": 25_000_000.0,
        "gewinn_verlust_eur": 1_200_000.0,
        "geschaeftsjahr": "2024",
        "veroeffentlichungsdatum": date(2025, 4, 10),
        "quelle_url": "https://demo.example.com/4",
    },
    {
        "name": "Friedrichshain Gastronomie Gruppe GmbH",
        "register_nr": "HRB 200005 B",
        "sitz": "Berlin",
        "branche": "Gastronomie",
        "umsatz_eur": 6_800_000.0,
        "eigenkapital_eur": 1_100_000.0,
        "bilanzsumme_eur": 8_000_000.0,
        "gewinn_verlust_eur": 480_000.0,
        "geschaeftsjahr": "2024",
        "veroeffentlichungsdatum": date(2025, 6, 28),
        "quelle_url": "https://demo.example.com/5",
    },
    {
        "name": "Zehlendorf Medizintechnik AG",
        "register_nr": "HRB 200006 B",
        "sitz": "Berlin",
        "branche": "Medizintechnik",
        "umsatz_eur": 18_000_000.0,
        "eigenkapital_eur": 7_500_000.0,
        "bilanzsumme_eur": 30_000_000.0,
        "gewinn_verlust_eur": 2_400_000.0,
        "geschaeftsjahr": "2024",
        "veroeffentlichungsdatum": date(2025, 3, 15),
        "quelle_url": "https://demo.example.com/6",
    },
    {
        "name": "Kreuzberg Design Studio UG",
        "register_nr": "HRB 200007 B",
        "sitz": "Berlin",
        "branche": "Design",
        "umsatz_eur": 350_000.0,
        "eigenkapital_eur": 45_000.0,
        "bilanzsumme_eur": 200_000.0,
        "gewinn_verlust_eur": 25_000.0,
        "geschaeftsjahr": "2024",
        "veroeffentlichungsdatum": date(2025, 8, 1),
        "quelle_url": "https://demo.example.com/7",
    },
    {
        "name": "Grunewald Private Office GmbH",
        "register_nr": "HRB 200008 B",
        "sitz": "Berlin",
        "branche": "Vermoegensverwaltung",
        "umsatz_eur": 2_000_000.0,
        "eigenkapital_eur": 12_000_000.0,
        "bilanzsumme_eur": 50_000_000.0,
        "gewinn_verlust_eur": 4_500_000.0,
        "geschaeftsjahr": "2024",
        "veroeffentlichungsdatum": date(2025, 5, 5),
        "quelle_url": "https://demo.example.com/8",
    },
    {
        "name": "Spandau Logistik und Transport GmbH",
        "register_nr": "HRB 200009 B",
        "sitz": "Berlin",
        "branche": "Logistik",
        "umsatz_eur": 11_000_000.0,
        "eigenkapital_eur": 2_800_000.0,
        "bilanzsumme_eur": 15_000_000.0,
        "gewinn_verlust_eur": 600_000.0,
        "geschaeftsjahr": "2024",
        "veroeffentlichungsdatum": date(2025, 7, 20),
        "quelle_url": "https://demo.example.com/9",
    },
    {
        "name": "Wannsee Projektentwicklung GmbH",
        "register_nr": "HRB 200010 B",
        "sitz": "Berlin",
        "branche": "Immobilien",
        "umsatz_eur": 5_000_000.0,
        "eigenkapital_eur": 4_200_000.0,
        "bilanzsumme_eur": 18_000_000.0,
        "gewinn_verlust_eur": 1_800_000.0,
        "geschaeftsjahr": "2024",
        "veroeffentlichungsdatum": date(2025, 4, 25),
        "quelle_url": "https://demo.example.com/10",
    },
]


def build_records() -> list[CompanyRecord]:
    records: list[CompanyRecord] = []
    for d in DEMO_COMPANIES:
        records.append(
            CompanyRecord(
                firmenname=d["name"],
                register_nr=d["register_nr"],
                rechtsform=("AG" if " AG" in d["name"] else "GmbH"),
                sitz=d.get("sitz", "Berlin"),
                registergericht="Charlottenburg",
                status="aktiv",
                letzte_eintragung_datum=None,
                quelle_url=d.get("quelle_url", ""),
                abfrage_timestamp=datetime.now(UTC),
                bilanzsumme_eur=d.get("bilanzsumme_eur"),
                eigenkapital_eur=d.get("eigenkapital_eur"),
                umsatz_eur=d.get("umsatz_eur"),
                gewinn_verlust_eur=d.get("gewinn_verlust_eur"),
                geschaeftsjahr=d.get("geschaeftsjahr"),
                veroeffentlichungsdatum=d.get("veroeffentlichungsdatum"),
                geschaeftsfuehrer=(d.get("geschaeftsfuehrer") or None),
            )
        )
    return records


def main(*, reset_graph: bool = False) -> None:
    ensure_project_file_logging()
    from legal_osint_tracker.config.config_loader import get_settings

    log.info("Erzeuge %d Demo-CompanyRecords...", len(DEMO_COMPANIES))
    records = build_records()

    db_path = (get_settings().get("kuzu") or {}).get("db_path", "./data/kuzu")
    with KuzuConnector(db_path, reset_graph=reset_graph) as db:
        gb = GraphBuilder(db)
        scorer = LiquidityScorer()
        log.info("Schreibe in KuzuDB...")
        for rec in records:
            gb.upsert_company(rec)
            liq = scorer.score(rec, [], cross_reference_hit=False)
            gb.upsert_liquidity_score(liq)
            log.info("  %s -> Score: %.4f", rec.firmenname, liq.score)

    log.info("Synchronisiere mit Google Sheet...")
    try:
        sync_res = dashboard_sheet_sync(kuzu_db_path=db_path)
        log.info(
            "Sheet-Sync: neu=%s, firmen=%s, m_a_listings=%s, demo_tags=%s",
            sync_res.neu_marked,
            sync_res.companies_synced,
            sync_res.ma_listings_synced,
            sync_res.demo_rows_tagged,
        )
    except Exception:
        log.exception("Sheet-Sync fehlgeschlagen")
        return

    log.info("FERTIG. Pruefe das Google Sheet auf neue Eintraege.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Demo-Daten in Kùzu + Google Sheet")
    ap.add_argument(
        "--reset-graph",
        action="store_true",
        help="Bei Legacy-Kùzu-Schema graph.kuzu löschen und neu aufbauen",
    )
    _ns = ap.parse_args()
    main(reset_graph=bool(_ns.reset_graph))
