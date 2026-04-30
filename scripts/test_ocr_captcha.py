import sys
from pathlib import Path

sys.path.insert(0, ".")

from legal_osint_tracker.crawlers.captcha_solver import solve_image_captcha

img_path = Path("scripts/captcha_image_2.png")
if not img_path.exists():
    print("FEHLER: scripts/captcha_image_2.png nicht gefunden")
    print("Fuehre zuerst scripts/diagnose_captcha_structure.py aus")
    sys.exit(1)

img_bytes = img_path.read_bytes()
print(f"Bild: {img_path} ({len(img_bytes)} bytes)")

result = solve_image_captcha(img_bytes)
print(f"OCR-Ergebnis: {result}")

if result:
    print(f"Laenge: {len(result)} Zeichen")
    print("HINWEIS: Vergleiche manuell mit dem Bild ob die Zeichen stimmen!")
    print(f"  Oeffne: {img_path.absolute()}")
else:
    print("OCR hat nichts erkannt oder Ergebnis war unplausibel")
