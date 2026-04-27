"""Manueller Live-Check Handelsregister (Netzwerk, nicht Teil von pytest)."""

from __future__ import annotations

import json
import logging

from legal_osint_tracker.sources.handelsregister_client import HandelsregisterClient

logging.basicConfig(level=logging.DEBUG)


def main() -> None:
    client = HandelsregisterClient()
    results = client.search_companies(
        schlagwort="Immobilien",
        bundesland="Berlin",
        max_results=5,
    )
    if not results:
        logging.warning("Keine Suchtreffer — Portal-HTML wurde ggf. geändert.")
        return

    for r in results:
        print(json.dumps(r.model_dump(), default=str, indent=2))

    print(f"\nGesamt: {len(results)} Ergebnisse")

    d = client.get_company_details(results[0].quelle_url)
    print("\nget_company_details (erste Zeile):\n", json.dumps(d, default=str, indent=2))


if __name__ == "__main__":
    main()
