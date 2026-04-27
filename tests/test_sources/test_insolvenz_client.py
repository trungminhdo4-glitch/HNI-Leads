"""Unit-Tests InsolvenzClient (kein Netzwerk)."""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

import pandas as pd
import pytest

from legal_osint_tracker.models.entities import InsolvenzLead
from legal_osint_tracker.sources.insolvenz_client import InsolvenzClient

def _sample_parsed_row() -> dict:
    return {
        "insolvency_court": "Amtsgericht Berlin",
        "court_file_number": "IN 12 IK",
        "court_file_number_2": "",
        "name_debtor": "Beispiel GmbH",
        "domicile_debtor": "Berlin",
        "subject": "Eröffnung des Insolvenzverfahrens",
        "registration_court": "Amtsgericht Charlottenburg",
        "register_type": "HRB",
        "register_number": "123456",
        "registered": True,
        "state_abbr": "BE",
        "insolvency_court_abbr": "BER",
        "court_file_number_year": "26",
        "date": "2026-04-01",
        "time": "10:00:00",
        "url": "https://test.invalid/gerichte/foo.htm",
        "scraped_text": "Insolvenzverwalter: Dr. Max Mustermann\nTelefon: 030 123456",
    }


def test_get_recent_berlin_empty_dataframe_logs_warning(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("WARNING")
    empty = pd.DataFrame()
    with patch(
        "legal_osint_tracker.sources.insolvenz_client._invoke_insol_proc_scr",
        return_value=empty,
    ):
        out = InsolvenzClient().get_recent_berlin(days_back=7, register_types=["HRB"])
    assert out == []
    assert any("kein DataFrame" in r.message for r in caplog.records)


def test_get_recent_berlin_one_lead() -> None:
    raw = pd.DataFrame(
        {
            "scrape_date": [date.today()],
            "registry": ["HRB"],
            "url": ["https://x/y.htm"],
            "href": ["h"],
            "scraped_html": ["<html/>"],
        }
    )
    parsed = pd.DataFrame([_sample_parsed_row()])

    with patch(
        "legal_osint_tracker.sources.insolvenz_client._invoke_insol_proc_scr",
        return_value=raw,
    ):
        with patch(
            "legal_osint_tracker.sources.insolvenz_client.insol_proc_scrpar",
            return_value=parsed,
        ):
            leads = InsolvenzClient().get_recent_berlin(days_back=14, register_types=["HRB"])

    assert len(leads) == 1
    assert isinstance(leads[0], InsolvenzLead)
    assert leads[0].firmenname == "Beispiel GmbH"
    assert leads[0].register_nr == "HRB 123456"
    assert leads[0].insolvenzgericht == "Amtsgericht Berlin"
    assert leads[0].datum == date(2026, 4, 1)
    assert leads[0].insolvenzverwalter
    assert "Mustermann" in (leads[0].insolvenzverwalter or "")


def test_get_recent_berlin_missing_optional_columns_defaults() -> None:
    row = _sample_parsed_row()
    row["name_debtor"] = ""
    row["insolvency_court"] = ""
    row["subject"] = ""
    parsed = pd.DataFrame([row])

    raw = pd.DataFrame([{"url": "u", "scraped_html": "x"}])
    with patch(
        "legal_osint_tracker.sources.insolvenz_client._invoke_insol_proc_scr",
        return_value=raw,
    ):
        with patch(
            "legal_osint_tracker.sources.insolvenz_client.insol_proc_scrpar",
            return_value=parsed,
        ):
            leads = InsolvenzClient().get_recent_berlin(register_types=["HRA"])

    assert len(leads) == 1
    assert leads[0].firmenname == "Unbekannt"
    assert leads[0].insolvenzgericht == "unbekannt"
    assert leads[0].verfahrensart == "Insolvenzverfahren"


def test_insol_proc_scrpar_failure_returns_empty(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("ERROR")
    raw = pd.DataFrame([{"url": "u", "scraped_html": "bad"}])
    with patch(
        "legal_osint_tracker.sources.insolvenz_client._invoke_insol_proc_scr",
        return_value=raw,
    ):
        with patch(
            "legal_osint_tracker.sources.insolvenz_client.insol_proc_scrpar",
            side_effect=ValueError("parse failed"),
        ):
            out = InsolvenzClient().get_recent_berlin(register_types=["HRB"])
    assert out == []
