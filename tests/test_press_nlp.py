import pytest
from datetime import date
from legal_osint_tracker.models.entities import PressArticle
from legal_osint_tracker.pipelines.press_nlp import PressNLPPipeline

@pytest.fixture
def pipeline():
    return PressNLPPipeline()

def test_enrich_extracts_companies(pipeline):
    article = PressArticle(
        titel="Exit bei der Mustermann GmbH",
        quelle="test.de",
        publikationsdatum=date.today(),
        url="http://test.de",
        snippet="Die Mustermann GmbH wurde für 10 Mio EUR verkauft. Hans Müller gratuliert.",
        firmen_kandidaten=[],
        betrag_eur=None,
        exit_signal_score=0.5
    )
    
    enriched = pipeline.enrich(article)
    assert "Mustermann GmbH" in enriched.firmen_kandidaten
    assert enriched.betrag_eur == 10000000.0

def test_enrich_anonymizes_person(pipeline):
    article = PressArticle(
        titel="Neuer Investor",
        quelle="test.de",
        publikationsdatum=date.today(),
        url="http://test.de",
        snippet="Max Mustermann von der Alpha AG hat investiert.",
        firmen_kandidaten=[],
        betrag_eur=None,
        exit_signal_score=0.1
    )
    
    enriched = pipeline.enrich(article)
    assert "[PERSON]" in enriched.snippet
    assert "Max Mustermann" not in enriched.snippet
    assert "Alpha AG" in enriched.firmen_kandidaten

def test_is_legal_entity_logic(pipeline):
    assert pipeline._is_legal_entity("Siemens AG") is True
    assert pipeline._is_legal_entity("Startup Berlin") is False
    assert pipeline._is_legal_entity("Holding SE") is True

def test_empty_orgs_return_none(pipeline):
    article = PressArticle(
        titel="Sonniges Wetter in Berlin",
        quelle="test.de",
        publikationsdatum=date.today(),
        url="http://test.de",
        snippet="Keine Firmen hier.",
        firmen_kandidaten=[],
        betrag_eur=None,
        exit_signal_score=0.0
    )
    enriched = pipeline.enrich(article)
    assert len(enriched.firmen_kandidaten) == 0
