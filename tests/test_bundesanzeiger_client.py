from __future__ import annotations

import sys
from contextlib import contextmanager
from datetime import date, datetime
from types import ModuleType
from unittest.mock import MagicMock, patch

from legal_osint_tracker.models.entities import AnnouncementRecord
from legal_osint_tracker.sources.bundesanzeiger_client import (
    BundesanzeigerClient,
    extract_betrag,
)


@contextmanager
def _fake_deutschland_bundesanzeiger():
    """Stub ``deutschland.bundesanzeiger`` für Tests ohne PyPI-Paket ``deutschland``."""
    root = ModuleType("deutschland")
    ba_mod = ModuleType("deutschland.bundesanzeiger")
    prev_root = sys.modules.get("deutschland")
    prev_ba = sys.modules.get("deutschland.bundesanzeiger")
    sys.modules["deutschland"] = root
    sys.modules["deutschland.bundesanzeiger"] = ba_mod
    try:
        yield ba_mod
    finally:
        if prev_root is None:
            sys.modules.pop("deutschland", None)
        else:
            sys.modules["deutschland"] = prev_root
        if prev_ba is None:
            sys.modules.pop("deutschland.bundesanzeiger", None)
        else:
            sys.modules["deutschland.bundesanzeiger"] = prev_ba


def test_extract_betrag_max_german() -> None:
    t = "Bekanntmachung über eine Kapitalerhöhung von EUR 1.000,00 und EUR 2.500.000,00."
    v = extract_betrag(t)
    assert v == 2_500_000.0


def test_extract_betrag_eur_prefix() -> None:
    t = "Forderung EUR 3.000.000,00 an."
    assert extract_betrag(t) == 3_000_000.0


def test_classify_by_keywords() -> None:
    c = BundesanzeigerClient()
    assert c._classify_by_keywords("Die Kapitalerhöhung ist beschlossen") == "Kapitalerhöhung"
    assert c._classify_by_keywords("Abtretung von Geschäftsanteilen") == "Gesellschafterwechsel"
    assert c._classify_by_keywords("Auflösung der Gesellschaft") == "Liquidation"
    assert c._classify_by_keywords("Der festgestellte Jahresabschluss 2023") == "Jahresabschluss"
    assert c._classify_by_keywords("Nur allgemeine Mitteilung") == "Sonstige"


def test_get_reports_maps_to_announcement_record() -> None:
    mock_inst = MagicMock()
    mock_inst.get_reports.return_value = {
        "abc123": {
            "date": datetime(2026, 1, 15, 0, 0, 0),
            "name": "Bekanntmachung",
            "company": "Test GmbH",
            "report": "Kapitalerhöhung. Betrag 1.000.000,00 EUR.",
            "raw_report": "<div/>",
        }
    }
    with _fake_deutschland_bundesanzeiger() as ba_mod:
        ba_mod.Bundesanzeiger = lambda: mock_inst
        client = BundesanzeigerClient(page_limit=1)
        rows = client.get_reports("Test GmbH")
    assert len(rows) == 1
    a = rows[0]
    assert isinstance(a, AnnouncementRecord)
    assert a.firmen_id == "abc123"
    assert a.firmenname == "Test GmbH"
    assert a.publikationsdatum == date(2026, 1, 15)
    assert a.kategorie == "Kapitalerhöhung"
    assert a.betrag_eur == 1_000_000.0
    assert a.volltext_snippet and "Kapitalerhöhung" in a.volltext_snippet
    assert a.abfrage_timestamp.tzinfo is not None
    mock_inst.get_reports.assert_called_once_with("Test GmbH", page_limit=1)


@patch.object(BundesanzeigerClient, "_fetch_via_http", return_value=[])
@patch.object(BundesanzeigerClient, "_fetch_via_playwright", return_value=[])
def test_get_reports_returns_empty_on_dom_style_failure(_mock_pw, _mock_http) -> None:
    mock_inst = MagicMock()
    mock_inst.get_reports.side_effect = AttributeError("'NoneType' object has no attribute 'find_all'")
    with _fake_deutschland_bundesanzeiger() as ba_mod:
        ba_mod.Bundesanzeiger = lambda: mock_inst
        client = BundesanzeigerClient(page_limit=1)
        rows = client.get_reports("X GmbH")
    assert rows == []
