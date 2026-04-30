"""OLF-Tier-Grenzen und Batch-Reihenfolge."""

from __future__ import annotations

import pytest

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.olf_classifier import OLFClassifier, OLFTier


def _p(conf: float) -> HNIProfile:
    return HNIProfile(
        entity_type="juristische_person",
        name="X",
        register_nr="H1",
        confidence=conf,
    )


def test_tier_boundaries() -> None:
    c = OLFClassifier()
    assert c.classify(_p(0.70)) == OLFTier.HOT
    assert c.classify(_p(0.69)) == OLFTier.WARM
    assert c.classify(_p(0.45)) == OLFTier.WARM
    assert c.classify(_p(0.44)) == OLFTier.POOL
    assert c.classify(_p(0.20)) == OLFTier.POOL
    assert c.classify(_p(0.19)) == OLFTier.DISCARD


def test_classify_batch_order() -> None:
    c = OLFClassifier()
    a = _p(0.5)
    b = _p(0.3)
    out = c.classify_batch([a, b])
    assert len(out) == 2
    assert out[0][0].name == a.name
    assert out[1][0].name == b.name
    assert out[0][0].olf_tier == "WARM"


def test_hot_maxed_signals() -> None:
    c = OLFClassifier()
    p = HNIProfile(
        entity_type="juristische_person",
        name="Max",
        register_nr="H2",
        liquidity_score=1.0,
        luxury_score=1.0,
        confidence=1.0,
        has_ma_listing=True,
    )
    assert c.classify(p) == OLFTier.HOT
