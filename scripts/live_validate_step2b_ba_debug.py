"""STOPP-Follow-up: Detail-HTML per HTTP laden (kein zweiter Playwright-Crawl)."""
import sys

sys.path.insert(0, ".")
from bs4 import BeautifulSoup

from legal_osint_tracker.config.config_loader import get_settings
from legal_osint_tracker.crawlers.bundesanzeiger import BundesanzeigerCrawler
from legal_osint_tracker.models.kuzu_connector import KuzuConnector

db_path = (get_settings().get("kuzu") or {}).get("db_path", "./data/kuzu")
with KuzuConnector(db_path) as db:
    rows = db.run(
        "MATCH (c:Company) RETURN c.quelle_url AS u ORDER BY c.firmenname LIMIT 1", {}
    )
url = (rows[0].get("u") or "").strip() if rows else ""
print("URL:", url[:200])
crawler = BundesanzeigerCrawler(delay_seconds=0, use_playwright=False)
html = ""
if url:
    try:
        html = crawler.get(url)
    except Exception as e:
        print("GET fehlgeschlagen:", repr(e))

out_path = "scripts/debug_ba_detail.html"
with open(out_path, "w", encoding="utf-8", errors="replace") as f:
    f.write(html or "")
print("Gespeichert:", out_path, "Bytes:", len(html or ""))

lines = (html or "").splitlines()
print("\n=== Erste 100 Zeilen (Detail-HTML) ===")
for i, line in enumerate(lines[:100], 1):
    print(f"{i:4}|{line[:200]}")

soup = BeautifulSoup(html or "", "html.parser")
blob = BundesanzeigerCrawler._structural_key_value_blob(soup)
print("\n=== _structural_key_value_blob (erste 2000 Zeichen) ===")
print((blob or "")[:2000])
