"""Tests für den OLF-Empfehlungs-Traceability-Vertrag.

Kette: OLF-Tier <- confidence <- score_components <- evidence_ids
<- source records; dazu contradicting (Falsifier) und missing (Lücken).

Jeder Positivfall hat eine Negativkontrolle: bekannter schlechter Input
muss aus dem richtigen Grund scheitern (kein HOT ohne Belege, kein
Verlust von Negativ-Evidenz im Merge).
"""

from __future__ import annotations

from typing import Any

import pytest

from legal_osint_tracker.models.hni_profile import HNIProfile, merge_profiles
from legal_osint_tracker.pipelines.ba_intent_nlp import BAIntentResult
from legal_osint_tracker.pipelines.confidence_aggregator import ConfidenceAggregator
from legal_osint_tracker.pipelines.evidence_trace import (
    derive_contradicting_evidence,
    derive_evidence_ids,
    derive_missing_evidence,
)
from legal_osint_tracker.pipelines.hinweis_generator import HinweisGenerator
from legal_osint_tracker.pipelines.olf_classifier import OLFClassifier, OLFTier


def _p(**kw: object) -> HNIProfile:
    d: dict[str, Any] = {
        "entity_type": "juristische_person",
        "name": "T GmbH",
        "register_nr": "HRB 123 B",
    }
    d.update(kw)  # type: ignore[arg-type]
    return HNIProfile(**d)  # type: ignore[arg-type]


def _ba(score: float = 0.8) -> BAIntentResult:
    return BAIntentResult(
        company_name="T GmbH",
        acquisition_intent=True,
        investment_intent=False,
        real_estate_intent=False,
        matched_keywords=[],
        intent_score=score,
    )


def test_aggregate_records_score_components_summing_to_confidence() -> None:
    """BEFORE-Lücke: Score war nicht in Komponenten zerlegbar."""
    p = _p(liquidity_score=0.2, luxury_score=0.4, has_ma_listing=True)
    o = ConfidenceAggregator().aggregate(p, _ba(0.8))
    assert o.confidence == pytest.approx(0.52, abs=1e-9)
    assert o.score_components == pytest.approx(
        {"liquidity": 0.07, "luxury": 0.10, "ba_intent": 0.20, "ma_listing": 0.15},
        abs=1e-9,
    )
    assert sum(o.score_components.values()) == pytest.approx(o.confidence, abs=1e-9)
    # Eingabeprofil bleibt unverändert (frozen-Vertrag).
    assert p.score_components == {}
    assert p.confidence == 0.0


def test_aggregate_links_evidence_ids_to_source_records() -> None:
    p = _p(
        sources=["handelsregister:https://example.invalid/hr/123"],
        impressum_url="https://example.invalid/impressum",
    )
    o = ConfidenceAggregator().aggregate(p, None)
    assert "handelsregister:https://example.invalid/hr/123" in o.evidence_ids
    assert "impressum:https://example.invalid/impressum" in o.evidence_ids
    assert "register:HRB 123 B" in o.evidence_ids
    assert o.contradicting_evidence == []


def test_insolvent_profile_carries_falsifier_and_never_hot() -> None:
    """Negativkontrolle: Maximalsignale + Insolvenz -> 0.0 + DISCARD, nie HOT."""
    p = _p(
        liquidity_score=1.0,
        luxury_score=1.0,
        has_ma_listing=True,
        insolvenz_flag=True,
        sources=["handelsregister:x"],
    )
    o = ConfidenceAggregator().aggregate(p, _ba(1.0))
    assert o.confidence == 0.0
    assert o.contradicting_evidence == ["insolvenzverfahren"]
    assert derive_contradicting_evidence(o) == ["insolvenzverfahren"]
    assert OLFClassifier().classify(o) == OLFTier.DISCARD
    assert OLFClassifier().classify(o) != OLFTier.HOT


def test_missing_evidence_lists_gaps_and_clears_on_good_input() -> None:
    """Negativkontrolle: leeres Profil meldet alle Lücken ..."""
    bad = HNIProfile(entity_type="juristische_person", name="Leer GmbH")
    assert derive_missing_evidence(bad) == ["telefon", "email", "quelle", "register_nr"]
    assert derive_evidence_ids(bad) == []
    # ... restaurierter guter Input passiert.
    good = _p(
        kontakt_telefon="030 111",
        kontakt_email="info@example.invalid",
        sources=["handelsregister:x"],
    )
    assert derive_missing_evidence(good) == []


def test_merge_unions_evidence_and_recomputes_gaps() -> None:
    """Merge darf Belege/Falsifier nie verlieren; geschlossene Lücken bleiben zu."""
    a = _p(
        kontakt_telefon="030 111",
        sources=["hr"],
        evidence_ids=["hr", "register:HRB 123 B"],
        contradicting_evidence=["insolvenzverfahren"],
        score_components={"liquidity": 0.30, "luxury": 0.10},
    )
    b = _p(
        kontakt_email="info@example.invalid",
        sources=["ba"],
        evidence_ids=["ba"],
        score_components={"liquidity": 0.10, "luxury": 0.25},
    )
    m = merge_profiles(a, b)
    assert m.evidence_ids == ["hr", "register:HRB 123 B", "ba"]
    assert m.contradicting_evidence == ["insolvenzverfahren"]
    assert m.score_components == {"liquidity": 0.30, "luxury": 0.25}
    # Telefon (aus a) + E-Mail (aus b) + Quelle + Register-Nr -> keine Lücke.
    assert m.missing_evidence == []


def test_merge_keeps_open_gap_when_both_sides_lack_contact() -> None:
    """Negativkontrolle: beidseitig fehlendes Telefon bleibt gemeldet."""
    m = merge_profiles(_p(sources=["hr"]), _p(sources=["ba"]))
    assert "telefon" in m.missing_evidence
    assert "email" in m.missing_evidence


def test_hinweis_suffix_reports_count_and_gaps_without_none() -> None:
    p = _p(sources=["handelsregister:x"], kontakt_telefon="030 111")
    out = HinweisGenerator().generate(p)
    assert "Belege: 2" in out  # sources[0] + register-Nr
    assert "fehlt: E-Mail" in out
    assert "None" not in out


def test_hinweis_suffix_full_coverage_reports_no_gaps() -> None:
    p = _p(
        sources=["handelsregister:x"],
        kontakt_telefon="030 111",
        kontakt_email="info@example.invalid",
    )
    out = HinweisGenerator().generate(p)
    assert "Belege: 2" in out
    assert "fehlt:" not in out
