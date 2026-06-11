"""Kùzu-Diagnose (Company-Finanzen / MA-Listings).

Hinweis: Neo4j-Cypher ``type(r)`` für Kantenvariablen gibt es in Kùzu nicht; stattdessen
pro Relationstyp eigene ``MATCH ()-[:REL_NAME]->()``-Abfragen nutzen (siehe Modul-Docstring in ``kuzu_connector``).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from legal_osint_tracker.config.config_loader import get_settings
from legal_osint_tracker.logging_setup import ensure_project_file_logging
from legal_osint_tracker.models.kuzu_connector import KuzuConnector


def main() -> int:
    ensure_project_file_logging()
    ap = argparse.ArgumentParser(description="Kùzu upstream diagnose")
    ap.add_argument(
        "--reset-graph",
        action="store_true",
        help="Bei Legacy-Kùzu-Schema graph.kuzu löschen und neu aufbauen",
    )
    args = ap.parse_args()

    settings = get_settings()
    db_path = (settings.get("kuzu") or {}).get("db_path", "./data/kuzu")

    with KuzuConnector(db_path, reset_graph=bool(args.reset_graph)) as db:
        stats = db.run(
            """
        MATCH (c:Company)
        RETURN count(*) AS total,
               count(c.umsatz_eur) AS hat_umsatz,
               count(c.eigenkapital_eur) AS hat_ek,
               count(c.bilanzsumme_eur) AS hat_bilanz,
               count(c.geschaeftsfuehrer) AS hat_gf,
               count(c.liquiditaet_score) AS hat_score
    """,
            {},
        )
        print("=== VORHER (vor Pipeline-Lauf) ===")
        for r in stats:
            print(r)

        ma_stats = db.run(
            """
        MATCH (m:MAListing)
        RETURN count(*) AS total,
               count(m.kaufpreis_min) AS hat_preis_min,
               count(m.kaufpreis_max) AS hat_preis_max
    """,
            {},
        )
        print("\n=== MA-Listings VORHER ===")
        for r in ma_stats:
            print(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
