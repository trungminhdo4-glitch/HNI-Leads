#!/usr/bin/env python3
"""verify_sheets_status.py — Google Sheets HNI_Leads, OLF_WARM, OLF_POOL Status."""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from legal_osint_tracker.integrations.google_sheets import get_sheets_client
from legal_osint_tracker.config.config_loader import get_spreadsheet_id


def main() -> int:
    sid = get_spreadsheet_id()
    if not sid:
        print("SHEETS STATUS: NOT CONFIGURED (keine Spreadsheet-ID)")
        return 0

    try:
        gc = get_sheets_client()
        sh = gc.open_by_key(sid)
    except Exception as e:
        print(f"SHEETS STATUS: ERROR — {e}")
        return 1

    expected_tabs = ["HNI_Leads", "OLF_WARM", "OLF_POOL"]
    results = {}
    for tab_name in expected_tabs:
        try:
            ws = sh.worksheet(tab_name)
            all_rows = ws.get_all_values()
            data_rows = len(all_rows) - 1 if all_rows else 0
            headers = all_rows[0][:5] if all_rows else []
            results[tab_name] = {
                "exists": True,
                "data_rows": data_rows,
                "headers": headers,
            }
        except Exception:
            results[tab_name] = {"exists": False}

    print("SHEETS STATUS")
    print(f"  Spreadsheet ID: {sid[:20]}...")
    for name, info in results.items():
        if info["exists"]:
            print(f"  {name}: {info['data_rows']} Zeilen, headers={info['headers']}")
        else:
            print(f"  {name}: NOT FOUND")

    if all(info["exists"] for info in results.values()):
        print("\nRESULT: PASS — Alle Tabs vorhanden")
        return 0
    else:
        print("\nRESULT: PARTIAL — Einige Tabs fehlen")
        return 1


if __name__ == "__main__":
    sys.exit(main())
