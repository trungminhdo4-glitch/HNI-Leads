from __future__ import annotations

import sqlite3
from pathlib import Path

from legal_osint_tracker.models.lead_store import SqliteLeadStore, _sqlite_row_to_hni, get_lead_store


def _create_minimal_buyer_leads(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE buyer_leads (
                register_nr TEXT PRIMARY KEY,
                firmenname TEXT NOT NULL,
                geschaeftsfuehrer TEXT,
                rechtsform TEXT,
                sitz TEXT,
                registergericht TEXT,
                liquidity_score REAL NOT NULL,
                liquidity_score_json TEXT NOT NULL,
                quelle_url TEXT,
                entdeckt_am TEXT NOT NULL,
                zuletzt_aktualisiert TEXT NOT NULL,
                telefon TEXT,
                email TEXT,
                stammkapital_eur REAL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO buyer_leads (
                register_nr, firmenname, geschaeftsfuehrer, rechtsform, sitz, registergericht,
                liquidity_score, liquidity_score_json, quelle_url, entdeckt_am, zuletzt_aktualisiert,
                telefon, email, stammkapital_eur
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "HRB 1 B",
                "Alpha GmbH",
                "GF",
                "GmbH",
                "Berlin",
                "AG Berlin",
                0.5,
                "{}",
                "https://example.test",
                "2026-04-27T10:00:00+00:00",
                "2026-04-27T11:00:00+00:00",
                None,
                None,
                None,
            ),
        )
        conn.commit()


def test_sqlite_lead_store_get_leads_matches_direct_sqlite(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "bl.db"
    _create_minimal_buyer_leads(db_path)

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        direct = conn.execute(
            """
            SELECT
                firmenname,
                geschaeftsfuehrer,
                rechtsform,
                sitz,
                register_nr,
                liquidity_score,
                liquidity_score_json,
                quelle_url,
                entdeckt_am,
                zuletzt_aktualisiert,
                telefon,
                email,
                stammkapital_eur
            FROM buyer_leads
            WHERE liquidity_score >= ?
            ORDER BY liquidity_score DESC, firmenname ASC
            """,
            (0.4,),
        ).fetchall()
    direct_dicts = [dict(r) for r in direct]

    monkeypatch.setattr(
        "legal_osint_tracker.models.lead_store.get_buyer_leads_db_path",
        lambda: db_path,
    )
    store = SqliteLeadStore()
    profiles = store.get_leads({"min_score": 0.4})
    assert len(profiles) == 1
    assert profiles[0].name == "Alpha GmbH"
    assert profiles[0].liquidity_score == 0.5
    assert _sqlite_row_to_hni(direct_dicts[0]).name == profiles[0].name
    assert _sqlite_row_to_hni(direct_dicts[0]).liquidity_score == profiles[0].liquidity_score


def test_get_lead_store_default_sqlite(monkeypatch) -> None:
    monkeypatch.setattr(
        "legal_osint_tracker.models.lead_store.get_settings",
        lambda: {"lead_store": {"backend": "sqlite"}},
    )
    s = get_lead_store()
    assert isinstance(s, SqliteLeadStore)
