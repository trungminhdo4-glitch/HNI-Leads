"""Tests für ``BAIntentAnalyzer`` (Bundesanzeiger-Intents)."""

from __future__ import annotations

import pytest

from legal_osint_tracker.pipelines.ba_intent_nlp import (
    ACQUISITION_KEYWORDS,
    BAIntentAnalyzer,
    INVESTMENT_KEYWORDS,
    REAL_ESTATE_KEYWORDS,
)


def test_zero_on_empty() -> None:
    r = BAIntentAnalyzer().analyze("", "ACME")
    assert r.intent_score == 0.0
    assert not r.matched_keywords


def test_acquisition_group() -> None:
    r = BAIntentAnalyzer().analyze("Wir prüfen eine strategische Investition in X.", "ACME")
    assert r.acquisition_intent
    assert r.intent_score >= 0.39


def test_investment_group() -> None:
    r = BAIntentAnalyzer().analyze("Die Kapitalanlage im Konzern bleibt stabil.", "ACME")
    assert r.investment_intent
    assert 0.29 <= r.intent_score <= 0.31


def test_real_estate_group() -> None:
    r = BAIntentAnalyzer().analyze("Ausbau des Wohnportfolios in Berlin.", "ACME")
    assert r.real_estate_intent
    assert 0.29 <= r.intent_score <= 0.31


def test_clamp_to_one() -> None:
    t = " ".join(ACQUISITION_KEYWORDS) + " " + " ".join(INVESTMENT_KEYWORDS) + " " + " ".join(REAL_ESTATE_KEYWORDS)
    r = BAIntentAnalyzer().analyze(t, "ACME")
    assert r.intent_score == pytest.approx(1.0, abs=0.01)
