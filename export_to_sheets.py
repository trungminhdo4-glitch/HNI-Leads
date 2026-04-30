from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import gspread

from legal_osint_tracker.config.config_loader import get_buyer_leads_db_path, get_spreadsheet_id
from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.olf_classifier import OLFTier
from legal_osint_tracker.pipelines.olf_export import OLFExporter
from legal_osint_tracker.sqlite_schema import ensure_buyer_leads_hni_profile_columns

logger = logging.getLogger(__name__)

CREDENTIALS_FILE = Path("credentials.json")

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
    parser.add_argument(
        "--mode",
        choices=("leads", "olf"),
        default="leads",
        help="leads: klassischer Firmen-Export; olf: OLF-HOT/WARM/POOL aus DB (Spreadsheet-ID aus Config)",
    )
    parser.add_argument(
        "--sheet-name",
        default="",
        help="Name des Google-Spreadsheets (nur mode=leads)",
    )
    parser.add_argument("--update-only", action="store_true")
    parser.add_argument("--min-score", type=float, default=0.0)
    args = parser.parse_args()
    if args.mode == "leads" and not str(args.sheet_name).strip():
        parser.error("--sheet-name ist bei --mode leads erforderlich")
    return args


def _ensure_credentials() -> None:
    env_c = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if env_c and os.path.isfile(env_c):
        return
    if CREDENTIALS_FILE.exists():
        return
    print("FEHLER: Keine Service-Account-JSON (credentials.json oder GOOGLE_APPLICATION_CREDENTIALS).")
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
    db_path = get_buyer_leads_db_path()
    if not db_path.exists():
        logger.warning("%s nicht gefunden, nichts zu exportieren.", db_path)
        return []
    with sqlite3.connect(db_path) as conn:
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


def _parse_created_at(raw: str | None) -> datetime:
    if not raw:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        return datetime.now(timezone.utc).replace(tzinfo=None)


def _sqlite_row_to_hni(row: dict[str, Any]) -> HNIProfile:
    """Rekonstruiert ein HNIProfile aus einer buyer_leads-Zeile (best effort)."""
    et_raw = (row.get("entity_type") or "juristische_person") or "juristische_person"
    et = str(et_raw).strip()
    if et not in ("juristische_person", "natuerliche_person"):
        et = "juristische_person"
    sources: list[str] = []
    qu = row.get("quelle_url")
    if qu:
        sources.append(str(qu))
    insol = bool(row.get("insolvenz_flag"))
    lux_sig_raw = row.get("luxury_signals")
    luxury_signals: list[str] = []
    if lux_sig_raw:
        try:
            parsed = json.loads(str(lux_sig_raw))
            if isinstance(parsed, list):
                luxury_signals = [str(x) for x in parsed]
        except json.JSONDecodeError:
            pass
    return HNIProfile(
        entity_type=et,  # type: ignore[arg-type]
        name=str(row.get("firmenname") or ""),
        register_nr=row.get("register_nr"),
        liquidity_score=float(row.get("liquidity_score") or 0.0),
        insolvenz_flag=insol,
        kontakt_telefon=row.get("telefon"),
        kontakt_email=row.get("email"),
        impressum_url=str(qu) if qu else None,
        confidence=float(row.get("confidence") or 0.0),
        luxury_score=float(row.get("luxury_score") or 0.0),
        luxury_signals=luxury_signals,
        ba_intent_score=float(row.get("ba_intent_score") or 0.0),
        olf_tier=row.get("olf_tier"),
        exit_value_eur=row.get("exit_value_eur"),
        exit_event=row.get("exit_event"),
        company_affiliation=row.get("company_affiliation"),
        role=row.get("role"),
        hinweis=row.get("hinweis"),
        entity_subtype=row.get("entity_subtype"),
        sources=sources,
        created_at=_parse_created_at(row.get("entdeckt_am")),
    )


def _fetch_olf_rows() -> list[dict[str, Any]]:
    db_path = get_buyer_leads_db_path()
    if not db_path.exists():
        logger.warning("%s nicht gefunden, OLF-Export leer.", db_path)
        return []
    ensure_buyer_leads_hni_profile_columns(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT *
            FROM buyer_leads
            WHERE olf_tier IS NOT NULL AND TRIM(CAST(olf_tier AS TEXT)) != ''
            ORDER BY COALESCE(confidence, -1.0) DESC, firmenname ASC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def _tier_from_db(raw: str | None) -> OLFTier | None:
    if not raw:
        return None
    s = str(raw).strip().upper()
    try:
        return OLFTier(s)
    except ValueError:
        return None


def run_olf_export(*, configure_logging: bool = True) -> int:
    """Exportiert alle buyer_leads mit gesetztem olf_tier in die OLF-Worksheets."""
    if configure_logging:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    _ensure_credentials()
    sid = get_spreadsheet_id()
    if not sid:
        logger.error(
            "OLF-Export: keine Spreadsheet-ID (GOOGLE_SHEETS_SPREADSHEET_ID / google_sheets.spreadsheet_id)."
        )
        return 1
    rows = _fetch_olf_rows()
    pairs: list[tuple[HNIProfile, OLFTier]] = []
    for row in rows:
        t = _tier_from_db(row.get("olf_tier"))
        if t is None or t == OLFTier.DISCARD:
            continue
        pairs.append((_sqlite_row_to_hni(row), t))
    if not pairs:
        logger.info("OLF-Export: keine Zeilen mit klassifiziertem olf_tier.")
        return 0
    counts = OLFExporter().export(pairs, str(sid))
    logger.info("OLF-Reexport abgeschlossen: %s", counts)
    return 0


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


def run_export(
    sheet_name: str, min_score: float, *, update_only: bool = False, configure_logging: bool = True
) -> int:
    """Exportiert ``buyer_leads`` programmatisch (für Pipelines, ohne Prozess-``argv``)."""
    if configure_logging:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    _ensure_credentials()
    rows = _fetch_rows(min_score)
    ws = _open_or_create_worksheet(sheet_name)
    _ensure_headers(ws)
    sheet_rows = [_row_to_sheet_row(row) for row in rows]

    if update_only:
        appended, updated = _update_only(ws, sheet_rows)
        logger.info("Update-only abgeschlossen: appended=%d updated=%d", appended, updated)
        return 0

    ws.clear()
    ws.update("A1", [HEADERS], value_input_option="USER_ENTERED")
    if sheet_rows:
        ws.append_rows(sheet_rows, value_input_option="USER_ENTERED")
    logger.info("Voll-Export abgeschlossen: %d Zeilen", len(sheet_rows))
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = parse_args()
    if args.mode == "olf":
        return run_olf_export(configure_logging=False)
    return run_export(
        str(args.sheet_name).strip(),
        float(args.min_score),
        update_only=bool(args.update_only),
        configure_logging=False,
    )


if __name__ == "__main__":
    raise SystemExit(main())
