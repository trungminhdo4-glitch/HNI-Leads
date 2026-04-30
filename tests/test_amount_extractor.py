import pytest
from legal_osint_tracker.pipelines.amount_extractor import AmountExtractor

@pytest.fixture
def extractor():
    # Load without spacy for unit tests to keep it fast if possible
    # or just let it load since it's already installed.
    return AmountExtractor()

def test_extract_eur_prefix(extractor):
    text = "Die Erhöhung beträgt EUR 2.500.000,00."
    assert extractor.extract(text) == 2500000.0

def test_extract_euro_suffix(extractor):
    text = "Ein Betrag von 1.234.567,89 Euro wurde gemeldet."
    assert extractor.extract(text) == 1234567.89

def test_extract_mio_format(extractor):
    text = "Das Kapital wurde um 1,5 Mio. EUR erhöht."
    assert extractor.extract(text) == 1500000.0

def test_extract_auf_eur_erhoeht(extractor):
    text = "Das Stammkapital wurde auf EUR 750.000 erhöht."
    # Note: our regex for Pattern 4 needs to handle optional commas/dots
    # Currently _normalize_german_amount handles 750.000 (thousand dot)
    assert extractor.extract(text) == 750000.0

def test_extract_no_amount(extractor):
    text = "Es wurden keine finanziellen Details genannt."
    assert extractor.extract(text) is None

def test_extract_mixed_text(extractor):
    text = "Vorgang: Kapitalerhöhung; Summe: EUR 50.000,00; Datum: gestern."
    assert extractor.extract(text) == 50000.0
