"""Tests für ``HNIProfile`` und ``merge_profiles``.

Die Edge-Case-Tests fixieren das Merge-Verhalten der Duplikat-Auflösung
(genutzt im Kuzu-Sync von run_discovery_v3) — Drift hier würde stillschweigend
Leads verfälschen (falsche Scores, verlorene Insolvenz-Flags, falsche Tier).
"""

from __future__ import annotations

from datetime import datetime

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


def _p(**kw) -> HNIProfile:
    base = {"entity_type": "juristische_person", "name": "X GmbH"}
    base.update(kw)
    return HNIProfile(**base)


def test_merge_insolvenz_flag_survives_in_both_directions() -> None:
    """Insolvenz darf durch einen Merge NIE verloren gehen (Lead-Qualität/Compliance)."""
    insolvent = _p(insolvenz_flag=True)
    clean = _p(insolvenz_flag=False)
    assert merge_profiles(insolvent, clean).insolvenz_flag is True
    assert merge_profiles(clean, insolvent).insolvenz_flag is True


def test_merge_register_nr_first_profile_wins_on_conflict() -> None:
    """Dokumentiert die Asymmetrie: bei Konflikt gewinnt a (Aufrufer-Reihenfolge zählt)."""
    a = _p(register_nr="HRB 1 B")
    b = _p(register_nr="HRB 2 B")
    assert merge_profiles(a, b).register_nr == "HRB 1 B"
    assert merge_profiles(b, a).register_nr == "HRB 2 B"
    # None auf einer Seite: die gefüllte Seite gewinnt unabhängig von der Reihenfolge
    assert merge_profiles(_p(register_nr=None), b).register_nr == "HRB 2 B"


def test_merge_olf_tier_ordering_and_none() -> None:
    assert merge_profiles(_p(olf_tier="POOL"), _p(olf_tier="HOT")).olf_tier == "HOT"
    assert merge_profiles(_p(olf_tier="HOT"), _p(olf_tier="DISCARD")).olf_tier == "HOT"
    assert merge_profiles(_p(olf_tier=None), _p(olf_tier="WARM")).olf_tier == "WARM"
    assert merge_profiles(_p(olf_tier=None), _p(olf_tier=None)).olf_tier is None


def test_merge_created_at_keeps_earliest_discovery() -> None:
    early = _p(created_at=datetime(2026, 1, 1, 12, 0, 0))
    late = _p(created_at=datetime(2026, 6, 1, 12, 0, 0))
    assert merge_profiles(late, early).created_at == datetime(2026, 1, 1, 12, 0, 0)


def test_merge_empty_strings_normalize_to_none_in_text_fields() -> None:
    """_longer_text: zwei leere/whitespace-Texte dürfen nicht als '' persistieren."""
    m = merge_profiles(_p(hinweis=""), _p(hinweis="   "))
    assert m.hinweis is None
    m2 = merge_profiles(_p(hinweis=""), _p(hinweis="echter Hinweis"))
    assert m2.hinweis == "echter Hinweis"


def test_merge_exit_value_none_vs_zero() -> None:
    """None+None bleibt None (kein Exit bekannt) — None+0.0 wird 0.0 (Exit mit Wert 0)."""
    assert merge_profiles(_p(), _p()).exit_value_eur is None
    assert merge_profiles(_p(exit_value_eur=0.0), _p()).exit_value_eur == 0.0
    assert merge_profiles(_p(), _p(exit_value_eur=2_500_000.0)).exit_value_eur == 2_500_000.0


def test_merge_sources_dedupe_preserves_first_seen_order() -> None:
    a = _p(sources=["hr", "ba"])
    b = _p(sources=["ba", "impressum", "hr"])
    assert merge_profiles(a, b).sources == ["hr", "ba", "impressum"]


def test_merge_contact_fields_prefer_a_then_b() -> None:
    a = _p(kontakt_email=None, kontakt_telefon="030 111")
    b = _p(kontakt_email="info@x.de", kontakt_telefon="030 222")
    m = merge_profiles(a, b)
    assert m.kontakt_email == "info@x.de"
    assert m.kontakt_telefon == "030 111"
