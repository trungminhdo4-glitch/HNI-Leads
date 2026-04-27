"""
Tests für BundesanzeigerCrawler._parse_broad_scan und scan_recent_publications.

Alle Tests verwenden statische HTML-Fixtures, die der live verifizierten
Bundesanzeiger-Struktur (April 2026) entsprechen. Kein Playwright, kein Netzwerk.
"""
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from crawlers.bundesanzeiger import BundesanzeigerCrawler


# ---------------------------------------------------------------------------
# HTML-Fixtures (live verifizierte Struktur April 2026)
# ---------------------------------------------------------------------------

VALID_RESULT_HTML = """
<html><body>
<div class="result_container global-search">
  <div class="row sticky-top result_header">
    <div class="col-md-3">Name</div>
    <div class="col-md-2">Bereich</div>
    <div class="col-md-5">Information</div>
    <div class="col-md-2">V.-Datum</div>
  </div>
  <div class="row back">
    <div class="col-md-3">
      <div class="first">Muster Immobilien GmbHBerlin</div>
    </div>
    <div class="col-md-2">
      <div class="part">Gesellschafts-bekanntmachungen</div>
    </div>
    <div class="col-md-5">
      <div class="info">Kapitalerhöhung</div>
      <a href="/pub/de/suche-gesellschaftsbekanntmachungen?0-1.0-notice~content~content~actionRepeater-0-notice~content~content~action=&amp;noticeId=12345">Kapitalerhöhung</a>
    </div>
    <div class="col-md-2">
      <div class="date">24.04.2026</div>
    </div>
  </div>
  <div class="row">
    <div class="col-md-3">
      <div class="first">Seaventure Travel UG (haftungsbeschränkt)Baesweiler</div>
    </div>
    <div class="col-md-2">
      <div class="part">Gesellschafts-bekanntmachungen</div>
    </div>
    <div class="col-md-5">
      <div class="info">Liquidation</div>
      <a href="/pub/de/suche-gesellschaftsbekanntmachungen?noticeId=67890">Liquidation</a>
    </div>
    <div class="col-md-2">
      <div class="date">23.04.2026</div>
    </div>
  </div>
  <div class="row back">
    <div class="col-md-3">
      <div class="first">Family Office Research UG (haftungsbeschränkt)Berlin</div>
    </div>
    <div class="col-md-2">
      <div class="part">Gesellschafts-bekanntmachungen</div>
    </div>
    <div class="col-md-5">
      <div class="info">Gesellschafterliste</div>
      <a href="/pub/de/suche-gesellschaftsbekanntmachungen?noticeId=11111">Gesellschafterliste</a>
    </div>
    <div class="col-md-2">
      <div class="date">22.04.2026</div>
    </div>
  </div>
</div>
</body></html>
"""

EMPTY_RESULT_HTML = """
<html><body>
<div class="result_container global-search">
  <div class="row sticky-top result_header">
    <div class="col-md-3">Name</div>
  </div>
</div>
</body></html>
"""

NO_CONTAINER_HTML = """
<html><body>
<div class="other-container">
  <p>Keine Ergebnisse</p>
</div>
</body></html>
"""

GMBH_CO_KG_HTML = """
<html><body>
<div class="result_container">
  <div class="row">
    <div class="col-md-3">
      <div class="first">Alpha Beteiligungs GmbH &amp; Co. KGMünchen</div>
    </div>
    <div class="col-md-5">
      <div class="info">Kapitalerhöhung</div>
      <a href="/pub/de/notice/abc">Kapitalerhöhung</a>
    </div>
    <div class="col-md-2">
      <div class="date">25.04.2026</div>
    </div>
  </div>
</div>
</body></html>
"""

MISSING_DATE_HTML = """
<html><body>
<div class="result_container">
  <div class="row">
    <div class="col-md-3">
      <div class="first">Test GmbHHamburg</div>
    </div>
    <div class="col-md-5">
      <div class="info">Liquidation</div>
      <a href="/pub/de/notice/xyz">Liquidation</a>
    </div>
    <div class="col-md-2">
      <div class="date"></div>
    </div>
  </div>
</div>
</body></html>
"""


# ---------------------------------------------------------------------------
# Fixture: BundesanzeigerCrawler ohne Playwright und ohne spaCy
# ---------------------------------------------------------------------------

@pytest.fixture
def crawler() -> BundesanzeigerCrawler:
    with patch("crawlers.bundesanzeiger.get_nlp_model", return_value=None), \
         patch("crawlers.bundesanzeiger.urllib.robotparser.RobotFileParser.read"):
        c = BundesanzeigerCrawler(headless=True)
        c.nlp = None
        return c


# ---------------------------------------------------------------------------
# Tests: _parse_broad_scan — Firmenname-Extraktion
# ---------------------------------------------------------------------------

class TestParseBroadScanFirmenname:
    def test_gmbh_extracted_correctly(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        assert any(r.firmenname == "Muster Immobilien GmbH" for r in records)

    def test_ug_haftungsbeschraenkt_extracted(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        assert any(r.firmenname == "Seaventure Travel UG (haftungsbeschränkt)" for r in records)

    def test_family_office_ug_extracted(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        assert any(r.firmenname == "Family Office Research UG (haftungsbeschränkt)" for r in records)

    def test_gmbh_co_kg_extracted(self, crawler):
        """GmbH & Co. KG muss vollständig extrahiert werden, nicht nur 'GmbH'."""
        records = crawler._parse_broad_scan(GMBH_CO_KG_HTML, "GmbH_UG")
        assert len(records) == 1
        # HTML-Entity &amp; wird von BeautifulSoup zu & dekodiert
        assert "GmbH" in records[0].firmenname
        assert "Co" in records[0].firmenname or "KG" in records[0].firmenname

    def test_firmenname_not_empty(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        for r in records:
            assert r.firmenname.strip() != ""

    def test_firmenname_max_length(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        for r in records:
            assert len(r.firmenname) <= 100


# ---------------------------------------------------------------------------
# Tests: _parse_broad_scan — Datum, Kategorie, URL
# ---------------------------------------------------------------------------

class TestParseBroadScanMetadata:
    def test_datum_extracted(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        muster = next(r for r in records if r.firmenname == "Muster Immobilien GmbH")
        from datetime import date
        assert muster.publikationsdatum == date(2026, 4, 24)

    def test_kategorie_kapitalerhoehung(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        muster = next(r for r in records if r.firmenname == "Muster Immobilien GmbH")
        assert muster.kategorie == "Kapitalerhöhung"

    def test_kategorie_liquidation(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        seaventure = next(r for r in records if "Seaventure" in r.firmenname)
        assert seaventure.kategorie == "Liquidation"

    def test_url_absolute(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        for r in records:
            assert r.quelle_url.startswith("https://")

    def test_missing_date_falls_back_to_today(self, crawler):
        from datetime import date
        records = crawler._parse_broad_scan(MISSING_DATE_HTML, "GmbH_UG")
        assert len(records) == 1
        assert records[0].publikationsdatum == date.today()

    def test_firmen_id_is_12_hex_chars(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        for r in records:
            assert len(r.firmen_id) == 12
            assert all(c in "0123456789abcdef" for c in r.firmen_id)


# ---------------------------------------------------------------------------
# Tests: _parse_broad_scan — Edge Cases
# ---------------------------------------------------------------------------

class TestParseBroadScanEdgeCases:
    def test_empty_result_returns_empty_list(self, crawler):
        records = crawler._parse_broad_scan(EMPTY_RESULT_HTML, "GmbH_UG")
        assert records == []

    def test_no_container_returns_empty_list(self, crawler):
        records = crawler._parse_broad_scan(NO_CONTAINER_HTML, "GmbH_UG")
        assert records == []

    def test_header_row_excluded(self, crawler):
        """result_header-Zeile darf nicht als Lead geparst werden."""
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        firmennamen = [r.firmenname for r in records]
        assert "Name" not in firmennamen  # Header-Text

    def test_correct_count(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        assert len(records) == 3

    def test_abfrage_timestamp_is_utc(self, crawler):
        records = crawler._parse_broad_scan(VALID_RESULT_HTML, "GmbH_UG")
        for r in records:
            assert r.abfrage_timestamp.tzinfo is not None


# ---------------------------------------------------------------------------
# Tests: scan_recent_publications — max_pages Parameter
# ---------------------------------------------------------------------------

class TestScanRecentPublicationsMaxPages:
    def test_max_pages_1_calls_parse_once(self, crawler):
        """max_pages=1 darf _parse_broad_scan nur einmal aufrufen (keine Paginierung)."""
        crawler.rp = MagicMock()
        crawler.rp.can_fetch.return_value = True  # robots.txt erlaubt Crawling

        with patch.object(crawler, "_parse_broad_scan", return_value=[]) as mock_parse, \
             patch("crawlers.bundesanzeiger.sync_playwright") as mock_pw:
            mock_browser = MagicMock()
            mock_page = MagicMock()
            mock_page.content.return_value = EMPTY_RESULT_HTML
            mock_browser.new_context.return_value.new_page.return_value = mock_page
            mock_pw.return_value.__enter__.return_value.chromium.launch.return_value = mock_browser

            crawler.scan_recent_publications(
                kategorien=["GmbH_UG"],
                tage=7,
                max_pages=1,
            )
            # Einmal pro Kategorie
            assert mock_parse.call_count == 1

    def test_max_pages_default_is_1(self, crawler):
        """Standard-Wert für max_pages muss 1 sein (sicherer Default für ersten Lauf)."""
        import inspect
        sig = inspect.signature(crawler.scan_recent_publications)
        assert sig.parameters["max_pages"].default == 1

    def test_robots_txt_blocks_scan(self, crawler):
        """Wenn robots.txt Crawling verbietet, muss leere Liste zurückgegeben werden."""
        crawler.rp = MagicMock()
        crawler.rp.can_fetch.return_value = False
        result = crawler.scan_recent_publications(kategorien=["GmbH_UG"])
        assert result == []

    def test_unknown_kategorie_skipped(self, crawler):
        """Unbekannte Kategorie-Schlüssel werden übersprungen, kein Crash."""
        with patch("crawlers.bundesanzeiger.sync_playwright") as mock_pw:
            mock_browser = MagicMock()
            mock_page = MagicMock()
            mock_page.content.return_value = EMPTY_RESULT_HTML
            mock_browser.new_context.return_value.new_page.return_value = mock_page
            mock_pw.return_value.__enter__.return_value.chromium.launch.return_value = mock_browser

            result = crawler.scan_recent_publications(
                kategorien=["UNBEKANNTE_KATEGORIE"],
                tage=7,
            )
            assert result == []
