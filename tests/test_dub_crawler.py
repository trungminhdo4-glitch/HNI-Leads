from datetime import date

from legal_osint_tracker.crawlers.dub_crawler import DUBCrawler
from legal_osint_tracker.models.entities import MAListingRecord


def test_dub_listing_parsing():
    html = """
    <html><body>
      <article class="listing-item">
        <a href="/angebot/123">Unternehmensnachfolge Maschinenbau Berlin</a>
        <div>Branche: Maschinenbau</div>
        <div>Standort: Berlin</div>
        <div>Kaufpreis: 1.200.000 - 2.400.000 EUR</div>
        <div>Umsatz: 3.500.000 EUR</div>
        <div>45 Mitarbeiter</div>
      </article>
    </body></html>
    """
    crawler = DUBCrawler(delay_seconds=0)
    rows = crawler.parse_dub_html(html)
    assert len(rows) == 1
    r = rows[0]
    assert isinstance(r, MAListingRecord)
    assert "Unternehmensnachfolge" in r.titel
    assert r.standort.lower().startswith("berlin")
    assert r.kaufpreis_min == 1200000.0
    assert r.kaufpreis_max == 2400000.0
    assert r.umsatz == 3500000.0
    assert r.mitarbeiter == 45
    assert r.listing_typ in ("Verkauf", "Nachfolge")
    assert r.erfasst_am == date.today()


def test_dub_record_validation():
    ok = MAListingRecord(
        titel="Test Listing",
        branche="IT",
        standort="Berlin",
        kaufpreis_min=None,
        kaufpreis_max=700000.0,
        umsatz=None,
        mitarbeiter=None,
        listing_typ="Verkauf",
        quelle_url="https://example.org/l/1",
        erfasst_am=date.today(),
    )
    assert ok.kaufpreis_max == 700000.0

    # Edge: optionale Felder dürfen leer sein, Pflichtfelder müssen gesetzt bleiben
    low_html = """
    <html><body><article><a href="/x">Kleines Objekt</a><div>Berlin</div><div>Kaufpreis: 450.000 EUR</div></article></body></html>
    """
    rows = DUBCrawler(delay_seconds=0).parse_dub_html(low_html)
    assert rows == []
