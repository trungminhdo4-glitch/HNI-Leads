"""Unit-Tests HandelsregisterClient — ohne echtes Netzwerk."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import pytest

from legal_osint_tracker.models.entities import CompanyRecord
from legal_osint_tracker.sources.handelsregister_client import (
    HandelsregisterClient,
    parse_structured_register_html,
)


HR_SEARCH_RESULT_SNIPPET = """<!DOCTYPE html><html><body>
<form name="ergebnissForm" method="post" action="/rp_web/sucheErgebnisse/welcome.xhtml">
<input type="hidden" name="ergebnissForm" value="ergebnissForm" />
<input type="hidden" name="javax.faces.ViewState" value="test_vs" />
</form>
<tbody id="ergebnissForm:selectedSuchErgebnisFormTable_data">
<tr data-ri="0" role="row"><td colspan="9" class="borderBottom3">
<table class="ui-panelgrid ui-widget" role="grid"><tbody>
<tr class="ui-panelgrid-even borderBottom1" role="row">
<td class="fontTableNameSize" colspan="5">Berlin  <span class="fontWeightBold"> Amtsgericht Berlin (Charlottenburg) HRB 123456  </span></td>
</tr>
<tr class="ui-panelgrid-odd" role="row">
<td class="paddingBottom20Px" colspan="5"><span class="marginLeft20">Mock Immobilien GmbH</span></td>
<td class="sitzSuchErgebnisse"><span class="verticalText">Berlin</span></td>
<td style="text-align:center"><span class="verticalText">aktuell</span></td>
<td colspan="2"></td>
</tr>
</tbody></table>
</td></tr>
</tbody>
</body></html>"""


@pytest.fixture
def hr_html_one_hit() -> str:
    return HR_SEARCH_RESULT_SNIPPET


def test_search_companies_empty_results_when_http_not_200() -> None:
    client = HandelsregisterClient()
    br = MagicMock()
    resp_bad = MagicMock()
    resp_bad.code = 503
    resp_bad.read.return_value = b""
    br.submit.return_value = resp_bad
    br.form.controls = []

    with patch.object(HandelsregisterClient, "_go_extended_search_form", return_value=True):
        with patch.object(HandelsregisterClient, "_new_browser", return_value=br):
            out = client.search_companies("Test", bundesland="Berlin", max_results=10)

    assert out == []


def test_search_companies_one_hit_mocked(hr_html_one_hit: str) -> None:
    client = HandelsregisterClient()
    br = MagicMock()
    resp_ok = MagicMock()
    resp_ok.code = 200
    resp_ok.read.return_value = hr_html_one_hit.encode("utf-8")
    br.submit.return_value = resp_ok
    br.geturl.return_value = "https://www.handelsregister.de/rp_web/sucheErgebnisse/welcome.xhtml?cid=1"
    br.form.controls = []

    with patch.object(HandelsregisterClient, "_go_extended_search_form", return_value=True):
        with patch.object(HandelsregisterClient, "_new_browser", return_value=br):
            out = client.search_companies("Immobilien", bundesland="Berlin", max_results=5)

    assert len(out) == 1
    assert isinstance(out[0], CompanyRecord)
    assert out[0].firmenname == "Mock Immobilien GmbH"
    assert "HRB 123456 B" in out[0].register_nr or out[0].register_nr.startswith("HRB")
    assert out[0].quelle_url.startswith("https://")
    assert "#hr_row=0" in out[0].quelle_url


def test_search_companies_parse_failure_returns_empty_logs(caplog: pytest.LogCaptureFixture) -> None:
    """Kaputtes HTML → ERROR + leere Liste, kein Raise."""
    caplog.set_level(logging.ERROR)
    client = HandelsregisterClient()
    br = MagicMock()
    resp_ok = MagicMock()
    resp_ok.code = 200
    resp_ok.read.return_value = b"<<<not html table>>>"
    br.submit.return_value = resp_ok
    br.geturl.return_value = "https://example.invalid/x"
    br.form.controls = []

    with patch.object(HandelsregisterClient, "_go_extended_search_form", return_value=True):
        with patch.object(HandelsregisterClient, "_new_browser", return_value=br):
            out = client.search_companies("x", max_results=5)

    assert out == []
    assert any("Keine Tabellenzeilen" in r.message for r in caplog.records)


def test_parse_structured_register_html_extracts_fields() -> None:
    html = """<html><body>
    <div>Geschäftsführer: Müller, Hans; Schmidt, Eva</div>
    <p>Unternehmensgegenstand: Vermietung von Büroflächen.</p>
    <span>Stammkapital: 25.000,00 EUR</span>
    </body></html>"""
    d = parse_structured_register_html(html)
    assert d["geschaeftsfuehrer"]
    assert "Müller" in (d["geschaeftsfuehrer"] or "")
    assert d["unternehmensgegenstand"]
    assert d["stammkapital_eur"] == 25000.0


def test_get_company_details_returns_placeholder_without_network() -> None:
    """Ohne gültige Session / POST nur Platzhalter-Dict (kein Crash)."""
    client = HandelsregisterClient()
    d = client.get_company_details("https://www.handelsregister.de/rp_web/welcome.xhtml#hr_row=0")
    assert d is not None
    assert list(d.keys()) == ["geschaeftsfuehrer", "unternehmensgegenstand", "stammkapital_eur"]
