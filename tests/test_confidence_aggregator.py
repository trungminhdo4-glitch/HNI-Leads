"""Tests für den gewichteten ``ConfidenceAggregator`` (settings.olf)."""

from __future__ import annotations

import pytest

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.ba_intent_nlp import BAIntentResult
from legal_osint_tracker.pipelines.confidence_aggregator import ConfidenceAggregator


def _p(**kw: object) -> HNIProfile:
    d = {
        "entity_type": "juristische_person",
        "name": "T",
        "register_nr": "H1",
        "liquidity_score": 0.0,
        "luxury_score": 0.0,
        "confidence": 0.0,
    }
    d.update(kw)
    return HNIProfile(**d)


def test_formula_matches_yaml_weights() -> None:
    """0.35*0.2 + 0.25*0.4 + 0.25*0.8 + 0.15*1.0 = 0.52"""
    p = _p(liquidity_score=0.2, luxury_score=0.4, has_ma_listing=True)
    ba = BAIntentResult(
        company_name="T",
        acquisition_intent=True,
        investment_intent=False,
        real_estate_intent=False,
        matched_keywords=[],
        intent_score=0.8,
    )
    o = ConfidenceAggregator().aggregate(p, ba)
    assert o.confidence == pytest.approx(0.52, rel=0, abs=1e-9)
    p_orig = p
    assert p_orig.confidence == 0.0
    assert p is not o


def test_ba_intent_none_counts_as_zero() -> None:
    p = _p(liquidity_score=1.0, luxury_score=0.0, has_ma_listing=False)
    o = ConfidenceAggregator().aggregate(p, None)
    assert o.confidence == pytest.approx(0.35, rel=0, abs=1e-9)


def test_clamp_at_one() -> None:
    p = _p(liquidity_score=1.0, luxury_score=1.0, has_ma_listing=True)
    ba = BAIntentResult(
        company_name="T",
        acquisition_intent=True,
        investment_intent=True,
        real_estate_intent=True,
        matched_keywords=[],
        intent_score=1.0,
    )
    o = ConfidenceAggregator().aggregate(p, ba)
    assert o.confidence == 1.0
