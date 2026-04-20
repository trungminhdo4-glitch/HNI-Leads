import os
import sys
import pytest
from datetime import date

# Insert models path for pytest discovery
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from crawlers.handelsregister import HandelsregisterCrawler

# Fixture 1: Normal hit with the typical 'ergebniszeile' class
NORMAL_HTML = """
<html>
<body>
  <table>
    <tr class="ergebniszeile">
      <td>Amtsgericht Charlottenburg</td>
      <td>HRB 123456 B</td>
      <td>Mustermann GmbH</td>
      <td>Berlin</td>
      <td>
        aktuell<br>
        Eintragung vom 15.01.2023
      </td>
    </tr>
  </table>
</body>
</html>
"""

# Fixture 2: Empty result table / no matches
EMPTY_HTML = """
<html>
<body>
  <div class="no-results">
     <p>Keine Treffer gefunden.</p>
  </div>
  <table>
    <tr>
      <th>Gericht</th>
      <th>Nummer</th>
      <th>Name</th>
      <th>Sitz</th>
      <th>Status</th>
    </tr>
    <!-- No data rows present -->
  </table>
</body>
</html>
"""

# Fixture 3: Unexpected layout with missing ergebniszeile class and extra columns
# This triggers the fallback selector (rows with 5+ cells) and tests resilience.
UNEXPECTED_HTML = """
<html>
<body>
  <table>
    <tbody>
      <tr>
        <td>Amtsgericht Charlottenburg</td>
        <td>HRB 999999 B</td>
        <td>Alpha Holding UG</td>
        <td>Berlin</td>
        <td>Geschäftsführer Name</td> <!-- Extra column that shouldn't crash the parser -->
        <td>gelöscht am 20.02.2025</td>
      </tr>
    </tbody>
  </table>
</body>
</html>
"""


def test_parse_normal_result():
    crawler = HandelsregisterCrawler()
    records = crawler._parse_result_table(NORMAL_HTML)
    
    assert len(records) == 1
    record = records[0]
    
    assert record.registergericht == "Amtsgericht Charlottenburg"
    assert record.register_nr == "HRB 123456 B"
    assert record.firmenname == "Mustermann GmbH"
    assert record.sitz == "Berlin"
    assert record.status == "aktiv"
    assert record.rechtsform == "GmbH"
    assert record.letzte_eintragung_datum == date(2023, 1, 15)

def test_parse_empty_result():
    crawler = HandelsregisterCrawler()
    records = crawler._parse_result_table(EMPTY_HTML)
    
    assert isinstance(records, list)
    assert len(records) == 0

def test_parse_unexpected_columns_fallback():
    crawler = HandelsregisterCrawler()
    records = crawler._parse_result_table(UNEXPECTED_HTML)
    
    assert len(records) == 1
    record = records[0]
    
    assert record.registergericht == "Amtsgericht Charlottenburg"
    assert record.register_nr == "HRB 999999 B"
    assert record.firmenname == "Alpha Holding UG"
    assert record.sitz == "Berlin"
    assert record.rechtsform == "UG"
    
    # Due to the extra column, status text will be taken from the last cell 
    # (or whatever mapped logic we have, currently cells[-1])
    # The last cell contains 'gelöscht am 20.02.2025', so status should be 'geloescht'
    assert record.status == "geloescht"
    assert record.letzte_eintragung_datum == date(2025, 2, 20)
