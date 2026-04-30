from __future__ import annotations

from datetime import UTC, datetime, date
from unittest.mock import MagicMock

import pytest

from legal_osint_tracker.models.entities import CompanyRecord, MAListingRecord
from legal_osint_tracker.pipelines.lead_sheet import SheetSyncResult
from legal_osint_tracker.pipelines.main_pipeline import run_full_pipeline


def _sample_company() -> CompanyRecord:
    return CompanyRecord(
        firmenname="Test GmbH",
        register_nr="HRB-PIPE-1",
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="Charlottenburg",
        status="aktiv",
        letzte_eintragung_datum=None,
        quelle_url="https://example.com",
        abfrage_timestamp=datetime.now(UTC),
    )


def _sample_listing() -> MAListingRecord:
    return MAListingRecord(
        titel="Test Listing",
        branche="",
        standort="Berlin",
        kaufpreis_min=600_000.0,
        kaufpreis_max=900_000.0,
        umsatz=None,
        mitarbeiter=None,
        listing_typ="Verkauf",
        quelle_url="https://dub.example/listing",
        erfasst_am=date.today(),
    )


def _kaufgesuch_no_price() -> MAListingRecord:
    """nexxt Kaufgesuch ohne Mindestpreis: Nachfolge + relevanter Branche (Luxus-Filter)."""
    return MAListingRecord(
        titel="Investor sucht KMU Berlin",
        branche="Immobilien",
        standort="Berlin",
        kaufpreis_min=None,
        kaufpreis_max=None,
        umsatz=None,
        mitarbeiter=None,
        listing_typ="Nachfolge",
        quelle_url="https://www.nexxt-change.org/DE/Kaufgesuch/Detailseite/detailseite_jsp?adId=1",
        erfasst_am=date.today(),
    )


@pytest.fixture
def mock_sheets(monkeypatch):
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.main_pipeline.dashboard_sheet_sync",
        lambda *a, **k: SheetSyncResult(0, 0, 0, 0),
    )
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.main_pipeline.export_person_leads",
        lambda *a, **k: 0,
    )
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.main_pipeline.enrich_leads_recommendations",
        lambda *a, **k: 0,
    )


def test_run_full_pipeline_disabled_crawlers(tmp_path, mock_sheets, monkeypatch):
    kpath = str(tmp_path / "pipe.kuzu")
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.main_pipeline.bundesanzeiger_run",
        lambda *a, **k: [],
    )
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.main_pipeline.DUBCrawler",
        lambda *a, **k: MagicMock(crawl=lambda: []),
    )
    r = run_full_pipeline(
        {
            "sources": {"bundesanzeiger": {"enabled": False}, "dub": {"enabled": False}},
            "kuzu": {"db_path": kpath},
        }
    )
    assert not r.errors
    assert r.companies_upserted == 0
    assert r.liquidity_scored == 0


def test_run_full_pipeline_inserts_company_and_scores(tmp_path, mock_sheets, monkeypatch):
    kpath = str(tmp_path / "pipe2.kuzu")
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.main_pipeline.bundesanzeiger_run",
        lambda *a, **k: [_sample_company()],
    )
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.main_pipeline.DUBCrawler",
        lambda *a, **k: MagicMock(crawl=lambda: [_sample_listing()]),
    )
    monkeypatch.setattr(
        "legal_osint_tracker.pipelines.main_pipeline.NexxtChangeCrawler",
        lambda *a, **k: MagicMock(crawl=lambda: [_kaufgesuch_no_price()]),
    )
    r = run_full_pipeline({"kuzu": {"db_path": kpath}})
    assert not r.errors
    assert r.companies_upserted == 1
    assert r.listings_upserted == 2
    assert r.liquidity_scored >= 1
