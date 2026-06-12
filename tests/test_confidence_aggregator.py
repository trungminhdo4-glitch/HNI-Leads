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


def test_insolvenz_flag_gates_confidence_to_zero_by_default() -> None:
    """Eine insolvente Entität ist KEIN HNI-Käufer: trotz Maximalsignalen → 0.0."""
    p = _p(liquidity_score=1.0, luxury_score=1.0, has_ma_listing=True, insolvenz_flag=True)
    ba = BAIntentResult(
        company_name="T",
        acquisition_intent=True,
        investment_intent=True,
        real_estate_intent=True,
        matched_keywords=[],
        intent_score=1.0,
    )
    o = ConfidenceAggregator().aggregate(p, ba)
    assert o.confidence == 0.0


def test_insolvenz_penalty_configurable(monkeypatch) -> None:
    """settings.olf.insolvenz_penalty schwächt das Gate ab (statt harter 0.0)."""
    import legal_osint_tracker.pipelines.confidence_aggregator as ca

    monkeypatch.setattr(
        ca,
        "get_olf_settings",
        lambda: {
            "confidence_weights": {
                "liquidity": 0.35,
                "luxury": 0.25,
                "ba_intent": 0.25,
                "ma_listing": 0.15,
            },
            "insolvenz_penalty": 0.5,
        },
    )
    p = _p(liquidity_score=1.0, luxury_score=0.0, insolvenz_flag=True)  # raw=0.35
    o = ca.ConfidenceAggregator().aggregate(p, None)
    assert o.confidence == pytest.approx(0.175, rel=0, abs=1e-9)  # 0.35 * 0.5


def test_non_insolvent_profile_unchanged() -> None:
    """Kein insolvenz_flag → Score exakt wie zuvor (Regressionsschutz)."""
    p = _p(liquidity_score=1.0, luxury_score=0.0, has_ma_listing=False, insolvenz_flag=False)
    o = ConfidenceAggregator().aggregate(p, None)
    assert o.confidence == pytest.approx(0.35, rel=0, abs=1e-9)
