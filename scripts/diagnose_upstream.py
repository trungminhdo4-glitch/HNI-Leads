import sys

sys.path.insert(0, ".")
from legal_osint_tracker.config.config_loader import get_settings
from legal_osint_tracker.models.kuzu_connector import KuzuConnector

settings = get_settings()
db_path = (settings.get("kuzu") or {}).get("db_path", "./data/kuzu")

with KuzuConnector(db_path) as db:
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
