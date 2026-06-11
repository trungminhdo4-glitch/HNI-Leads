"""
Pipeline-Lauf #3: Leads-Blatt leeren, Demo seeden, volle Pipeline, Verifikationsbericht.

Ausführung vom Projekt-Root:
  python -m scripts.verify_pipeline_3
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from legal_osint_tracker.logging_setup import ensure_project_file_logging

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("verify_pipeline_3")


def _clear_leads_worksheet() -> str:
    from legal_osint_tracker.config.config_loader import get_settings
    from legal_osint_tracker.integrations.google_sheets import get_leads_worksheet
    from legal_osint_tracker.integrations.sheet_rate_limiter import default_sheet_rate_limiter

    gs = get_settings().get("google_sheets") or {}
    title = gs.get("leads_worksheet") or "Leads"
    _, ws = get_leads_worksheet(title)
    default_sheet_rate_limiter.wait_if_needed()
    ws.clear()
    log.info("Worksheet %r vollständig geleert (clear).", title)
    return title


def _sheet_report(title: str) -> dict:
    from gspread.utils import rowcol_to_a1

    from legal_osint_tracker.integrations.google_sheets import get_leads_worksheet
    from legal_osint_tracker.integrations.sheet_rate_limiter import default_sheet_rate_limiter
    from legal_osint_tracker.pipelines.lead_sheet import DEMO_COMPANY_REGISTER_NR, LEAD_COLUMNS

    _, ws = get_leads_worksheet(title)
    default_sheet_rate_limiter.wait_if_needed()
    r1 = ws.get(f"A1:{rowcol_to_a1(1, 26)}") or [[]]
    row0 = list(r1[0]) if r1 and r1[0] else []
    while len(row0) < 26:
        row0.append("")

    head = [str(x or "").strip() for x in row0[: len(LEAD_COLUMNS)]]
    tail_a_y = [str(x or "").strip() for x in row0[len(LEAD_COLUMNS) : 25]]
    z1 = str(row0[25] or "").strip()

    header_ok = head == LEAD_COLUMNS
    tail_empty = not any(tail_a_y)
    ts_in_header = any(_looks_iso_ts(x) for x in head)

    all_vals = ws.get_all_values() or []
    n_data = max(0, len(all_vals) - 1)

    hmap = {h: i for i, h in enumerate(LEAD_COLUMNS)}
    reg_i = hmap.get("register_nr", 1)
    score_i = hmap.get("liquiditaet_score", 3)
    firm_i = hmap.get("Firma", 0)
    not_i = hmap.get("Notizen", 11)

    demo_scores: list[tuple[float, str, str]] = []
    nexxt_notes: list[str] = []
    demo_notiz_ok = 0
    demo_notiz_missing = 0
    real_with_demo_tag = 0

    for r in all_vals[1:]:
        if len(r) < len(LEAD_COLUMNS):
            r = r + [""] * (len(LEAD_COLUMNS) - len(r))
        reg = (r[reg_i] if reg_i < len(r) else "").strip()
        firm = (r[firm_i] if firm_i < len(r) else "").strip()
        score_s = (r[score_i] if score_i < len(r) else "").strip()
        notiz = (r[not_i] if not_i < len(r) else "").strip()
        try:
            score_f = float(score_s.replace(",", ".")) if score_s else 0.0
        except ValueError:
            score_f = 0.0
        if reg in DEMO_COMPANY_REGISTER_NR:
            demo_scores.append((score_f, reg, firm))
            if "DEMO" in notiz.upper():
                demo_notiz_ok += 1
            else:
                demo_notiz_missing += 1
        else:
            if "DEMO" in notiz.upper() and reg and not reg.startswith("MLIST-"):
                real_with_demo_tag += 1
        if reg.startswith("MLIST-") and "nexxt-change" in notiz.lower():
            nexxt_notes.append(notiz[:220])

    demo_scores.sort(key=lambda x: -x[0])
    bad_price = [n for n in nexxt_notes if re.search(r"\d{7,8}", n) and "24042026" in n]

    return {
        "header_ok": header_ok,
        "tail_a_y_empty": tail_empty,
        "timestamp_in_header_cells": ts_in_header,
        "z1_preview": z1[:80] + ("…" if len(z1) > 80 else ""),
        "row0_head": head,
        "n_data_rows": n_data,
        "demo_scores_sorted": demo_scores,
        "demo_notiz_ok": demo_notiz_ok,
        "demo_notiz_missing": demo_notiz_missing,
        "real_rows_with_demo_in_notiz": real_with_demo_tag,
        "nexxt_sample_notes": nexxt_notes[:8],
        "nexxt_bad_price_hints": bad_price,
    }


def _looks_iso_ts(s: str) -> bool:
    s = (s or "").strip()
    return len(s) >= 16 and bool(re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", s))


def _kuzu_ba_financials(*, reset_graph: bool = False) -> tuple[list[dict], str | None]:
    """Firmen mit Bundesanzeiger-URL: Umsatz/EK aus Kùzu."""
    from legal_osint_tracker.config.config_loader import get_settings
    from legal_osint_tracker.models.kuzu_connector import KuzuConnector
    from legal_osint_tracker.pipelines.lead_sheet import DEMO_COMPANY_REGISTER_NR

    db_path = (get_settings().get("kuzu") or {}).get("db_path", "./data/kuzu")
    rows_out: list[dict] = []
    snippet: str | None = None
    try:
        with KuzuConnector(db_path, reset_graph=reset_graph) as db:
            rows = db.run(
                """
                MATCH (c:Company)
                RETURN c.firmenname AS firmenname,
                       c.register_nr AS register_nr,
                       c.quelle_url AS quelle_url,
                       c.umsatz_eur AS umsatz_eur,
                       c.eigenkapital_eur AS eigenkapital_eur
                LIMIT 800
                """
            ) or []
    except Exception as e:
        return [], f"Kùzu-Fehler: {e}"

    for row in rows:
        url = str(row.get("quelle_url") or "")
        if "bundesanzeiger.de" not in url.lower():
            continue
        reg = str(row.get("register_nr") or "").strip()
        if reg in DEMO_COMPANY_REGISTER_NR:
            continue
        u = row.get("umsatz_eur")
        ek = row.get("eigenkapital_eur")
        if hasattr(u, "item"):
            try:
                u = u.item()
            except Exception:
                u = None
        if hasattr(ek, "item"):
            try:
                ek = ek.item()
            except Exception:
                ek = None
        rows_out.append(
            {
                "firmenname": str(row.get("firmenname") or "")[:60],
                "register_nr": reg,
                "umsatz_eur": u,
                "eigenkapital_eur": ek,
                "quelle_url": url[:500],
            }
        )

    all_fin_empty = bool(rows_out) and all(
        (r.get("umsatz_eur") is None or float(r["umsatz_eur"] or 0) == 0)
        and (r.get("eigenkapital_eur") is None or float(r["eigenkapital_eur"] or 0) == 0)
        for r in rows_out
    )
    if all_fin_empty:
        try:
            from legal_osint_tracker.crawlers.bundesanzeiger import BundesanzeigerCrawler

            c = BundesanzeigerCrawler(headless=True, debug=False, use_playwright=False)
            detail_url = next((r["quelle_url"] for r in rows_out if r.get("quelle_url")), "")
            if detail_url and "bundesanzeiger.de" in detail_url.lower():
                html = c.get(detail_url)
                snippet = f"GET detail {detail_url[:120]}…\n" + (html or "")[:3000].replace("\n", " ")
            else:
                html = c.get(
                    "https://www.bundesanzeiger.de/pub/de/suche",
                    params={"suchbegriff": "Berlin", "dokumenttyp": "Jahresabschlüsse"},
                )
                snippet = (html or "")[:3000].replace("\n", " ")
        except Exception as e:
            snippet = f"Snippet-Fetch fehlgeschlagen: {e}"

    return rows_out, snippet


def main() -> None:
    import os

    ensure_project_file_logging()
    ap = argparse.ArgumentParser(description="Pipeline #3 Verifikation")
    ap.add_argument(
        "--reset-graph",
        action="store_true",
        help="Bei Legacy-Kùzu-Schema graph.kuzu löschen und neu aufbauen (KuzuConnector)",
    )
    args = ap.parse_args()

    os.chdir(ROOT)
    from legal_osint_tracker.pipelines.lead_sheet import LEAD_COLUMNS

    _clear_leads_worksheet()

    log.info("=== seed_demo_data ===")
    from scripts.seed_demo_data import main as seed_main

    seed_main(reset_graph=bool(args.reset_graph))

    log.info("=== run_full_pipeline ===")
    from legal_osint_tracker.pipelines.main_pipeline import run_full_pipeline

    if args.reset_graph:
        res = run_full_pipeline({"kuzu": {"reset_graph": True}})
    else:
        res = run_full_pipeline()
    log.info("PipelineResult: %s", res)

    from legal_osint_tracker.config.config_loader import get_settings

    gs = get_settings()
    title = (gs.get("google_sheets") or {}).get("leads_worksheet") or "Leads"
    rep = _sheet_report(title)
    ba_rows, ba_snippet = _kuzu_ba_financials(reset_graph=bool(args.reset_graph))

    print()
    print("========== PIPELINE-LAUF #3 — VERIFIKATION ==========")
    print()
    print("## 1) Header-Zeile (A1:M1 = LEAD_COLUMNS), A–Y ohne Müll, Z1 Login")
    print(f"   header_exakt_LEAD_COLUMNS: {rep['header_ok']}")
    print(f"   spalten_N1_Y1_leer:        {rep['tail_a_y_empty']}")
    print(f"   iso_timestamp_in_A_M:     {rep['timestamp_in_header_cells']}")
    print(f"   Z1_preview:                {rep['z1_preview']!r}")
    if not rep["header_ok"]:
        print(f"   erwartet: {LEAD_COLUMNS}")
        print(f"   ist:      {rep['row0_head']}")

    print()
    print("## 2) Demo-Scores (Charlottenburg HRB 200002 B vs Kreuzberg HRB 200007 B)")
    ds = rep["demo_scores_sorted"]
    top3 = ds[:3]
    bot3 = ds[-3:] if len(ds) >= 3 else ds
    char = next((x for x in ds if x[1] == "HRB 200002 B"), None)
    kreuz = next((x for x in ds if x[1] == "HRB 200007 B"), None)
    print(f"   Charlottenburg (200002): {char}")
    print(f"   Kreuzberg Design (200007): {kreuz}")
    if char and kreuz:
        print(f"   charlottenburg > kreuzberg: {char[0] > kreuz[0]}")
    print("   Top-3 Demo (Score, register_nr, Firma):")
    for t in top3:
        print(f"      {t[0]:.4f}  {t[1]}  {t[2][:50]}")
    print("   Bottom-3 Demo:")
    for t in bot3:
        print(f"      {t[0]:.4f}  {t[1]}  {t[2][:50]}")

    print()
    print("## 3) nexxt-change — Notizen-Spalte (Preis-Fragmente)")
    if rep["nexxt_sample_notes"]:
        for n in rep["nexxt_sample_notes"]:
            print(f"   {n}")
    else:
        print("   (keine nexxt-change-Zeilen mit MLIST in diesem Lauf)")
    print(f"   verdaechtige_24042026_Patterns: {len(rep['nexxt_bad_price_hints'])}")

    print()
    print("## 4) Bundesanzeiger — echte Firmen (nicht Demo), Kùzu Umsatz/EK")
    if not ba_rows:
        print("   (keine Company mit bundesanzeiger.de in quelle_url gefunden)")
    else:
        for r in ba_rows[:12]:
            print(
                f"   {r['register_nr']!r}  Umsatz={r['umsatz_eur']}  EK={r['eigenkapital_eur']}  {r['firmenname']!r}"
            )
        if len(ba_rows) > 12:
            print(f"   … +{len(ba_rows) - 12} weitere")
    if ba_snippet:
        print("   HTML/Stub-Snippet (wenn alle BA-Kennzahlen leer)[:3000]:")
        print("   ", ba_snippet[:3000])

    print()
    print("## 5) Sheet: Datenzeilen (ohne Kopfzeile)")
    print(f"   anzahl_datenzeilen: {rep['n_data_rows']}")

    print()
    print("## 6) DEMO-Markierung in Notizen")
    print(f"   demo_zeilen_mit_DEMO:     {rep['demo_notiz_ok']}")
    print(f"   demo_ohne_DEMO:          {rep['demo_notiz_missing']}")
    print(f"   echte_Firmen_mit_DEMO:   {rep['real_rows_with_demo_in_notiz']}  (soll 0 sein)")
    print()
    print("========== ENDE ==========")


if __name__ == "__main__":
    main()
