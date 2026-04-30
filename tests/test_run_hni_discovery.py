import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from legal_osint_tracker.models.entities import CompanyRecord
from run_hni_discovery import ensure_schema, upsert_buyer_leads


def _company(register_nr: str, score_hint: str = "A") -> CompanyRecord:
    return CompanyRecord(
        firmenname=f"Firma {score_hint}",
        register_nr=register_nr,
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="Berlin",
        status="aktiv",
        letzte_eintragung_datum=None,
        quelle_url="https://example.test/hr",
        abfrage_timestamp=datetime.now(timezone.utc),
        geschaeftsfuehrer="Max Muster",
    )


def test_ensure_schema_creates_buyer_leads_table(tmp_path: Path) -> None:
    db_path = tmp_path / "buyer_leads.db"
    ensure_schema(db_path)
    with sqlite3.connect(db_path) as conn:
        cols = conn.execute("PRAGMA table_info(buyer_leads)").fetchall()
    assert {c[1] for c in cols} >= {
        "register_nr",
        "firmenname",
        "geschaeftsfuehrer",
        "liquidity_score",
        "liquidity_score_json",
        "website",
        "telefon",
        "email",
        "unternehmensgegenstand",
        "stammkapital_eur",
    }


def test_upsert_buyer_leads_inserts_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "buyer_leads.db"
    ensure_schema(db_path)
    count = upsert_buyer_leads(
        db_path,
        [_company("HRB 1 B")],
        min_score=0.0,
        dry_run=False,
    )
    assert count == 1
    with sqlite3.connect(db_path) as conn:
        value = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
    assert value == 1
