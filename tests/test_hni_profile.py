"""Tests für ``HNIProfile`` und ``merge_profiles``."""

from __future__ import annotations

from legal_osint_tracker.models.hni_profile import HNIProfile, merge_profiles


def test_hni_profile_defaults() -> None:
    p = HNIProfile(entity_type="juristische_person", name="X GmbH")
    assert p.liquidity_score == 0.0
    assert p.property_matches == []
    assert p.luxury_signals == []
    assert p.sources == []


def test_merge_profiles_dedupes_and_max_scores() -> None:
    a = HNIProfile(
        entity_type="juristische_person",
        name="A",
        register_nr="HRB 1",
        liquidity_score=0.3,
        luxury_score=0.2,
        sources=["handelsregister", "ba"],
    )
    b = HNIProfile(
        entity_type="juristische_person",
        name="A",
        register_nr="HRB 1",
        liquidity_score=0.5,
        luxury_score=0.4,
        sources=["ba", "impressum"],
    )
    m = merge_profiles(a, b)
    assert m.liquidity_score == 0.5
    assert m.luxury_score == 0.4
    assert m.confidence == max(a.confidence, b.confidence)
    assert set(m.sources) == {"ba", "handelsregister", "impressum"}
