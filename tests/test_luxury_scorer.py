"""Tests für den Luxus-Scorer (regelbasiert, 0–1)."""

from __future__ import annotations

import pytest

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.luxury_scorer import (
    LABEL_DISTRICT,
    LABEL_LIQUIDITY,
    LABEL_MA,
    LABEL_PRICE_1M,
    LuxuryScorer,
)

_BASE = HNIProfile(entity_type="juristische_person", name="Test GmbH", register_nr="H1")


def test_zero_on_empty() -> None:
    s = LuxuryScorer()
    p = s.score(_BASE, "")
    assert p.luxury_score == 0.0
    assert p.luxury_signals == []


def test_bezirk_from_company_address() -> None:
    s = LuxuryScorer()
    p = s.score(
        _BASE,
        "",
        company_address="Kurfürstendamm 42, 10709 Berlin-Charlottenburg",
    )
    assert LABEL_DISTRICT in p.luxury_signals
    assert p.luxury_score >= 0.29


def test_no_bezirk_plain_berlin_address() -> None:
    s = LuxuryScorer()
    p = s.score(_BASE, "", company_address="Musterstraße 1, 12345 Berlin")
    assert LABEL_DISTRICT not in p.luxury_signals


def test_district_rule() -> None:
    s = LuxuryScorer()
    p = s.score(_BASE, "Wohnung in Charlottenburg Nähe Kurfürstendamm")
    assert LABEL_DISTRICT in p.luxury_signals
    assert 0.29 <= p.luxury_score <= 0.31


def test_price_over_1m() -> None:
    s = LuxuryScorer()
    p = s.score(_BASE, "Kaufpreis EUR 1.500.000,00 verhandlungsbasis")
    assert LABEL_PRICE_1M in p.luxury_signals
    assert p.luxury_score >= 0.24


def test_keyword_villa() -> None:
    s = LuxuryScorer()
    p = s.score(_BASE, "Villa im Grünen, ruhig gelegen")
    assert any("luxury_keyword" in x for x in p.luxury_signals)
    assert p.luxury_score >= 0.19


def test_liquidity_gt_065() -> None:
    s = LuxuryScorer()
    hp = _BASE.model_copy(update={"liquidity_score": 0.7})
    p = s.score(hp, "Nur Fließtext")
    assert LABEL_LIQUIDITY in p.luxury_signals
    assert p.luxury_score >= 0.14


def test_ma_listing() -> None:
    s = LuxuryScorer()
    hp = _BASE.model_copy(update={"has_ma_listing": True})
    p = s.score(hp, "Kleinanzeige")
    assert LABEL_MA in p.luxury_signals
    assert p.luxury_score >= 0.09


def test_clamp_to_one() -> None:
    s = LuxuryScorer()
    hp = _BASE.model_copy(
        update={
            "liquidity_score": 0.7,
            "has_ma_listing": True,
        }
    )
    text = (
        "Charlottenburg " * 1
        + " EUR 5.000.000,00 "
        + "Penthouse Residenz Exklusiv Repräsentativ"
    )
    p = s.score(hp, text)
    assert p.luxury_score == pytest.approx(1.0, abs=0.01)
