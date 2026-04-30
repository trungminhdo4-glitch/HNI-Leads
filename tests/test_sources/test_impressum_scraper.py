"""Tests für ImpressumScraper (requests gemockt)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import requests

from legal_osint_tracker.sources.impressum_scraper import ImpressumScraper, extract_phone_robust


@pytest.fixture
def scraper_no_sleep() -> ImpressumScraper:
    s = ImpressumScraper()
    s._sleep = lambda: None  # type: ignore[method-assign]
    return s


def test_website_direct_impressum_found(scraper_no_sleep: ImpressumScraper) -> None:
    html = """<!DOCTYPE html><html><body>
    <p>Telefon: +49 30 12345678</p>
    <p>E-Mail: hallo@beispiel.de</p>
    <p>Geschäftsführer:</p><p>Max Mustermann</p>
    </body></html>"""
    resp_ok = MagicMock()
    resp_ok.status_code = 200
    resp_ok.text = html
    resp_ok.headers = {"Content-Type": "text/html; charset=utf-8"}

    resp_404 = MagicMock()
    resp_404.status_code = 404

    def side_effect(url: str, **_kwargs):  # type: ignore[no-untyped-def]
        if url.endswith("/impressum"):
            return resp_ok
        return resp_404

    with patch.object(scraper_no_sleep._session, "get", side_effect=side_effect):
        r = scraper_no_sleep.find_and_scrape("Test GmbH", "https://www.beispiel.de")

    assert r.scrape_erfolgreich is True
    assert r.telefon and "12345678" in r.telefon.replace(" ", "")
    assert r.email == "hallo@beispiel.de"
    assert r.impressum_url and "impressum" in r.impressum_url


def test_ddg_then_impressum(scraper_no_sleep: ImpressumScraper) -> None:
    ddg_html = """
    <html><body>
    <a class="result__a" href="/l/?uddg=https%3A%2F%2Fcorp.testsite.example">x</a>
    </body></html>"""
    impressum_html = "<html><body>Tel: 030 998877</body></html>"

    def side_effect(url: str, **_kwargs):  # type: ignore[no-untyped-def]
        if "duckduckgo.com" in url:
            r = MagicMock()
            r.status_code = 200
            r.text = ddg_html
            r.headers = {"Content-Type": "text/html"}
            return r
        if "testsite.example" in url and "impressum" in url:
            r = MagicMock()
            r.status_code = 200
            r.text = impressum_html
            r.headers = {"Content-Type": "text/html"}
            return r
        r = MagicMock()
        r.status_code = 404
        return r

    with patch.object(scraper_no_sleep._session, "get", side_effect=side_effect):
        out = scraper_no_sleep.find_and_scrape("Muster GmbH", None)

    assert out.scrape_erfolgreich is True
    assert out.telefon and "998877" in out.telefon.replace(" ", "")
    assert out.website == "https://corp.testsite.example"


def test_no_impressum_all_paths_fail(scraper_no_sleep: ImpressumScraper) -> None:
    resp_404 = MagicMock()
    resp_404.status_code = 404

    with patch.object(scraper_no_sleep._session, "get", return_value=resp_404):
        out = scraper_no_sleep.find_and_scrape("Leer GmbH", "https://www.niemand.example")

    assert out.scrape_erfolgreich is False
    assert out.fehler


def test_phone_formats(scraper_no_sleep: ImpressumScraper) -> None:
    assert scraper_no_sleep._pick_telefon("Tel.: +49 30 12345678") == "+49 30 12345678"
    assert scraper_no_sleep._pick_telefon("Telefon 030 / 123 456") == "030 / 123 456"
    assert scraper_no_sleep._pick_telefon("nur text ohne nummer") is None


def test_timeout_sets_failure(scraper_no_sleep: ImpressumScraper) -> None:
    def boom(*_a, **_kw):  # type: ignore[no-untyped-def]
        raise requests.Timeout("timed out")

    with patch.object(scraper_no_sleep._session, "get", side_effect=boom):
        out = scraper_no_sleep.find_and_scrape("Timeout GmbH", "https://timeout.example")

    assert out.scrape_erfolgreich is False
    assert out.fehler


def test_email_prefers_non_generic(scraper_no_sleep: ImpressumScraper) -> None:
    text = "info@test.de vertrieb@firma.de kontakt@firma.de"
    assert scraper_no_sleep._pick_email(text) == "vertrieb@firma.de"


def test_extract_phone_robust_international_and_local() -> None:
    assert extract_phone_robust("<div>+49 175 88 35 010</div>") and "+49" in (
        extract_phone_robust("<div>+49 175 88 35 010</div>") or ""
    )
    out_local = extract_phone_robust("<p>030 / 123-456</p>")
    assert out_local == "+49 30 123456"
    tel_line = extract_phone_robust("<p>Tel.: +49 30 887 742 50</p>")
    assert tel_line and "887" in tel_line.replace(" ", "")


def test_extract_phone_robust_invalid_returns_rawish_without_crash() -> None:
    out = extract_phone_robust("<p>Keine echte Nummer hier 12</p>")
    assert out is None or isinstance(out, str)

