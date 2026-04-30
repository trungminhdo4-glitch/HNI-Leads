import pytest
import csv
import os
from datetime import date, datetime, UTC
from legal_osint_tracker.models.entities import CompanyRecord
from legal_osint_tracker.pipelines.export import export_edges_csv, export_nodes_csv

@pytest.fixture
def companies():
    return [
        CompanyRecord(
            firmenname="Company A",
            register_nr="HRB 1",
            rechtsform="GmbH",
            sitz="Berlin",
            registergericht="Berlin",
            status="aktiv",
            letzte_eintragung_datum=date(2024, 1, 1),
            quelle_url="url",
            abfrage_timestamp=datetime.now(UTC)
        ),
        CompanyRecord(
            firmenname="Company B",
            register_nr="HRB 2",
            rechtsform="AG",
            sitz="Berlin",
            registergericht="Berlin",
            status="aktiv",
            letzte_eintragung_datum=date(2024, 1, 1),
            quelle_url="url",
            abfrage_timestamp=datetime.now(UTC)
        )
    ]

def test_export_nodes_csv_content(companies, tmp_path):
    path = tmp_path / "nodes.csv"
    export_nodes_csv(companies, str(path))
    
    assert path.exists()
    
    with open(path, 'r', newline='', encoding='utf-8') as f:
        reader = csv.reader(f)
        header = next(reader)
        assert header == [':ID', 'firmenname', 'register_nr', ':LABEL']
        
        row1 = next(reader)
        assert row1[0] == "HRB 1"
        assert row1[1] == "Company A"
        assert row1[3] == "Company"

def test_export_edges_csv_content(tmp_path):
    path = tmp_path / "edges.csv"
    relations = [("HRB 1", "HOLD 1", "IST_TOCHTER_VON")]
    export_edges_csv(relations, str(path))
    
    assert path.exists()
    
    with open(path, 'r', newline='', encoding='utf-8') as f:
        reader = csv.reader(f)
        header = next(reader)
        assert header == [':START_ID', ':END_ID', ':TYPE']
        
        row1 = next(reader)
        assert row1 == ["HRB 1", "HOLD 1", "IST_TOCHTER_VON"]
