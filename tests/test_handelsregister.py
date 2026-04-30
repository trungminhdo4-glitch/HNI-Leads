from legal_osint_tracker.crawlers.handelsregister import HandelsregisterCrawler


def test_extract_geschaeftsfuehrer_single_name() -> None:
    crawler = HandelsregisterCrawler()
    html = """
    <html><body>
      <p>Vertretungsberechtigung: Herr Max Mustermann</p>
    </body></html>
    """
    assert crawler.extract_geschaeftsfuehrer(html) == "Herr Max Mustermann"


def test_extract_geschaeftsfuehrer_multiple_names() -> None:
    crawler = HandelsregisterCrawler()
    html = """
    <html><body>
      <p>Geschäftsführer: Herr Max Mustermann; Frau Erika Musterfrau</p>
    </body></html>
    """
    assert crawler.extract_geschaeftsfuehrer(html) == "Herr Max Mustermann, Frau Erika Musterfrau"


def test_extract_geschaeftsfuehrer_missing_returns_none() -> None:
    crawler = HandelsregisterCrawler()
    html = "<html><body><p>Keine Vertretungsberechtigung angegeben.</p></body></html>"
    assert crawler.extract_geschaeftsfuehrer(html) is None
