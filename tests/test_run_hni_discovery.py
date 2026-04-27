"""
Tests für run_hni_discovery.py

Alle Crawler werden gemockt — kein Playwright, kein Netzwerk.
"""
import json
import sqlite3
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from models.entities import (
    AnnouncementRecord,
    CompanyRecord,
    LiquidityScore,
    ScoreKomponenten,
)
from run_hni_discovery import (
    _classify_exception,
    group_announcements_by_company,
    init_db,
    run_discovery,
    upsert_buyer_lead,
    RateLimitError,
    TransientNetworkError,
    ParsingError,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_announcement() -> AnnouncementRecord:
    return AnnouncementRecord(
        firmen_id="abc123def456",
        firmenname="Muster Immobilien GmbH",
        publikationsdatum=date(2026, 4, 20),
        kategorie="Kapitalerhöhung",
        betrag_eur=2_500_000.0,
        betrag_roh="EUR 2.500.000,00",
        volltext_snippet="Kapitalerhöhung auf EUR 2.500.000,00 beschlossen.",
        quelle_url="https://www.bundesanzeiger.de/pub/de/notice/123",
        abfrage_timestamp=datetime.now(UTC),
    )


@pytest.fixture
def sample_company() -> CompanyRecord:
    return CompanyRecord(
        firmenname="Muster Immobilien GmbH",
        register_nr="HRB 123456 B",
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="Amtsgericht Berlin-Charlottenburg",
        status="aktiv",
        letzte_eintragung_datum=date(2026, 4, 15),
        quelle_url="https://www.handelsregister.de/rp_web/search.do?query=HRB+123456+B",
        abfrage_timestamp=datetime.now(UTC),
    )


@pytest.fixture
def sample_score() -> LiquidityScore:
    return LiquidityScore(
        firmen_id="HRB 123456 B",
        score=0.85,
        komponenten=ScoreKomponenten(
            kapitalerhoehung_detected=True,
            kapitalerhoehung_summe=2_500_000.0,
            gesellschafterwechsel_detected=False,
            presse_exit_signal=False,
            anzahl_meldungen_12m=3,
        ),
        letzte_aktivitaet=date(2026, 4, 20),
        berechnet_am=datetime.now(UTC),
    )


@pytest.fixture
def in_memory_db() -> sqlite3.Connection:
    """SQLite In-Memory-Datenbank für Tests."""
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
        CREATE TABLE buyer_leads (
            register_nr          TEXT PRIMARY KEY,
            firmenname           TEXT NOT NULL,
            rechtsform           TEXT,
            sitz                 TEXT,
            registergericht      TEXT,
            status               TEXT,
            liquidity_score      REAL NOT NULL,
            liquidity_score_json TEXT,
            letzte_aktivitaet    TEXT,
            quelle_url           TEXT,
            entdeckt_am          TEXT NOT NULL DEFAULT (datetime('now')),
            zuletzt_aktualisiert TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    conn.execute("""
        CREATE TABLE discovery_runs (
            run_id          INTEGER PRIMARY KEY AUTOINCREMENT,
            gestartet_am    TEXT NOT NULL,
            abgeschlossen_am TEXT,
            kategorien      TEXT,
            bundesland      TEXT,
            tage            INTEGER,
            neue_leads      INTEGER DEFAULT 0,
            aktualisierte_leads INTEGER DEFAULT 0,
            fehler          INTEGER DEFAULT 0
        )
    """)
    conn.commit()
    return conn


# ---------------------------------------------------------------------------
# Tests: Fehler-Klassifikation
# ---------------------------------------------------------------------------

class TestClassifyException:
    def test_rate_limit_429(self):
        exc = Exception("HTTP 429 Too Many Requests")
        result = _classify_exception(exc)
        assert isinstance(result, RateLimitError)

    def test_rate_limit_captcha(self):
        exc = Exception("CAPTCHA required")
        result = _classify_exception(exc)
        assert isinstance(result, RateLimitError)

    def test_transient_timeout(self):
        exc = Exception("Connection timeout after 15s")
        result = _classify_exception(exc)
        assert isinstance(result, TransientNetworkError)

    def test_transient_connection_refused(self):
        exc = Exception("Connection refused")
        result = _classify_exception(exc)
        assert isinstance(result, TransientNetworkError)

    def test_parsing_error_fallback(self):
        exc = Exception("NoneType has no attribute 'get_text'")
        result = _classify_exception(exc)
        assert isinstance(result, ParsingError)

    def test_chained_exception(self):
        """__cause__ muss gesetzt sein (from exc)."""
        original = ValueError("original")
        result = _classify_exception(original)
        assert result.__cause__ is original


# ---------------------------------------------------------------------------
# Tests: group_announcements_by_company
# ---------------------------------------------------------------------------

class TestGroupAnnouncementsByCompany:
    def test_single_company(self, sample_announcement):
        grouped = group_announcements_by_company([sample_announcement])
        assert len(grouped) == 1
        key = "muster immobilien gmbh"
        assert key in grouped
        assert len(grouped[key]) == 1

    def test_case_insensitive_grouping(self, sample_announcement):
        a2 = sample_announcement.model_copy(
            update={"firmenname": "MUSTER IMMOBILIEN GMBH"}
        )
        grouped = group_announcements_by_company([sample_announcement, a2])
        assert len(grouped) == 1  # Beide landen in derselben Gruppe

    def test_multiple_companies(self, sample_announcement):
        a2 = sample_announcement.model_copy(update={"firmenname": "Andere GmbH"})
        grouped = group_announcements_by_company([sample_announcement, a2])
        assert len(grouped) == 2

    def test_empty_list(self):
        grouped = group_announcements_by_company([])
        assert grouped == {}

    def test_multiple_announcements_same_company(self, sample_announcement):
        a2 = sample_announcement.model_copy(update={"kategorie": "Gesellschafterliste"})
        grouped = group_announcements_by_company([sample_announcement, a2])
        key = "muster immobilien gmbh"
        assert len(grouped[key]) == 2


# ---------------------------------------------------------------------------
# Tests: upsert_buyer_lead
# ---------------------------------------------------------------------------

class TestUpsertBuyerLead:
    def test_new_lead_returns_true(self, in_memory_db, sample_company, sample_score):
        is_new = upsert_buyer_lead(in_memory_db, sample_company, sample_score)
        assert is_new is True

    def test_new_lead_is_stored(self, in_memory_db, sample_company, sample_score):
        upsert_buyer_lead(in_memory_db, sample_company, sample_score)
        row = in_memory_db.execute(
            "SELECT firmenname, liquidity_score FROM buyer_leads WHERE register_nr = ?",
            (sample_company.register_nr,),
        ).fetchone()
        assert row is not None
        assert row[0] == "Muster Immobilien GmbH"
        assert abs(row[1] - 0.85) < 0.001

    def test_update_returns_false(self, in_memory_db, sample_company, sample_score):
        upsert_buyer_lead(in_memory_db, sample_company, sample_score)
        is_new = upsert_buyer_lead(in_memory_db, sample_company, sample_score)
        assert is_new is False

    def test_update_changes_score(self, in_memory_db, sample_company, sample_score):
        upsert_buyer_lead(in_memory_db, sample_company, sample_score)
        updated_score = sample_score.model_copy(update={"score": 0.95})
        upsert_buyer_lead(in_memory_db, sample_company, updated_score)
        row = in_memory_db.execute(
            "SELECT liquidity_score FROM buyer_leads WHERE register_nr = ?",
            (sample_company.register_nr,),
        ).fetchone()
        assert abs(row[0] - 0.95) < 0.001

    def test_entdeckt_am_not_overwritten_on_update(self, in_memory_db, sample_company, sample_score):
        """entdeckt_am darf bei UPSERT nicht überschrieben werden."""
        upsert_buyer_lead(in_memory_db, sample_company, sample_score)
        first_entdeckt = in_memory_db.execute(
            "SELECT entdeckt_am FROM buyer_leads WHERE register_nr = ?",
            (sample_company.register_nr,),
        ).fetchone()[0]

        upsert_buyer_lead(in_memory_db, sample_company, sample_score)
        second_entdeckt = in_memory_db.execute(
            "SELECT entdeckt_am FROM buyer_leads WHERE register_nr = ?",
            (sample_company.register_nr,),
        ).fetchone()[0]

        assert first_entdeckt == second_entdeckt

    def test_score_json_stored(self, in_memory_db, sample_company, sample_score):
        upsert_buyer_lead(in_memory_db, sample_company, sample_score)
        row = in_memory_db.execute(
            "SELECT liquidity_score_json FROM buyer_leads WHERE register_nr = ?",
            (sample_company.register_nr,),
        ).fetchone()
        score_data = json.loads(row[0])
        assert score_data["kapitalerhoehung_detected"] is True
        assert score_data["anzahl_meldungen_12m"] == 3

    def test_company_without_letzte_aktivitaet(self, in_memory_db, sample_company):
        score_no_date = LiquidityScore(
            firmen_id="HRB 123456 B",
            score=0.75,
            komponenten=ScoreKomponenten(
                kapitalerhoehung_detected=False,
                kapitalerhoehung_summe=None,
                gesellschafterwechsel_detected=True,
                presse_exit_signal=False,
                anzahl_meldungen_12m=1,
            ),
            letzte_aktivitaet=None,
            berechnet_am=datetime.now(UTC),
        )
        is_new = upsert_buyer_lead(in_memory_db, sample_company, score_no_date)
        assert is_new is True


# ---------------------------------------------------------------------------
# Tests: run_discovery (Integrations-Test mit gemockten Crawlern)
# ---------------------------------------------------------------------------

class TestRunDiscovery:
    def test_dry_run_creates_db(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        run_discovery(
            kategorien=["GmbH_UG"],
            bundesland="Berlin",
            tage=7,
            db_path=db_path,
            dry_run=True,
        )
        assert Path(db_path).exists()

    def test_dry_run_logs_discovery_run(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        run_discovery(
            kategorien=["GmbH_UG"],
            bundesland="Berlin",
            tage=7,
            db_path=db_path,
            dry_run=True,
        )
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT * FROM discovery_runs").fetchone()
        conn.close()
        assert row is not None
        assert row[4] == "Berlin"  # bundesland

    @patch("run_hni_discovery.BundesanzeigerCrawler")
    @patch("run_hni_discovery.HandelsregisterCrawler")
    def test_full_run_stores_qualified_lead(
        self,
        mock_hr_cls,
        mock_ba_cls,
        tmp_path,
        sample_announcement,
        sample_company,
        sample_score,
    ):
        """End-to-End: BA-Scan → HR-Lookup → Score > Threshold → DB-Insert."""
        # BA-Mock
        mock_ba = MagicMock()
        mock_ba.scan_recent_publications.return_value = [sample_announcement]
        mock_ba_cls.return_value = mock_ba

        # HR-Mock (Context Manager)
        mock_hr = MagicMock()
        mock_hr.__enter__ = MagicMock(return_value=mock_hr)
        mock_hr.__exit__ = MagicMock(return_value=False)
        mock_hr.search_by_name.return_value = [sample_company]
        mock_hr_cls.return_value = mock_hr

        # LiquidityScorer-Mock
        with patch("run_hni_discovery.LiquidityScorer") as mock_scorer_cls:
            mock_scorer = MagicMock()
            mock_scorer.score.return_value = sample_score
            mock_scorer_cls.return_value = mock_scorer

            db_path = str(tmp_path / "test.db")
            run_discovery(
                kategorien=["GmbH_UG"],
                bundesland="Berlin",
                tage=7,
                db_path=db_path,
                dry_run=False,
            )

        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT firmenname, liquidity_score FROM buyer_leads").fetchone()
        conn.close()
        assert row is not None
        assert row[0] == "Muster Immobilien GmbH"
        assert abs(row[1] - 0.85) < 0.001

    @patch("run_hni_discovery.BundesanzeigerCrawler")
    @patch("run_hni_discovery.HandelsregisterCrawler")
    def test_score_below_threshold_not_stored(
        self,
        mock_hr_cls,
        mock_ba_cls,
        tmp_path,
        sample_announcement,
        sample_company,
    ):
        """Leads mit Score < Threshold dürfen nicht in die DB."""
        mock_ba = MagicMock()
        mock_ba.scan_recent_publications.return_value = [sample_announcement]
        mock_ba_cls.return_value = mock_ba

        mock_hr = MagicMock()
        mock_hr.__enter__ = MagicMock(return_value=mock_hr)
        mock_hr.__exit__ = MagicMock(return_value=False)
        mock_hr.search_by_name.return_value = [sample_company]
        mock_hr_cls.return_value = mock_hr

        low_score = LiquidityScore(
            firmen_id="HRB 123456 B",
            score=0.40,  # Unter Threshold
            komponenten=ScoreKomponenten(
                kapitalerhoehung_detected=False,
                kapitalerhoehung_summe=None,
                gesellschafterwechsel_detected=False,
                presse_exit_signal=False,
                anzahl_meldungen_12m=1,
            ),
            letzte_aktivitaet=None,
            berechnet_am=datetime.now(UTC),
        )

        with patch("run_hni_discovery.LiquidityScorer") as mock_scorer_cls:
            mock_scorer = MagicMock()
            mock_scorer.score.return_value = low_score
            mock_scorer_cls.return_value = mock_scorer

            db_path = str(tmp_path / "test.db")
            run_discovery(
                kategorien=["GmbH_UG"],
                bundesland="Berlin",
                tage=7,
                db_path=db_path,
                dry_run=False,
            )

        conn = sqlite3.connect(db_path)
        count = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
        conn.close()
        assert count == 0

    @patch("run_hni_discovery.BundesanzeigerCrawler")
    def test_rate_limit_aborts_batch(self, mock_ba_cls, tmp_path):
        """RateLimitError beim BA-Scan bricht den gesamten Batch ab."""
        mock_ba = MagicMock()
        mock_ba.scan_recent_publications.side_effect = Exception("HTTP 429 Too Many Requests")
        mock_ba_cls.return_value = mock_ba

        db_path = str(tmp_path / "test.db")
        # Darf nicht crashen — nur loggen und beenden
        run_discovery(
            kategorien=["GmbH_UG"],
            bundesland="Berlin",
            tage=7,
            db_path=db_path,
            dry_run=False,
        )

        conn = sqlite3.connect(db_path)
        count = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
        conn.close()
        assert count == 0

    @patch("run_hni_discovery.BundesanzeigerCrawler")
    @patch("run_hni_discovery.HandelsregisterCrawler")
    def test_no_hr_match_skipped(
        self,
        mock_hr_cls,
        mock_ba_cls,
        tmp_path,
        sample_announcement,
    ):
        """Kein HR-Treffer → Lead wird übersprungen, kein Crash."""
        mock_ba = MagicMock()
        mock_ba.scan_recent_publications.return_value = [sample_announcement]
        mock_ba_cls.return_value = mock_ba

        mock_hr = MagicMock()
        mock_hr.__enter__ = MagicMock(return_value=mock_hr)
        mock_hr.__exit__ = MagicMock(return_value=False)
        mock_hr.search_by_name.return_value = []  # Kein Treffer
        mock_hr_cls.return_value = mock_hr

        db_path = str(tmp_path / "test.db")
        run_discovery(
            kategorien=["GmbH_UG"],
            bundesland="Berlin",
            tage=7,
            db_path=db_path,
            dry_run=False,
        )

        conn = sqlite3.connect(db_path)
        count = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
        conn.close()
        assert count == 0
