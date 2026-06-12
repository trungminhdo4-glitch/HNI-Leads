"""Kalibrierungs-Tests fuer Negativ-Signale in Liquidity-/Luxury-Scoring.

Fixiert Verhalten, das Lead-Qualitaet direkt steuert:
- Meldungen ausserhalb des 12-Monats-Fensters duerfen NICHT boosten
- Score-Clamping [0,1] haelt auch unter maximalem Bonus-Stacking
- bekannte Charakteristik (dokumentiert, kein Bug-Fix hier): im
  Announcements-Pfad wird company.status NICHT gedaempft — eine geloeschte
  Firma mit frischer Kapitalerhoehung scored hoch; Daempfung passiert erst
  im ConfidenceAggregator (insolvenz_flag). Aenderung = Owner-Entscheidung.
Nur synthetische Fixtures.
"""
from datetime import UTC, date, datetime, timedelta

import pytest

from legal_osint_tracker.models.entities import AnnouncementRecord, CompanyRecord
from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.liquidity_scorer import LiquidityScorer
from legal_osint_tracker.pipelines.luxury_scorer import LuxuryScorer

WINDOW_MONTHS = 12
STALE_DAYS = int(30.437 * WINDOW_MONTHS) + 40  # sicher ausserhalb des Fensters


def _company(**overrides) -> CompanyRecord:
    base = dict(
        firmenname="Test GmbH",
        register_nr="HRB 999999",
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="Charlottenburg",
        status="aktiv",
        letzte_eintragung_datum=date(2024, 1, 1),
        quelle_url="http://example.invalid",
        abfrage_timestamp=datetime.now(UTC),
    )
    base.update(overrides)
    return CompanyRecord(**base)


def _announcement(days_ago: int, kategorie: str = "Kapitalerhöhung", betrag=2_500_000.0):
    return AnnouncementRecord(
        firmen_id="HRB 999999",
        firmenname="Test GmbH",
        publikationsdatum=date.today() - timedelta(days=days_ago),
        kategorie=kategorie,
        betrag_eur=betrag,
        betrag_roh=str(betrag),
        volltext_snippet="synthetisch",
        quelle_url="http://example.invalid/a",
        abfrage_timestamp=datetime.now(UTC),
    )


@pytest.fixture
def scorer():
    return LiquidityScorer()


def test_stale_kapitalerhoehung_outside_window_does_not_boost(scorer):
    """Eine 13 Monate alte Kapitalerhoehung darf kein Exit-Signal mehr sein."""
    stale = [_announcement(days_ago=STALE_DAYS)]
    result = scorer.score(_company(), stale)
    assert result.komponenten.kapitalerhoehung_detected is False
    assert result.komponenten.anzahl_meldungen_12m == 0
    fresh = [_announcement(days_ago=1)]
    fresh_result = scorer.score(_company(), fresh)
    assert fresh_result.komponenten.kapitalerhoehung_detected is True
    assert fresh_result.score > result.score


def test_liquidity_clamped_to_one_under_maximal_stacking(scorer):
    """Kap + Gesellschafterwechsel + 5 Meldungen + Umsatz-Tier + Branche + Bilanz + CR <= 1.0."""
    company = _company(
        firmenname="Mega Immobilien Projektentwicklung Bau Holding GmbH",
        eigenkapital_eur=99_000_000.0,
        umsatz_eur=99_000_000.0,
    )
    announcements = [
        _announcement(days_ago=1, betrag=60_000_000.0),
        _announcement(days_ago=2, kategorie="Gesellschafterliste", betrag=None),
        _announcement(days_ago=3, kategorie="Bekanntmachung", betrag=None),
        _announcement(days_ago=4, kategorie="Bekanntmachung", betrag=None),
        _announcement(days_ago=5, kategorie="Bekanntmachung", betrag=None),
    ]
    result = scorer.score(company, announcements, cross_reference_hit=True)
    assert 0.0 <= result.score <= 1.0
    assert result.score == 1.0  # Stacking laeuft real ueber 1.0 -> Clamp greift


def test_liquidity_never_negative_for_minimal_company(scorer):
    ug = _company(rechtsform="UG (haftungsbeschränkt)", firmenname="Mini UG (haftungsbeschränkt)")
    assert scorer.score(ug, []).score == 0.0
    geloescht = _company(status="geloescht")
    assert scorer.score(geloescht, []).score == 0.05


def test_documented_gap_deleted_company_with_fresh_signals_scores_high(scorer):
    """CHARAKTERISTIK (kein Soll-Zustand): status='geloescht' daempft den
    Announcements-Pfad NICHT. Wenn dieser Test bricht, wurde das Verhalten
    geaendert — dann PRIVACY/Scoring-Doku und diesen Test anpassen."""
    deleted = _company(status="geloescht")
    result = scorer.score(deleted, [_announcement(days_ago=1)])
    assert result.score >= 0.5


# ---------------------------------------------------------------------------
# LuxuryScorer
# ---------------------------------------------------------------------------
def _profile(**kw) -> HNIProfile:
    base = {"entity_type": "juristische_person", "name": "Neutral GmbH"}
    base.update(kw)
    return HNIProfile(**base)


def test_luxury_clamped_to_one_with_all_signals():
    p = _profile(liquidity_score=0.9, has_ma_listing=True, name="Villa Grunewald Penthouse GmbH")
    scored = LuxuryScorer().score(
        p,
        listing_text="Exklusives Penthouse in Grunewald fuer EUR 4.500.000",
        company_address="Grunewald, Berlin",
    )
    assert 0.0 <= scored.luxury_score <= 1.0
    assert len(scored.luxury_signals) >= 4


def test_luxury_zero_without_any_signal():
    p = _profile(liquidity_score=0.1)
    scored = LuxuryScorer().score(p, listing_text="Lagerhalle am Stadtrand", company_address="")
    assert scored.luxury_score == 0.0
    assert scored.luxury_signals == []


def test_luxury_liquidity_threshold_is_strictly_above_065():
    """Grenzwert-Kalibrierung: 0.65 ist NICHT genug, knapp darueber schon."""
    at_threshold = LuxuryScorer().score(_profile(liquidity_score=0.65), listing_text="x")
    above = LuxuryScorer().score(_profile(liquidity_score=0.651), listing_text="x")
    assert at_threshold.luxury_score == 0.0
    assert above.luxury_score == pytest.approx(0.15)
