"""
Tests für HNI-Leads/run_osint_batch.py

Alle Crawler (HandelsregisterCrawler, BundesanzeigerCrawler) werden gemockt —
keine echten Netzwerkanfragen in der Test-Suite.

Abgedeckte Cases:
  - seller_name fehlt → NO_MATCH (seller_name_missing)
  - Handelsregister liefert keine Ergebnisse → NO_MATCH (no_registry_results)
  - Fuzzy-Score unter Threshold → NO_MATCH (fuzzy_score_below_threshold)
  - Erfolgreicher Durchlauf → SUCCESS mit EnrichedCompanyProfile
  - TransientNetworkError nach 3 Retries → ERROR (TRANSIENT_NETWORK)
  - RateLimitError → ERROR (RATE_LIMITED) mit next_retry_after
  - ParsingError → ERROR (PARSING_ERROR)
  - dry_run=True → NO_MATCH ohne Crawler-Aufruf
  - run_batch: leere Queue → Stats alle 0
  - run_batch: LockConflictError → Stats alle 0, kein Crash
  - _best_fuzzy_match: korrekte Score-Berechnung und Threshold-Logik
  - DLQ-Bereinigung nach Purge: leere Datei wird gelöscht
"""
import sys
import os
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch, call
import pytest

# HNI-Leads muss im Pfad sein
sys.path.insert(0, str(Path(__file__).parent.parent))
# shared_contracts muss installiert sein (optional)
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "shared_contracts"))

pytest.importorskip("shared_contracts", reason="optional shared_contracts (pip install -e ./shared_contracts)")

from run_osint_batch import (
    ParsingError,
    RateLimitError,
    TransientNetworkError,
    _best_fuzzy_match,
    _build_enriched_profile,
    process_single_lead,
    run_batch,
)
from shared_contracts import (
    EnrichmentStatus,
    ErrorCategory,
    LockConflictError,
    NewLeadExtractedEvent,
    SellerType,
    TransferPaths,
    LeadProducer,
    ResultWriter,
)
from models.entities import (
    AnnouncementRecord,
    CompanyRecord,
    ScoreKomponenten,
    LiquidityScore,
)
from pipelines.liquidity_scorer import LiquidityScorer


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_paths(tmp_path) -> TransferPaths:
    return TransferPaths(base_dir=tmp_path / "transfer")


@pytest.fixture
def commercial_event() -> NewLeadExtractedEvent:
    return NewLeadExtractedEvent(
        lead_hash="a" * 64,
        source="immoscout24",
        url="https://example.com/expose/1",
        seller_name="Muster Immobilien GmbH",
        seller_type=SellerType.COMMERCIAL,
        commercial_score=0.9,
        address="Berlin",
    )


@pytest.fixture
def event_no_name() -> NewLeadExtractedEvent:
    return NewLeadExtractedEvent(
        lead_hash="b" * 64,
        source="immowelt",
        url="https://example.com/expose/2",
        seller_name=None,
        seller_type=SellerType.UNKNOWN,
        commercial_score=0.71,
    )


@pytest.fixture
def mock_company() -> CompanyRecord:
    return CompanyRecord(
        firmenname="Muster Immobilien GmbH",
        register_nr="HRB 12345 B",
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="Amtsgericht Berlin-Charlottenburg",
        status="aktiv",
        letzte_eintragung_datum=date(2023, 6, 1),
        quelle_url="https://www.handelsregister.de/...",
        abfrage_timestamp=datetime.now(timezone.utc),
    )


@pytest.fixture
def mock_announcement(mock_company) -> AnnouncementRecord:
    """Announcement-Datum innerhalb der letzten 12 Monate (heute - 30 Tage)."""
    from datetime import timedelta
    recent_date = date.today() - timedelta(days=30)
    return AnnouncementRecord(
        firmen_id=mock_company.register_nr,
        firmenname=mock_company.firmenname,
        publikationsdatum=recent_date,
        kategorie="Kapitalerhöhung",
        betrag_eur=2_500_000.0,
        betrag_roh="EUR 2.500.000,00",
        volltext_snippet="Kapitalerhöhung beschlossen.",
        quelle_url="https://www.bundesanzeiger.de/...",
        abfrage_timestamp=datetime.now(timezone.utc),
    )


@pytest.fixture
def mock_hr_crawler():
    return MagicMock()


@pytest.fixture
def mock_ba_crawler():
    return MagicMock()


@pytest.fixture
def scorer():
    return LiquidityScorer()


# ---------------------------------------------------------------------------
# _best_fuzzy_match Tests
# ---------------------------------------------------------------------------

class TestBestFuzzyMatch:

    def test_exact_match_returns_company(self, mock_company):
        result = _best_fuzzy_match("Muster Immobilien GmbH", [mock_company])
        assert result is not None
        company, score = result
        assert company.firmenname == "Muster Immobilien GmbH"
        assert score >= 75.0

    def test_word_order_insensitive(self, mock_company):
        """token_sort_ratio ignoriert Wort-Reihenfolge."""
        result = _best_fuzzy_match("Immobilien Muster GmbH", [mock_company])
        assert result is not None

    def test_below_threshold_returns_none(self, mock_company):
        result = _best_fuzzy_match("Völlig anderes Unternehmen AG", [mock_company])
        assert result is None

    def test_empty_candidates_returns_none(self):
        result = _best_fuzzy_match("Muster GmbH", [])
        assert result is None

    def test_none_seller_name_returns_none(self, mock_company):
        result = _best_fuzzy_match(None, [mock_company])
        assert result is None

    def test_custom_threshold(self, mock_company):
        """Mit Threshold=100 darf nur ein exakter Match durchkommen."""
        result = _best_fuzzy_match("Muster Immobilien GmbH", [mock_company], threshold=100.0)
        # token_sort_ratio bei identischen Strings = 100
        assert result is not None

    def test_selects_best_of_multiple_candidates(self, mock_company):
        other = CompanyRecord(
            firmenname="Völlig Anderes Unternehmen AG",
            register_nr="HRB 99999 B",
            rechtsform="AG",
            sitz="München",
            registergericht="Amtsgericht München",
            status="aktiv",
            letzte_eintragung_datum=None,
            quelle_url="https://example.com",
            abfrage_timestamp=datetime.now(timezone.utc),
        )
        result = _best_fuzzy_match("Muster Immobilien GmbH", [other, mock_company])
        assert result is not None
        company, _ = result
        assert company.firmenname == "Muster Immobilien GmbH"


# ---------------------------------------------------------------------------
# process_single_lead Tests
# ---------------------------------------------------------------------------

class TestProcessSingleLead:

    def test_no_seller_name_returns_no_match(
        self, event_no_name, mock_hr_crawler, mock_ba_crawler, scorer
    ):
        result = process_single_lead(
            event=event_no_name,
            hr_crawler=mock_hr_crawler,
            ba_crawler=mock_ba_crawler,
            scorer=scorer,
            bundesland="Berlin",
            fuzzy_threshold=75.0,
        )
        assert result.status == EnrichmentStatus.NO_MATCH
        assert result.no_match_reason == "seller_name_missing"
        mock_hr_crawler.search_by_name.assert_not_called()

    def test_dry_run_returns_no_match_without_crawler(
        self, commercial_event, mock_hr_crawler, mock_ba_crawler, scorer
    ):
        result = process_single_lead(
            event=commercial_event,
            hr_crawler=mock_hr_crawler,
            ba_crawler=mock_ba_crawler,
            scorer=scorer,
            bundesland="Berlin",
            fuzzy_threshold=75.0,
            dry_run=True,
        )
        assert result.status == EnrichmentStatus.NO_MATCH
        mock_hr_crawler.search_by_name.assert_not_called()

    def test_empty_hr_results_returns_no_match(
        self, commercial_event, mock_hr_crawler, mock_ba_crawler, scorer
    ):
        mock_hr_crawler.search_by_name.return_value = []
        result = process_single_lead(
            event=commercial_event,
            hr_crawler=mock_hr_crawler,
            ba_crawler=mock_ba_crawler,
            scorer=scorer,
            bundesland="Berlin",
            fuzzy_threshold=75.0,
        )
        assert result.status == EnrichmentStatus.NO_MATCH
        assert result.no_match_reason == "no_registry_results"

    def test_fuzzy_below_threshold_returns_no_match(
        self, commercial_event, mock_hr_crawler, mock_ba_crawler, scorer, mock_company
    ):
        # Unternehmen mit komplett anderem Namen
        different_company = CompanyRecord(
            firmenname="XYZ Logistik AG",
            register_nr="HRB 99999 B",
            rechtsform="AG",
            sitz="Hamburg",
            registergericht="Amtsgericht Hamburg",
            status="aktiv",
            letzte_eintragung_datum=None,
            quelle_url="https://example.com",
            abfrage_timestamp=datetime.now(timezone.utc),
        )
        mock_hr_crawler.search_by_name.return_value = [different_company]
        result = process_single_lead(
            event=commercial_event,
            hr_crawler=mock_hr_crawler,
            ba_crawler=mock_ba_crawler,
            scorer=scorer,
            bundesland="Berlin",
            fuzzy_threshold=75.0,
        )
        assert result.status == EnrichmentStatus.NO_MATCH
        assert result.no_match_reason == "fuzzy_score_below_threshold"

    def test_successful_enrichment(
        self, commercial_event, mock_hr_crawler, mock_ba_crawler,
        scorer, mock_company, mock_announcement
    ):
        mock_hr_crawler.search_by_name.return_value = [mock_company]
        mock_ba_crawler.search_company.return_value = [mock_announcement]

        result = process_single_lead(
            event=commercial_event,
            hr_crawler=mock_hr_crawler,
            ba_crawler=mock_ba_crawler,
            scorer=scorer,
            bundesland="Berlin",
            fuzzy_threshold=75.0,
        )
        assert result.status == EnrichmentStatus.SUCCESS
        assert len(result.matched_companies) == 1
        assert result.matched_companies[0].firmenname == "Muster Immobilien GmbH"
        assert result.matched_companies[0].liquidity_score > 0.0

    def test_transient_network_error_returns_error(
        self, commercial_event, mock_hr_crawler, mock_ba_crawler, scorer
    ):
        mock_hr_crawler.search_by_name.side_effect = Exception("connection timeout")
        result = process_single_lead(
            event=commercial_event,
            hr_crawler=mock_hr_crawler,
            ba_crawler=mock_ba_crawler,
            scorer=scorer,
            bundesland="Berlin",
            fuzzy_threshold=75.0,
        )
        assert result.status == EnrichmentStatus.ERROR
        assert result.error_category == ErrorCategory.TRANSIENT_NETWORK

    def test_rate_limit_error_returns_error(
        self, commercial_event, mock_hr_crawler, mock_ba_crawler, scorer
    ):
        mock_hr_crawler.search_by_name.side_effect = Exception("HTTP 429 rate limit")
        result = process_single_lead(
            event=commercial_event,
            hr_crawler=mock_hr_crawler,
            ba_crawler=mock_ba_crawler,
            scorer=scorer,
            bundesland="Berlin",
            fuzzy_threshold=75.0,
        )
        assert result.status == EnrichmentStatus.ERROR
        assert result.error_category == ErrorCategory.RATE_LIMITED

    def test_parsing_error_returns_error(
        self, commercial_event, mock_hr_crawler, mock_ba_crawler, scorer
    ):
        mock_hr_crawler.search_by_name.side_effect = Exception("parsing failed unexpected structure")
        result = process_single_lead(
            event=commercial_event,
            hr_crawler=mock_hr_crawler,
            ba_crawler=mock_ba_crawler,
            scorer=scorer,
            bundesland="Berlin",
            fuzzy_threshold=75.0,
        )
        assert result.status == EnrichmentStatus.ERROR
        assert result.error_category == ErrorCategory.PARSING_ERROR


# ---------------------------------------------------------------------------
# run_batch Tests (Integration mit gemockten Crawlern)
# ---------------------------------------------------------------------------

class TestRunBatch:

    def test_empty_queue_returns_zero_stats(self, tmp_paths):
        stats = run_batch(transfer_dir=str(tmp_paths.base))
        assert stats == {"total": 0, "success": 0, "no_match": 0, "error": 0, "dlq_written": 0}

    def test_lock_conflict_returns_zero_stats(self, tmp_paths, commercial_event):
        producer = LeadProducer(paths=tmp_paths)
        producer.emit(commercial_event)

        with patch("run_osint_batch.LeadConsumer") as MockConsumer:
            MockConsumer.return_value.claim_batch.side_effect = LockConflictError("locked")
            stats = run_batch(transfer_dir=str(tmp_paths.base))

        assert stats == {"total": 0, "success": 0, "no_match": 0, "error": 0, "dlq_written": 0}

    def test_dry_run_processes_leads_without_crawlers(self, tmp_paths, commercial_event):
        producer = LeadProducer(paths=tmp_paths)
        producer.emit(commercial_event)

        with patch("run_osint_batch.HandelsregisterCrawler") as MockHR, \
             patch("run_osint_batch.BundesanzeigerCrawler") as MockBA:
            MockHR.return_value.__enter__ = lambda s: MockHR.return_value
            MockHR.return_value.__exit__ = MagicMock(return_value=False)
            MockHR.return_value.search_by_name.return_value = []
            MockBA.return_value.search_company.return_value = []

            stats = run_batch(transfer_dir=str(tmp_paths.base), dry_run=True)

        assert stats["total"] == 1
        assert stats["no_match"] == 1
        assert stats["success"] == 0
        assert stats["error"] == 0
        # Kein Crawler-Aufruf im dry_run
        MockHR.return_value.search_by_name.assert_not_called()

    def test_dlq_purge_removes_empty_file(self, tmp_paths, commercial_event):
        """Nach vollständigem Purge darf keine leere DLQ-Datei existieren."""
        writer = ResultWriter(paths=tmp_paths)
        from shared_contracts import DLQEntry, ErrorCategory
        entry = DLQEntry(
            event_id=commercial_event.event_id,
            lead_hash=commercial_event.lead_hash,
            original_event=commercial_event,
            error_category=ErrorCategory.TRANSIENT_NETWORK,
            error_message="Timeout",
        )
        writer.write_to_dlq(entry)
        assert tmp_paths.dlq.exists()

        writer.purge_completed_dlq_entries([commercial_event.event_id])
        assert not tmp_paths.dlq.exists()
