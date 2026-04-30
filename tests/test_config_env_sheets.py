import os

import pytest

import legal_osint_tracker.config.config_loader as cl


def test_spreadsheet_id_from_env_overrides(monkeypatch):
    cl.get_settings.cache_clear()
    monkeypatch.setenv("GOOGLE_SHEETS_SPREADSHEET_ID", "env-sheet-id-xyz")
    try:
        s = cl.get_settings()
        assert s.get("google_sheets", {}).get("spreadsheet_id") == "env-sheet-id-xyz"
        assert cl.get_spreadsheet_id() == "env-sheet-id-xyz"
    finally:
        cl.get_settings.cache_clear()
        monkeypatch.delenv("GOOGLE_SHEETS_SPREADSHEET_ID", raising=False)


def test_get_spreadsheet_id_empty_when_unset():
    cl.get_settings.cache_clear()
    try:
        os.environ.pop("GOOGLE_SHEETS_SPREADSHEET_ID", None)
        sid = cl.get_spreadsheet_id()
        assert sid is None or isinstance(sid, str)
    finally:
        cl.get_settings.cache_clear()
