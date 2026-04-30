"""FoundationCrawler: strukturierte Liste + gemocktes HTML."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from legal_osint_tracker.crawlers.foundation_crawler import FoundationCrawler


def test_team_list_selector_extracts_contacts() -> None:
    html = """
    <html><body>
    <ul class="team-list">
      <li>Vorsitzender Dr. Anna Schmidt</li>
      <li>Schatzmeister Bob Meyer</li>
    </ul>
    <p>Tel.: +49 30 12345678</p>
    </body></html>
    """
    cfg = {"sources": {"foundation_urls": [{"url": "https://fixture.example/gremium/", "org": "Test Org"}]}}

    with patch("legal_osint_tracker.crawlers.foundation_crawler.get_settings", return_value=cfg):
        with patch.object(FoundationCrawler, "_get_html", return_value=html):
            out = FoundationCrawler().fetch()

    assert len(out) >= 1
    names = {c.name for c in out}
    assert "Anna Schmidt" in names
    assert all(c.organization == "Test Org" for c in out)
    assert all(c.entity_subtype == "HNWI/Stiftung" for c in out)
    assert out[0].kontakt_telefon and "49" in out[0].kontakt_telefon


@patch("legal_osint_tracker.crawlers.foundation_crawler.get_nlp_model")
@patch.object(FoundationCrawler, "_get_html")
def test_fallback_uses_spacy_per(mock_html: MagicMock, mock_nlp: MagicMock) -> None:
    """Kein Selektor-Treffer → PER-Entities aus Rohtext."""
    html = "<html><body><p>Verwaltungsrat: Claudia Weber und Thomas Klein treffen sich.</p></body></html>"
    mock_html.return_value = html

    ent1 = MagicMock()
    ent1.label_ = "PER"
    ent1.text = "Claudia Weber"
    ent2 = MagicMock()
    ent2.label_ = "PER"
    ent2.text = "Thomas Klein"
    doc = MagicMock()
    doc.ents = (ent1, ent2)
    nlp_call = MagicMock(return_value=doc)
    mock_nlp.return_value = nlp_call

    cfg = {"sources": {"foundation_urls": [{"url": "https://fixture.example/plain/", "org": "Museum"}]}}

    with patch("legal_osint_tracker.crawlers.foundation_crawler.get_settings", return_value=cfg):
        out = FoundationCrawler().fetch()

    names = {c.name for c in out}
    assert "Claudia Weber" in names
    mock_nlp.assert_called_once()
    nlp_call.assert_called_once()
