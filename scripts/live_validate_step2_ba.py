import logging
import sys

sys.path.insert(0, ".")
logging.basicConfig(level=logging.INFO)

from legal_osint_tracker.crawlers.bundesanzeiger import run as bundesanzeiger_run

results = bundesanzeiger_run(max_pages=1)

print(f"\n=== BA-Crawl: {len(results)} Treffer ===")
finanzdaten_gefunden = 0
gf_gefunden = 0
for r in results:
    has_fin = any([r.bilanzsumme_eur, r.eigenkapital_eur, r.umsatz_eur])
    has_gf = bool(r.geschaeftsfuehrer)
    if has_fin:
        finanzdaten_gefunden += 1
    if has_gf:
        gf_gefunden += 1
    print(f"  {r.firmenname}")
    print(f"    Umsatz: {r.umsatz_eur} | EK: {r.eigenkapital_eur} | Bilanz: {r.bilanzsumme_eur}")
    print(f"    GF: {r.geschaeftsfuehrer}")
    u = (r.quelle_url or "")[:80]
    print(f"    URL: {u}...")

print(f"\nFazit: {finanzdaten_gefunden}/{len(results)} mit Finanzdaten, {gf_gefunden}/{len(results)} mit GF-Name")
