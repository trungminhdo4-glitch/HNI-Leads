from datetime import date

from legal_osint_tracker.crawlers.bundesanzeiger import (
    BundesanzeigerCrawler,
    parse_german_number,
)


def test_parse_german_number():
    assert parse_german_number("1.234,56") == 1234.56
    assert parse_german_number("1234") == 1234.0
    assert parse_german_number("-500,00") == -500.0
    assert parse_german_number("EUR 2.345.001,9") == 2345001.9
    assert parse_german_number("1 234 567,89") == 1_234_567.89
    assert parse_german_number("kein wert") is None


def test_bundesanzeiger_record_mapping():
    crawler = BundesanzeigerCrawler()
    detail_html = """
    <html><head><title>Alpha Vermoegensverwaltung GmbH - Jahresabschluss 2023</title></head>
    <body>
    <p>Sitz: Berlin</p>
    <p>HRB 123456 B</p>
    <p>Bilanzsumme 1.234.567,89 EUR</p>
    <p>Eigenkapital 456.000,00 EUR</p>
    <p>Umsatzerlöse 987.654,00 EUR</p>
    <p>Jahresüberschuss 12.000,00 EUR</p>
    <p>Veröffentlichung am 15.04.2024</p>
    </body></html>
    """
    row = crawler._parse_detail(detail_html, "https://example.test/detail")
    rec = crawler.map_to_company_record(row)
    assert rec.firmenname.startswith("Alpha Vermoegensverwaltung")
    assert rec.register_nr == "HRB 123456 B"
    assert rec.sitz == "Berlin"
    assert rec.bilanzsumme_eur == 1234567.89
    assert rec.eigenkapital_eur == 456000.0
    assert rec.umsatz_eur == 987654.0
    assert rec.gewinn_verlust_eur == 12000.0
    assert rec.geschaeftsjahr == "2023"
    assert rec.veroeffentlichungsdatum == date(2024, 4, 15)


def test_bundesanzeiger_pagination(monkeypatch):
    page1 = """
    <html><body>
      <a href="/pub/de/veroeffentlichung-1">Jahresabschluss Alpha</a>
      <a rel="next" href="/pub/de/suche?page=2">Weiter</a>
    </body></html>
    """
    page2 = """
    <html><body>
      <a href="/pub/de/veroeffentlichung-2">Jahresabschluss Beta</a>
    </body></html>
    """
    detail1 = "<html><title>Alpha GmbH - Jahresabschluss 2023</title><body>Berlin HRB 1 B Bilanzsumme 1.000,00 Veröffentlichung am 01.01.2024</body></html>"
    detail2 = "<html><title>Beta GmbH - Jahresabschluss 2023</title><body>Berlin HRB 2 B Bilanzsumme 2.000,00 Veröffentlichung am 02.01.2024</body></html>"

    crawler = BundesanzeigerCrawler(delay_seconds=0, use_playwright=False)
    calls: list[tuple[str, dict | None]] = []

    def fake_request(url: str, params=None):
        calls.append((url, params))
        if "veroeffentlichung-1" in url:
            return detail1
        if "veroeffentlichung-2" in url:
            return detail2
        if "page=2" in url:
            return page2
        return page1

    monkeypatch.setattr(crawler, "_request_html", fake_request)
    recs = crawler.crawl_berlin_financial_reports(max_pages=3)
    assert len(recs) == 2
    assert any("page=2" in c[0] for c in calls)


def test_bundesanzeiger_rate_limiting(monkeypatch):
    crawler = BundesanzeigerCrawler(delay_seconds=3.0)
    slept: list[float] = []
    times = iter([10.0, 10.4, 10.5, 10.7, 11.0])

    monkeypatch.setattr("legal_osint_tracker.crawlers.base_scraper.time.sleep", lambda s: slept.append(s))
    monkeypatch.setattr("legal_osint_tracker.crawlers.base_scraper.time.time", lambda: next(times))

    crawler._last_request_ts = 10.0
    crawler._throttle()
    assert slept and slept[0] > 2.0
