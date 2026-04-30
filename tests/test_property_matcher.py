import pytest
import requests_mock
from legal_osint_tracker.pipelines.property_matcher import PropertyMatcher

@pytest.fixture
def matcher():
    return PropertyMatcher()

def test_fuzzy_match_positive(matcher):
    # Testing logic directly
    from rapidfuzz import fuzz
    # token_sort_ratio sorts the words first.
    # "Alpha Beta GmbH" -> "Alpha Beta GmbH"
    # "Beta Alpha GmbH" -> "Alpha Beta GmbH"
    score = fuzz.token_sort_ratio("Alpha Beta GmbH", "Beta Alpha GmbH") / 100.0
    assert score >= 0.75

def test_fuzzy_match_negative(matcher):
    from rapidfuzz import fuzz
    score = fuzz.token_sort_ratio("Alpha GmbH", "Beta Holding AG") / 100.0
    assert score < 0.75

def test_find_matches_mocked(matcher):
    url = "https://www.berlin.de/ba-mitte/politik-und-verwaltung/aemter/stadtentwicklungsamt/baugenehmigung/"
    mock_html = """
    <table>
        <tr><td>20.04.2026</td><td>Mustermann GmbH</td><td>Berliner Str. 1</td><td>Neubau</td></tr>
        <tr><td>21.04.2026</td><td>Andere AG</td><td>Weg 2</td><td>Umbau</td></tr>
    </table>
    """
    
    with requests_mock.Mocker() as m:
        m.get(url, text=mock_html)
        matches = matcher.find_matches(
            ["Mustermann GmbH"],
            bezirke=["mitte"],
            company_sitze=["Mitte"],
        )
        
        assert len(matches) == 1
        assert matches[0].firmenname == "Mustermann GmbH"
        assert matches[0].match_score == 1.0
        assert matches[0].adresse_geschaeftssitz == "Berliner Str. 1"

def test_find_matches_404_handling(matcher):
    url = "https://www.berlin.de/ba-nonexistent/politik-und-verwaltung/aemter/stadtentwicklungsamt/baugenehmigung/"
    
    with requests_mock.Mocker() as m:
        m.get(url, status_code=404)
        matches = matcher.find_matches(["Test GmbH"], bezirke=["nonexistent"])
        
        assert len(matches) == 0
