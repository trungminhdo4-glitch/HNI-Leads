import pytest
from datetime import date, datetime, timedelta, UTC
from legal_osint_tracker.models.entities import AnnouncementRecord, CompanyRecord
from legal_osint_tracker.pipelines.liquidity_scorer import LiquidityScorer

@pytest.fixture
def scorer():
    return LiquidityScorer()

@pytest.fixture
def company():
    return CompanyRecord(
        firmenname="Test GmbH",
        register_nr="HRB 123456",
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="Charlottenburg",
        status="aktiv",
        letzte_eintragung_datum=date(2024, 1, 1),
        quelle_url="http://test.com",
        abfrage_timestamp=datetime.now(UTC)
    )

def test_score_zero_announcements(scorer, company):
    score_res = scorer.score(company, [])
    assert score_res.score == 0.15
    assert score_res.komponenten.anzahl_meldungen_12m == 0
    assert not score_res.komponenten.kapitalerhoehung_detected


def test_score_empty_ba_holding_gmbh_cap(scorer):
    c = CompanyRecord(
        firmenname="Akazienberg Holding GmbH",
        register_nr="HRB 1",
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="Charlottenburg",
        status="aktiv",
        letzte_eintragung_datum=date(2024, 1, 1),
        quelle_url="http://test.com",
        abfrage_timestamp=datetime.now(UTC),
    )
    score_res = scorer.score(c, [])
    assert score_res.score == 0.25


def test_score_empty_ba_deleted_company(scorer, company):
    c = company.model_copy(update={"status": "geloescht"})
    score_res = scorer.score(c, [])
    assert score_res.score == 0.05


def test_score_excludes_ug(scorer):
    c = CompanyRecord(
        firmenname="X Holding UG (haftungsbeschränkt)",
        register_nr="HRB 1",
        rechtsform="UG (haftungsbeschränkt)",
        sitz="Berlin",
        registergericht="Charlottenburg",
        status="aktiv",
        letzte_eintragung_datum=date(2024, 1, 1),
        quelle_url="http://test.com",
        abfrage_timestamp=datetime.now(UTC),
    )
    assert scorer.score(c, []).score == 0.0


def test_score_ag_not_excluded(scorer):
    c = CompanyRecord(
        firmenname="Y AG",
        register_nr="HRB 2",
        rechtsform="AG",
        sitz="Berlin",
        registergericht="Frankfurt",
        status="aktiv",
        letzte_eintragung_datum=date(2024, 1, 1),
        quelle_url="http://test.com",
        abfrage_timestamp=datetime.now(UTC),
    )
    assert scorer.score(c, []).score == 0.05

def test_score_high_liquidity_event(scorer, company):
    # One capital increase announcement
    announcements = [
        AnnouncementRecord(
            firmen_id="HRB 123456",
            firmenname="Test GmbH",
            publikationsdatum=date.today(),
            kategorie="Kapitalerhöhung",
            betrag_eur=2500000.0,
            betrag_roh="EUR 2.500.000,00",
            volltext_snippet="Kapitalerhöhung auf EUR 2.500.000,00",
            quelle_url="http://test.com/1",
            abfrage_timestamp=datetime.now(UTC)
        )
    ]
    score_res = scorer.score(company, announcements)
    
    # Weight Capital Increase (0.5) + Weight Count (0.2 * log(1+1)/log(1+5))
    # log(2)/log(6) approx 0.386
    # 0.5 * 1.0 + 0.2 * 0.386 = 0.5 + 0.0772 = 0.5772
    assert score_res.score >= 0.5
    assert score_res.komponenten.kapitalerhoehung_detected
    assert score_res.komponenten.kapitalerhoehung_summe == 2500000.0

def test_score_multiple_minor_announcements(scorer, company):
    # 5 announcements, none are capital increases or shareholder changes
    announcements = [
        AnnouncementRecord(
            firmen_id="HRB 123456",
            firmenname="Test GmbH",
            publikationsdatum=date.today() - timedelta(days=i*10),
            kategorie="Bekanntmachung",
            betrag_eur=None,
            betrag_roh=None,
            volltext_snippet="Allgemeine Info",
            quelle_url=f"http://test.com/{i}",
            abfrage_timestamp=datetime.now(UTC)
        ) for i in range(5)
    ]
    score_res = scorer.score(company, announcements)
    
    # 0.5*0 + 0.3*0 + 0.2*1.0 = 0.2
    assert score_res.score == 0.2
    assert score_res.komponenten.anzahl_meldungen_12m == 5

def test_score_mixed_signals(scorer, company):
    # Capital increase + Shareholder change + 2 others
    announcements = [
        AnnouncementRecord(
            firmen_id="HRB 123456",
            firmenname="Test GmbH",
            publikationsdatum=date.today(),
            kategorie="Kapitalerhöhung",
            betrag_eur=100000.0,
            betrag_roh="EUR 100.000",
            volltext_snippet="Snippet",
            quelle_url="url",
            abfrage_timestamp=datetime.now(UTC)
        ),
        AnnouncementRecord(
            firmen_id="HRB 123456",
            firmenname="Test GmbH",
            publikationsdatum=date.today(),
            kategorie="Gesellschafterliste",
            betrag_eur=None,
            betrag_roh=None,
            volltext_snippet="Snippet",
            quelle_url="url",
            abfrage_timestamp=datetime.now(UTC)
        )
    ]
    score_res = scorer.score(company, announcements)
    
    # 0.5*1.0 + 0.3*1.0 + 0.2*(log(3)/log(6)) 
    # log(3)/log(6) appx 0.613
    # 0.5 + 0.3 + 0.2*0.613 = 0.8 + 0.1226 = 0.9226
    assert score_res.score >= 0.8
    assert score_res.komponenten.kapitalerhoehung_detected
    assert score_res.komponenten.gesellschafterwechsel_detected
