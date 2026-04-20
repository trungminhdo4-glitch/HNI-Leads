"""
Live-Parser-Tests gegen das echte HTML-Fixture einer erfolgreichen
Handelsregister-Suche nach "Berliner Volksbank" (9 Treffer).
Kein Netzwerk, kein Playwright – nur HTML-Parsing.
"""
import os
import sys
import re
import pytest
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from crawlers.handelsregister import HandelsregisterCrawler

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "handelsregister_result.html"


@pytest.fixture(scope="module")
def fixture_html() -> str:
    return FIXTURE_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def parsed_records(fixture_html):
    crawler = HandelsregisterCrawler()
    return crawler._parse_result_table(fixture_html)


def test_parse_returns_at_least_one_record(parsed_records):
    """_parse_result_table() on the 9-row fixture must yield >= 1 record."""
    assert len(parsed_records) >= 1


def test_register_nr_format(parsed_records):
    """Every register_nr must match the pattern 'HRB XXXXXX B'."""
    hrb_pattern = re.compile(r'^HRB \d+ B$')
    for record in parsed_records:
        assert hrb_pattern.match(record.register_nr), (
            f"register_nr '{record.register_nr}' does not match 'HRB XXXXXX B'"
        )


def test_rechtsform_derived_from_firmenname(parsed_records):
    """
    Rechtsform is inferred from the company name suffix:
    - 'eG' / 'GmbH' → GmbH or unbekannt depending on parser logic
    - 'UG' → UG
    - 'AG' → AG
    The fixture contains GmbH, UG, and AG entries.
    """
    rechtsformen = {r.rechtsform for r in parsed_records}
    # At minimum GmbH must appear (most entries are GmbH)
    assert "GmbH" in rechtsformen, f"Expected GmbH in rechtsformen, got: {rechtsformen}"

    # UG entry: "Berliner Volksbank Capital UG (haftungsbeschränkt)"
    ug_records = [r for r in parsed_records if "UG" in r.firmenname.upper() and "GmbH" not in r.firmenname.upper()]
    assert any(r.rechtsform == "UG" for r in ug_records), (
        "Expected rechtsform='UG' for UG entry"
    )

    # AG entry: "Berliner Volksbank Finanz AG"
    ag_records = [r for r in parsed_records if r.firmenname.endswith("AG")]
    assert any(r.rechtsform == "AG" for r in ag_records), (
        "Expected rechtsform='AG' for AG entry"
    )
