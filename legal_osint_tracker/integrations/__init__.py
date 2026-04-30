"""Externe Dienste (z. B. Google Sheets)."""

from legal_osint_tracker.integrations.google_sheets import (
    append_rows,
    get_leads_worksheet,
    get_sheets_client,
    open_workbook,
    read_a1,
    read_worksheet_records,
    spreadsheet_id,
    test_connection,
    update_a1,
    update_column_by_header,
)

__all__ = [
    "append_rows",
    "get_leads_worksheet",
    "get_sheets_client",
    "open_workbook",
    "read_a1",
    "read_worksheet_records",
    "spreadsheet_id",
    "test_connection",
    "update_a1",
    "update_column_by_header",
]
