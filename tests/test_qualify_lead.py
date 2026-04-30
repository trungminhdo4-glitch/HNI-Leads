from datetime import date, datetime, UTC
from unittest.mock import patch

from legal_osint_tracker.models.entities import CompanyRecord
from legal_osint_tracker.pipelines.lead_sheet import qualify_lead


def _company() -> CompanyRecord:
    return CompanyRecord(
        firmenname="Muster Immobilien GmbH",
        register_nr="HRB 1",
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="AG",
        status="aktiv",
        letzte_eintragung_datum=date(2024, 1, 1),
        quelle_url="x",
        abfrage_timestamp=datetime.now(UTC),
    )


def test_qualify_green_when_all_signals():
    with patch(
        "legal_osint_tracker.pipelines.lead_sheet._fetch_kuzu_company_status",
        return_value="aktiv",
    ):
        r = qualify_lead(
            _company(),
            sheet_row={"Umsatz": "6000000", "Branche": "Immobilien"},
        )
    assert "🟢" in r["ampel"]


def test_qualify_red_when_deleted():
    c = CompanyRecord(
        firmenname="Alpha Logistik GmbH",
        register_nr="HRB 9",
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="AG",
        status="aktiv",
        letzte_eintragung_datum=date(2024, 1, 1),
        quelle_url="x",
        abfrage_timestamp=datetime.now(UTC),
    )
    with patch(
        "legal_osint_tracker.pipelines.lead_sheet._fetch_kuzu_company_status",
        return_value="geloescht",
    ):
        r = qualify_lead(c, sheet_row={})
    assert "🔴" in r["ampel"]
