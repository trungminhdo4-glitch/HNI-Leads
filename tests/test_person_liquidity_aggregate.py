from datetime import UTC, date, datetime

import pytest

from legal_osint_tracker.models.entities import CompanyRecord, LiquidityScore, ScoreKomponenten
from legal_osint_tracker.models.kuzu_connector import KuzuConnector
from legal_osint_tracker.pipelines.graph_builder import GraphBuilder
from legal_osint_tracker.pipelines.liquidity_scorer import (
    compute_aggregated_person_detail,
    compute_aggregated_person_score,
)


def _company(nr: str, name: str) -> CompanyRecord:
    return CompanyRecord(
        firmenname=name,
        register_nr=nr,
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="Charlottenburg",
        status="aktiv",
        letzte_eintragung_datum=date(2024, 1, 1),
        quelle_url="http://test",
        abfrage_timestamp=datetime.now(UTC),
    )


def _liq(nr: str, score: float) -> LiquidityScore:
    return LiquidityScore(
        firmen_id=nr,
        score=score,
        komponenten=ScoreKomponenten(
            kapitalerhoehung_detected=False,
            kapitalerhoehung_summe=None,
            gesellschafterwechsel_detected=False,
            presse_exit_signal=False,
            anzahl_meldungen_12m=0,
            cross_reference_hit=False,
        ),
        letzte_aktivitaet=None,
        berechnet_am=datetime.now(UTC),
    )


@pytest.fixture
def graph_db(tmp_path):
    path = str(tmp_path / "agg.kuzu")
    with KuzuConnector(path) as db:
        yield db


def test_aggregated_score_multi_company(graph_db):
    b = GraphBuilder(graph_db)
    for nr, name, sc in [
        ("HRB-A", "Co A", 0.1),
        ("HRB-B", "Co B", 0.2),
        ("HRB-C", "Co C", 0.3),
    ]:
        b.upsert_company(_company(nr, name))
        b.upsert_liquidity_score(_liq(nr, sc))
    graph_db.execute_write(
        """
        MERGE (p:Person {id: $pid})
        SET p.name = $name, p.geburtsdatum = '', p.phone = '', p.plz = ''
        """,
        {"pid": "p1", "name": "Pat Owner"},
    )
    for nr in ("HRB-A", "HRB-B", "HRB-C"):
        graph_db.execute_write(
            """
            MATCH (p:Person {id: $pid}), (c:Company {register_nr: $nr})
            MERGE (p)-[:IST_GESCHAEFTSFUEHRER]->(c)
            """,
            {"pid": "p1", "nr": nr},
        )
    d = compute_aggregated_person_detail("p1", graph_db)
    assert d["anzahl_firmen"] == 3
    assert abs(d["total_score"] - 0.6) < 1e-6
    assert compute_aggregated_person_score("p1", graph_db) == d["total_score"]


def test_aggregated_score_single_company(graph_db):
    b = GraphBuilder(graph_db)
    b.upsert_company(_company("HRB-ONE", "Solo GmbH"))
    b.upsert_liquidity_score(_liq("HRB-ONE", 0.77))
    graph_db.execute_write(
        """
        MERGE (p:Person {id: $pid})
        SET p.name = $name, p.geburtsdatum = '', p.phone = '', p.plz = ''
        """,
        {"pid": "solo", "name": "Solo Person"},
    )
    graph_db.execute_write(
        """
        MATCH (p:Person {id: $pid}), (c:Company {register_nr: $nr})
        MERGE (p)-[:IST_GESELLSCHAFTER]->(c)
        """,
        {"pid": "solo", "nr": "HRB-ONE"},
    )
    assert abs(compute_aggregated_person_score("solo", graph_db) - 0.77) < 1e-6
