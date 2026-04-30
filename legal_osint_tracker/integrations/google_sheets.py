"""
Google Sheets über gspread (Service Account).

Erwartet:
- GOOGLE_SHEETS_SPREADSHEET_ID in .env (oder settings.yaml, .env hat Vorrang)
- GOOGLE_APPLICATION_CREDENTIALS = Pfad zur JSON-Datei (Google Cloud IAM)
"""
from __future__ import annotations

import logging
import os
from typing import Any, List, Optional

import gspread

from legal_osint_tracker.config.config_loader import get_settings, get_spreadsheet_id
from legal_osint_tracker.integrations.sheet_rate_limiter import default_sheet_rate_limiter

logger = logging.getLogger(__name__)


def _sheet_write_wait() -> None:
    default_sheet_rate_limiter.wait_if_needed()


def spreadsheet_id() -> Optional[str]:
    """Öffentlich nutzbare ID aus der zentralen Konfiguration."""
    return get_spreadsheet_id()


def get_sheets_client() -> gspread.Client:
    """
    Authentifizierter gspread-Client.
    Nutzt GOOGLE_APPLICATION_CREDENTIALS bzw. google_sheets.credentials_path, falls die Datei existiert.
    """
    settings = get_settings().get("google_sheets") or {}
    raw = settings.get("credentials_path") or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "") or ""
    p = str(raw).strip()
    if p and os.path.isfile(p):
        return gspread.service_account(filename=p)
    return gspread.service_account()


# Versteckte Testzelle (für Verbindungscheck; muss in Standard-Blättern ≤26 Spalten liegen, nicht Z1/Login-Metadaten)
_SHEET_CONNECTION_TEST_CELL = "Y1"


def test_connection(worksheet_title: Optional[str] = None) -> bool:
    """
    Öffnet das Leads-Worksheet, schreibt in AA1, liest zurück, löscht wieder.
    True bei Erfolg. Bei False: GOOGLE_APPLICATION_CREDENTIALS, Sheet-Freigabe, SPREADSHEET_ID prüfen.
    """
    try:
        mark = "_cursor_conn_ok_"
        update_a1(worksheet_title, _SHEET_CONNECTION_TEST_CELL, mark)
        if read_a1(worksheet_title, _SHEET_CONNECTION_TEST_CELL) != mark:
            return False
        return True
    except Exception as e:
        creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
        logger.error(
            "Google-Sheets test_connection fehlgeschlagen: %s (GOOGLE_APPLICATION_CREDENTIALS=%r)",
            e,
            creds[:80] if creds else "",
        )
        return False
    finally:
        try:
            update_a1(worksheet_title, _SHEET_CONNECTION_TEST_CELL, "")
        except Exception:
            pass


def open_workbook() -> gspread.Spreadsheet:
    """Öffnet das in der Config hinterlegte Spreadsheet; wirft, wenn ID fehlt."""
    sid = get_spreadsheet_id()
    if not sid:
        raise ValueError(
            "Kein Spreadsheet konfiguriert. Setze GOOGLE_SHEETS_SPREADSHEET_ID in .env "
            "oder google_sheets.spreadsheet_id in settings.yaml."
        )
    gc = get_sheets_client()
    return gc.open_by_key(sid)


def _resolve_worksheet(
    sh: gspread.Spreadsheet, worksheet_title: Optional[str]
) -> gspread.Worksheet:
    if worksheet_title:
        try:
            return sh.worksheet(worksheet_title)
        except gspread.exceptions.WorksheetNotFound:
            logger.warning("Worksheet %r nicht gefunden — nutze erstes Blatt.", worksheet_title)
    return sh.sheet1


def get_leads_worksheet(worksheet_title: Optional[str] = None) -> tuple[gspread.Spreadsheet, gspread.Worksheet]:
    sh = open_workbook()
    gs = get_settings().get("google_sheets") or {}
    title = worksheet_title if worksheet_title is not None else gs.get("leads_worksheet")
    ws = _resolve_worksheet(sh, title)
    return sh, ws


def read_a1(worksheet_title: Optional[str], cell: str) -> str:
    _, ws = get_leads_worksheet(worksheet_title)
    v = ws.acell(cell).value
    return (v or "").strip()


def update_a1(worksheet_title: Optional[str], cell: str, value: str) -> None:
    _, ws = get_leads_worksheet(worksheet_title)
    _sheet_write_wait()
    ws.update_acell(cell, value)


def read_worksheet_records(
    worksheet_title: Optional[str] = None,
    *,
    expected_headers: Optional[List[str]] = None,
) -> List[dict[str, Any]]:
    """
    Alle Datenzeilen als Dicts (Kopfzeile = Schlüssel).

    ``expected_headers``: vermeidet gspread-Fehler bei doppelten Spaltennamen
    in Zeile 1 (z. B. manuell duplizierte „Status“-Spalten).
    """
    sh = open_workbook()
    ws = _resolve_worksheet(sh, worksheet_title)
    if expected_headers:
        return ws.get_all_records(expected_headers=expected_headers)
    return ws.get_all_records()


def update_column_by_header(
    worksheet_title: Optional[str],
    header_name: str,
    values: List[str],
    *,
    start_data_row: int = 2,
) -> None:
    """
    Schreibt eine Spalte nach Kopfzeilen-Name (legt Spalte an, falls fehlt).
    values[i] → Zeile start_data_row + i.
    """
    sh = open_workbook()
    ws = _resolve_worksheet(sh, worksheet_title)
    headers = ws.row_values(1)
    if not headers:
        _sheet_write_wait()
        ws.update_cell(1, 1, "Firma")
        headers = ws.row_values(1)
    if header_name not in headers:
        new_col = len(headers) + 1
        _sheet_write_wait()
        ws.update_cell(1, new_col, header_name)
        headers = ws.row_values(1)
    col_idx = headers.index(header_name) + 1
    cells = [gspread.Cell(start_data_row + i, col_idx, val) for i, val in enumerate(values)]
    if cells:
        _sheet_write_wait()
        ws.update_cells(cells, value_input_option="USER_ENTERED")
    logger.info("Sheets: Spalte %r mit %d Zelle(n) aktualisiert", header_name, len(cells))


def append_rows(
    worksheet_name: str,
    rows: List[List[Any]],
    value_input_option: str = "USER_ENTERED",
) -> None:
    """
    Hängt Zeilen an ein Arbeitsblatt an (Batch für Exporte/Pipelines).
    """
    if not rows:
        return
    sh = open_workbook()
    try:
        ws = sh.worksheet(worksheet_name)
    except gspread.exceptions.WorksheetNotFound:
        ws = sh.add_worksheet(title=worksheet_name, rows=1000, cols=20)
    _sheet_write_wait()
    ws.append_rows(rows, value_input_option=value_input_option)
    logger.info("Sheets: %d Zeile(n) nach %r angehängt", len(rows), worksheet_name)
