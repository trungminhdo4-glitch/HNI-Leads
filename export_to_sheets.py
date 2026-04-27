from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import gspread

logger = logging.getLogger(__name__)

CREDENTIALS_FILE = Path("credentials.json")
DB_PATH = Path("buyer_leads.db")

HEADERS = [
    "Firmenname",
    "Geschäftsführer",
    "Rechtsform",
    "Sitz",
    "Registernummer",
    "Liquiditäts-Score",
    "Kapitalerhöhung",
    "Gesellschafterwechsel",
    "Meldungen 12M",
    "HR-Link",
    "Entdeckt am",
    "Telefon",
    "Status",
    "Notizen",
    "Letzte Aktivität",
    "Zuletzt aktualisiert",
    "E-Mail",
    "Stammkapital (EUR)",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export buyer_leads.db nach Google Sheets")
    parser.add_argument("--sheet-name", required=True)
    parser.add_argument("--update-only", action="store_true")
    parser.add_argument("--min-score", type=float, default=0.0)
    return parser.parse_args()


def _ensure_credentials() -> None:
    if not CREDENTIALS_FILE.exists():
        print("FEHLER: credentials.json nicht gefunden.")
        print("Anleitung: https://docs.gspread.org/en/latest/oauth2.html#for-bots-using-service-account")
        sys.exit(1)


def _open_or_create_worksheet(sheet_name: str) -> gspread.Worksheet:
    gc = gspread.service_account(filename=str(CREDENTIALS_FILE))
    spreadsheet = gc.open(sheet_name)
    try:
        worksheet = spreadsheet.worksheet("Leads")
    except gspread.WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(title="Leads", rows=2000, cols=30)
    return worksheet


def _fetch_rows(min_score: float) -> list[dict[str, Any]]:
    if not DB_PATH.exists():
        logger.warning("%s nicht gefunden, nichts zu exportieren.", DB_PATH)
        return []
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT
                firmenname,
                geschaeftsfuehrer,
                rechtsform,
                sitz,
                register_nr,
                liquidity_score,
                liquidity_score_json,
                quelle_url,
                entdeckt_am,
                zuletzt_aktualisiert,
                telefon,
                email,
                stammkapital_eur
            FROM buyer_leads
            WHERE liquidity_score >= ?
            ORDER BY liquidity_score DESC, firmenname ASC
            """,
            (min_score,),
        ).fetchall()
    return [dict(row) for row in rows]


def _from_score_json(raw: str) -> dict[str, Any]:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}


def _row_to_sheet_row(row: dict[str, Any]) -> list[Any]:
    meta = _from_score_json(str(row.get("liquidity_score_json") or ""))
    kap_sum = meta.get("kapitalerhoehung_summe")
    kap_str = "Nein"
    if meta.get("kapitalerhoehung_detected"):
        kap_str = f"Ja ({kap_sum})" if kap_sum else "Ja"
    ges_str = "Ja" if meta.get("gesellschafterwechsel_detected") else "Nein"
    last_activity = meta.get("letzte_aktivitaet") or ""
    return [
        row.get("firmenname") or "",
        row.get("geschaeftsfuehrer") or "",
        row.get("rechtsform") or "",
        row.get("sitz") or "",
        row.get("register_nr") or "",
        float(row.get("liquidity_score") or 0.0),
        kap_str,
        ges_str,
        int(meta.get("anzahl_meldungen_12m") or 0),
        row.get("quelle_url") or "",
        row.get("entdeckt_am") or "",
        row.get("telefon") or "",
        "",
        "",
        last_activity,
        row.get("zuletzt_aktualisiert") or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        row.get("email") or "",
        row.get("stammkapital_eur") if row.get("stammkapital_eur") is not None else "",
    ]


def _ensure_headers(ws: gspread.Worksheet) -> None:
    first_row = ws.row_values(1)
    if first_row[: len(HEADERS)] != HEADERS:
        ws.update("A1", [HEADERS], value_input_option="USER_ENTERED")


def _index_by_register(rows: list[list[str]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for idx, row in enumerate(rows, start=2):
        if len(row) < 5:
            continue
        reg = (row[4] or "").strip()
        if reg:
            out[reg] = idx
    return out


def _update_only(ws: gspread.Worksheet, lead_rows: list[list[Any]]) -> tuple[int, int]:
    existing_rows = ws.get_all_values()[1:]
    by_reg = _index_by_register(existing_rows)
    appended = 0
    updated = 0
    for row in lead_rows:
        reg = str(row[4]).strip()
        if not reg:
            continue
        if reg not in by_reg:
            ws.append_row(row, value_input_option="USER_ENTERED")
            appended += 1
            continue
        rnum = by_reg[reg]
        ws.update(f"F{rnum}", [[row[5]]], value_input_option="USER_ENTERED")
        ws.update(f"O{rnum}", [[row[14]]], value_input_option="USER_ENTERED")
        ws.update(f"P{rnum}", [[row[15]]], value_input_option="USER_ENTERED")
        updated += 1
    return appended, updated


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = parse_args()
    _ensure_credentials()
    rows = _fetch_rows(args.min_score)
    ws = _open_or_create_worksheet(args.sheet_name)
    _ensure_headers(ws)
    sheet_rows = [_row_to_sheet_row(row) for row in rows]

    if args.update_only:
        appended, updated = _update_only(ws, sheet_rows)
        logger.info("Update-only abgeschlossen: appended=%d updated=%d", appended, updated)
        return 0

    ws.clear()
    ws.update("A1", [HEADERS], value_input_option="USER_ENTERED")
    if sheet_rows:
        ws.append_rows(sheet_rows, value_input_option="USER_ENTERED")
    logger.info("Voll-Export abgeschlossen: %d Zeilen", len(sheet_rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
