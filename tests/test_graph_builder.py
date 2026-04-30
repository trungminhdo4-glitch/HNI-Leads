import pytest
from datetime import date, datetime, UTC
from unittest.mock import MagicMock

from legal_osint_tracker.models.entities import CompanyRecord, PressArticle
from legal_osint_tracker.models.kuzu_connector import KuzuConnector
from legal_osint_tracker.pipelines.graph_builder import GraphBuilder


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
        abfrage_timestamp=datetime.now(UTC),
    )

    builder.upsert_company(record)

    args, kwargs = mock_connector.run.call_args
    assert "MERGE (c:Company {register_nr: $nr})" in args[0]
    assert "c.quelle_url = $quelle_url" in args[0]
    assert "c.geschaeftsfuehrer = $geschaeftsfuehrer" in args[0]
    assert args[1]["nr"] == "HRB 123"
    assert args[1]["sitz"] == "Berlin"
    assert args[1]["quelle_url"] == "url"
    assert args[1].get("geschaeftsfuehrer") == ""


def test_link_holding_structure_query(builder, mock_connector):
    builder.link_holding_structure("SUB1", "HOLD1", "IST_TOCHTER_VON")

    args, kwargs = mock_connector.run.call_args
    assert "IST_TOCHTER_VON" in args[0]
    assert args[1]["sub_nr"] == "SUB1"
    assert args[1]["hold_nr"] == "HOLD1"


def test_link_holding_rejects_unknown_relation(builder):
    with pytest.raises(ValueError):
        builder.link_holding_structure("SUB1", "HOLD1", "INVALID_REL")


def test_upsert_press_signal_unwind_single_link_query(builder, mock_connector):
    art = PressArticle(
        titel="t",
        quelle="q",
        publikationsdatum=date(2026, 1, 1),
        url="https://example.com/a",
        snippet="s",
        firmen_kandidaten=["Alpha GmbH", "Beta AG"],
        betrag_eur=None,
        exit_signal_score=0.5,
    )
    builder.upsert_press_signal(art)
    assert mock_connector.run.call_count == 2
    calls = [mock_connector.run.call_args_list[i][0][0] for i in range(2)]
    assert any("UNWIND $candidates" in c for c in calls)


def test_link_anon_person_enforcement(builder, mock_connector):
    builder.link_anon_person("HRB 123", "hash_abc")
    assert mock_connector.run.called

    mock_connector.run.reset_mock()
    with pytest.raises(ValueError):
        builder.link_anon_person(None, "hash_abc")


def test_upsert_company_persists_quelle_url(tmp_path):
    kpath = str(tmp_path / "quelle_url_graph.kuzu")
    rec = CompanyRecord(
        firmenname="Test GmbH",
        register_nr="HRB 999999 B",
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="Charlottenburg",
        status="aktiv",
        letzte_eintragung_datum=None,
        quelle_url="https://www.bundesanzeiger.de/test",
        abfrage_timestamp=datetime.now(UTC),
    )
    with KuzuConnector(kpath) as db:
        GraphBuilder(db).upsert_company(rec)
        rows = db.run(
            "MATCH (c:Company) WHERE c.register_nr = $nr RETURN c.quelle_url AS u",
            {"nr": rec.register_nr},
        )
    assert len(rows) == 1
    assert rows[0].get("u") == "https://www.bundesanzeiger.de/test"


def test_find_multi_exit_holdings_query(builder, mock_connector):
    builder.find_multi_exit_holdings(min_subsidiaries=3)

    args, kwargs = mock_connector.run.call_args
    assert "WHERE count >= $min_subsidiaries" in args[0]
    assert args[1]["min_subsidiaries"] == 3
