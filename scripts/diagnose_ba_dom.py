"""
Usage: python scripts/diagnose_ba_dom.py --company "Muster GmbH"

Zeigt HTTP-Status, Content-Type, welche Selektoren treffen, erste 300 Zeichen pro Treffer.
"""

from __future__ import annotations

import argparse
from urllib.parse import quote_plus

import requests
from bs4 import BeautifulSoup

from legal_osint_tracker.sources.bundesanzeiger_client import FALLBACK_SELECTORS

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def main() -> int:
    p = argparse.ArgumentParser(description="Bundesanzeiger-Suchseite: Selektor-Diagnose")
    p.add_argument("--company", required=True, help="Firmenname für Volltextsuche")
    args = p.parse_args()
    name = str(args.company).strip()
    url = (
        "https://www.bundesanzeiger.de/pub/de/suchergebnis"
        f"?fulltext={quote_plus(name)}&kategorie=&zeitraum="
    )
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": DEFAULT_UA,
            "Accept-Language": "de-DE,de;q=0.9",
            "Accept": "text/html,application/xhtml+xml",
        }
    )
    try:
        resp = session.get(url, timeout=20)
        ct = (resp.headers.get("Content-Type") or "").split(";")[0].strip()
        print(f"Status: {resp.status_code} | Content-Type: {ct}")
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for sel in FALLBACK_SELECTORS:
            elements = soup.select(sel)
            hit = len(elements)
            ok = " OK" if hit else ""
            print(f"Selector {sel!r}    -> {hit} Treffer{ok}")
            if hit:
                for i, el in enumerate(elements[:3]):
                    t = el.get_text(separator=" ", strip=True)
                    preview = (t[:300] + "...") if len(t) > 300 else t
                    print(f"  [{i}] {ascii(preview)}")
        return 0
    except Exception as exc:
        print(f"Fehler: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
