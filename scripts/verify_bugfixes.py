"""
Verifiziert Bugfix-Stand: Sheet-Scores, MA-Listing-Preise (Kùzu), Company.quelle_url.

Voraussetzung: .env mit Google Sheets + Kùzu-Pfad (optional; Kùzu-/Sheet-Teile werden bei Fehler übersprungen).

  python -m scripts.verify_bugfixes
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from legal_osint_tracker.logging_setup import ensure_project_file_logging


def main() -> None:
    ensure_project_file_logging()
    ap = argparse.ArgumentParser(description="Bugfix-Verifikation")
    ap.add_argument(
        "--reset-graph",
        action="store_true",
        help="Bei Legacy-Kùzu-Schema graph.kuzu löschen und neu aufbauen",
    )
    cli = ap.parse_args()
    from legal_osint_tracker.config.config_loader import get_settings
    from legal_osint_tracker.integrations.google_sheets import get_leads_worksheet
    from legal_osint_tracker.integrations.sheet_rate_limiter import default_sheet_rate_limiter

    gs = get_settings()
    title = (gs.get("google_sheets") or {}).get("leads_worksheet") or "Leads"

    print("=== BUG 1: Score-Format (Sheet) ===")
    try:
        _, ws = get_leads_worksheet(title)
        default_sheet_rate_limiter.wait_if_needed()
        rows = ws.get_all_values(value_render_option="UNFORMATTED_VALUE") or []
        if not rows:
            print("  (keine Zeilen)")
        else:
            header = rows[0]
            score_col = next(
                (i for i, h in enumerate(header) if "liquidit" in str(h).lower() and "score" in str(h).lower()),
                None,
            )
            if score_col is None:
                score_col = next((i for i, h in enumerate(header) if "score" in str(h).lower()), None)
            if score_col is None:
                print("  Keine Score-Spalte gefunden.")
            else:
                ok = True
                for row in rows[1:]:
                    if score_col >= len(row):
                        continue
                    raw = row[score_col]
                    if raw is None or raw == "":
                        continue
                    firma = str(row[0] if row else "?")
                    if isinstance(raw, (int, float)):
                        fval = float(raw)
                        if fval > 100:
                            print(f"  WARN {firma}: Score {fval} sehr hoch")
                            ok = False
                        continue
                    val = str(raw).strip()
                    if not val:
                        continue
                    if "." not in val and val not in ("0", "0.0000"):
                        print(f"  WARN {firma}: Score {val!r} ohne Punkt")
                        ok = False
                    try:
                        fval = float(val.replace(",", "."))
                        if fval > 100:
                            print(f"  WARN {firma}: Score {fval} sehr hoch")
                            ok = False
                    except ValueError:
                        print(f"  WARN {firma}: Score {val!r} nicht numerisch")
                        ok = False
                print("  OK" if ok else "  Prüfung mit Warnungen")
    except Exception as e:
        print(f"  Sheet übersprungen: {e}")

    print("\n=== BUG 2: MA-Listing Preise (Kùzu) ===")
    try:
        from legal_osint_tracker.models.kuzu_connector import KuzuConnector

        db_path = (gs.get("kuzu") or {}).get("db_path", "./data/kuzu")
        with KuzuConnector(db_path, reset_graph=bool(cli.reset_graph)) as conn:
            mrows = conn.run(
                """
                MATCH (m:MAListing)
                RETURN m.titel AS t, m.kaufpreis_min AS kmin, m.kaufpreis_max AS kmax
                LIMIT 8
                """
            ) or []
        bad = 0
        for r in mrows:
            t = str(r.get("t") or "")[:50]
            kmin, kmax = r.get("kmin"), r.get("kmax")
            for label, v in (("min", kmin), ("max", kmax)):
                if v is None:
                    continue
                fv = float(v) if hasattr(v, "item") else float(v)
                if fv > 1_000_000_000:
                    print(f"  WARN {t}: {label}={fv} sehr groß")
                    bad += 1
            s = f"{kmin}–{kmax}"
            for d in re.findall(r"\d{8}", s):
                if 2000 <= int(d[4:8]) <= 2099 or 2000 <= int(d[0:4]) <= 2099:
                    print(f"  WARN {t}: 8-stellig wie Datum in {s!r}")
                    bad += 1
        if not mrows:
            print("  (keine MAListing-Knoten)")
        elif bad == 0:
            print("  Stichprobe ohne offensichtliche Datums-Preise.")
        for r in mrows[:5]:
            print(f"   {str(r.get('t'))[:60]!r}: {r.get('kmin')} – {r.get('kmax')}")
    except Exception as e:
        print(f"  Kùzu MAListing übersprungen: {e}")

    print("\n=== BUG 3: quelle_url (Kùzu Company) ===")
    try:
        from legal_osint_tracker.models.kuzu_connector import KuzuConnector

        db_path = (gs.get("kuzu") or {}).get("db_path", "./data/kuzu")
        with KuzuConnector(db_path, reset_graph=bool(cli.reset_graph)) as conn:
            crows = conn.run(
                """
                MATCH (c:Company)
                RETURN c.firmenname AS n, c.quelle_url AS u
                LIMIT 15
                """
            ) or []
        with_url = sum(1 for r in crows if str(r.get("u") or "").strip())
        print(f"  Stichprobe {len(crows)} Firmen, mit quelle_url: {with_url}")
        for r in crows[:5]:
            print(f"   {str(r.get('n'))[:50]!r} -> {str(r.get('u') or '')[:70]!r}")
    except Exception as e:
        print(f"  Kùzu Company übersprungen: {e}")

    print("\n=== Fertig ===")


if __name__ == "__main__":
    main()
