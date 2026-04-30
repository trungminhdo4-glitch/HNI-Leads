import logging
import sys

sys.path.insert(0, ".")
logging.basicConfig(level=logging.INFO, format="%(name)s %(levelname)s %(message)s")

from legal_osint_tracker.crawlers.bundesanzeiger import run  # module-level run, not on crawler

results = run(max_pages=1)

print(f"\n=== Ergebnis ===")
print(f"Treffer: {len(results)}")

captcha_solved = False
for r in results[:3]:
    has_fin = any(
        [r.bilanzsumme_eur, r.eigenkapital_eur, r.umsatz_eur]
    )
    has_gf = bool(r.geschaeftsfuehrer)
    if has_fin or has_gf:
        captcha_solved = True
    print(f"  {r.firmenname}")
    print(f"    Umsatz: {r.umsatz_eur} | EK: {r.eigenkapital_eur} | Bilanz: {r.bilanzsumme_eur}")
    print(f"    GF: {r.geschaeftsfuehrer}")
    print(f"    URL: {r.quelle_url[:80]}")

if captcha_solved:
    print("\nCAPTCHA+Parsing ERFOLGREICH - Finanzdaten gefunden!")
else:
    print("\nCAPTCHA oder Parsing fehlgeschlagen - keine Finanzdaten")
    print("Pruefe die Logs oben fuer Details (Whisper raw / Tesseract raw / CAPTCHA-Versuch)")
