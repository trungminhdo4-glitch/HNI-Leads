import pytest
from unittest.mock import MagicMock
from models.entities import CompanyRecord
from pipelines.graph_builder import GraphBuilder
from datetime import date, datetime, UTC

@pytest.fixture
def mock_connector():
    return MagicMock()

@pytest.fixture
def builder(mock_connector):
    return GraphBuilder(mock_connector)

def test_upsert_company_params(builder, mock_connector):
    record = CompanyRecord(
        firmenname="Test GmbH",
        register_nr="HRB 123",
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="Amtsgericht",
        status="aktiv",
        letzte_eintragung_datum=date(2025, 1, 1),
        quelle_url="url",
        abfrage_timestamp=datetime.now(UTC)
    )
    
    builder.upsert_company(record)
    
    # Verify Cypher and params
    args, kwargs = mock_connector.run.call_args
    assert "MERGE (c:Company {register_nr: $nr})" in args[0]
    assert args[1]["nr"] == "HRB 123"
    assert args[1]["sitz"] == "Berlin"

def test_link_holding_structure_query(builder, mock_connector):
    builder.link_holding_structure("SUB1", "HOLD1", "IST_TOCHTER_VON")
    
    args, kwargs = mock_connector.run.call_args
    assert "IST_TOCHTER_VON" in args[0]
    assert args[1]["sub_nr"] == "SUB1"
    assert args[1]["hold_nr"] == "HOLD1"

def test_link_anon_person_enforcement(builder, mock_connector):
    # Success Case
    builder.link_anon_person("HRB 123", "hash_abc")
    assert mock_connector.run.called

    # Failure Case (no company_nr)
    mock_connector.run.reset_mock()
    with pytest.raises(ValueError):
        builder.link_anon_person(None, "hash_abc")

def test_find_multi_exit_holdings_query(builder, mock_connector):
    builder.find_multi_exit_holdings(min_subsidiaries=3)
    
    args, kwargs = mock_connector.run.call_args
    assert "WHERE count >= $min_subsidiaries" in args[0]
    assert args[1]["min_subsidiaries"] == 3
