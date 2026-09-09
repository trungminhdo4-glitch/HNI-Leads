"""Baukultur source failure semantics — a dead source must not look healthy.

RED basis (2026-09-10, live code read): BaukulturCrawler.fetch_projects()
caught every request failure and returned [], and the v3 pre-loop logged
nothing on empty and only debug on exception (which can never fire, since
fetch swallows everything). A permanent 404 therefore degrades to
baukultur_involved=0 for all leads with no visible reason — the operator
cannot distinguish "no Berlin projects" from "source is down".
No network: session.get is mocked; classification is pure logic.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests

from legal_osint_tracker.crawlers.baukultur_crawler import BaukulturCrawler


def _crawler_with_get(effect) -> BaukulturCrawler:
    crawler = BaukulturCrawler()
    session = MagicMock()
    session.get.side_effect = effect
    crawler._session = session
    return crawler


def _http_error(status_code: int) -> requests.HTTPError:
    response = requests.Response()
    response.status_code = status_code
    error = requests.HTTPError(f"{status_code} Client Error")
    error.response = response
    return error


def test_permanent_404_is_classified_not_silent(caplog):
    """Kern-Defekt: 404 muss PERMANENT_FAILURE sein, nicht []."""
    crawler = _crawler_with_get(_http_error(404))
    with caplog.at_level("WARNING", logger="legal_osint_tracker.crawlers.baukultur_crawler"):
        projects = crawler.fetch_projects()
    assert projects == []
    status = crawler.source_status()
    assert status["status"] == "PERMANENT_FAILURE"
    assert status["status_code"] == 404
    assert any("PERMANENT" in message for message in caplog.messages)


def test_temporary_503_is_retryable():
    crawler = _crawler_with_get(_http_error(503))
    assert crawler.fetch_projects() == []
    status = crawler.source_status()
    assert status["status"] == "TEMPORARY_FAILURE"
    assert status["status_code"] == 503


def test_rate_limit_429_is_temporary_not_permanent():
    crawler = _crawler_with_get(_http_error(429))
    assert crawler.fetch_projects() == []
    assert crawler.source_status()["status"] == "TEMPORARY_FAILURE"


def test_connection_error_is_temporary():
    crawler = _crawler_with_get(requests.ConnectionError("dns failure"))
    assert crawler.fetch_projects() == []
    assert crawler.source_status()["status"] == "TEMPORARY_FAILURE"


def test_empty_200_page_is_valid_empty_not_failure():
    session = MagicMock()
    response = MagicMock()
    response.status_code = 200
    response.text = "<html><body><p>Keine Projekte</p></body></html>"
    response.raise_for_status.return_value = None
    session.get.return_value = response
    crawler = BaukulturCrawler()
    crawler._session = session
    assert crawler.fetch_projects() == []
    assert crawler.source_status()["status"] == "VALID_EMPTY"


def test_berlin_project_parses_as_success():
    html = (
        "<html><body><article><h2>Neubau Quartier Berlin Mitte</h2>"
        "<p>Berlin: Bauherr: Musterbau GmbH. Investitionsvolumen: 25 Mio EUR.</p>"
        "</article></body></html>"
    )
    session = MagicMock()
    response = MagicMock()
    response.status_code = 200
    response.text = html
    response.raise_for_status.return_value = None
    session.get.return_value = response
    crawler = BaukulturCrawler()
    crawler._session = session
    projects = crawler.fetch_projects()
    assert len(projects) == 1
    assert projects[0].bauherr == "Musterbau GmbH"
    status = crawler.source_status()
    assert status["status"] == "SUCCESS"
    assert status["project_count"] == 1


def test_fresh_crawler_reports_not_run():
    assert BaukulturCrawler().source_status()["status"] == "NOT_RUN"


def test_malformed_status_is_never_ok():
    """Falsifier: unbekannter Zustand darf nicht als gesund gelten."""
    crawler = BaukulturCrawler()
    crawler.last_status = "BOGUS"
    assert crawler.source_status()["status"] == "BOGUS"
    assert crawler.source_status()["healthy"] is False
