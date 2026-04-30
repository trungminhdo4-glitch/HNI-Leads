from datetime import UTC, datetime, date

from legal_osint_tracker.models.entities import AnnouncementRecord, CompanyRecord
from legal_osint_tracker.pipelines.cross_reference import (
    CrossReference,
    CrossReferenceConfig,
    CrossReferenceMatcher,
)
from legal_osint_tracker.pipelines.liquidity_scorer import LiquidityScorer


def _company(name: str = "Max Müller GmbH") -> CompanyRecord:
    return CompanyRecord(
        firmenname=name,
        register_nr="HRB 123",
        rechtsform="GmbH",
        sitz="Berlin 10115",
        registergericht="AG",
        status="aktiv",
        letzte_eintragung_datum=None,
        quelle_url="x",
        abfrage_timestamp=datetime.now(UTC),
    )


def test_cross_reference_fuzzy_match(tmp_path):
    db = tmp_path / "home.db"
    import sqlite3

    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE leads (id INTEGER, seller_name TEXT, address TEXT, phone TEXT)")
    con.execute("INSERT INTO leads VALUES (1, 'Müller, Max', 'Berlin 10115', '+49 171 1111111')")
    con.commit()
    con.close()

    m = CrossReferenceMatcher(CrossReferenceConfig(homeowner_db_path=str(db), fuzzy_name_threshold=85, score_bonus=30))
    assert m.match_person("Max Müller", "Berlin 10115", "+491711111111")


def test_cross_reference_no_match(tmp_path):
    db = tmp_path / "home.db"
    import sqlite3

    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE leads (id INTEGER, seller_name TEXT, address TEXT, phone TEXT)")
    con.execute("INSERT INTO leads VALUES (1, 'Anna Schmidt', 'Hamburg 20095', '+49 40 123456')")
    con.commit()
    con.close()
    m = CrossReferenceMatcher(CrossReferenceConfig(homeowner_db_path=str(db), fuzzy_name_threshold=85, score_bonus=30))
    assert not m.match_person("Max Müller", "Berlin 10115", "")


def test_cross_reference_score_bonus(monkeypatch):
    import legal_osint_tracker.config.config_loader as cl

    cl.get_settings.cache_clear()
    monkeypatch.setenv("CROSS_REFERENCE_JSON", '{"score_bonus": 30, "homeowner_db_path": ""}')
    scorer = LiquidityScorer()
    comp = _company()
    anns: list[AnnouncementRecord] = []
    s_no = scorer.score(comp, anns, cross_reference_hit=False).score
    s_yes = scorer.score(comp, anns, cross_reference_hit=True).score
    assert s_yes >= s_no + 0.29
    cl.get_settings.cache_clear()


def test_cross_reference_disabled():
    m = CrossReferenceMatcher(CrossReferenceConfig(homeowner_db_path="", fuzzy_name_threshold=85, score_bonus=30))
    assert not m.enabled
    assert not m.match_person("Max Müller", "Berlin 10115", "")


def test_cross_reference_run_merges_listings(tmp_path):
    db = tmp_path / "home.db"
    import sqlite3

    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE leads (id INTEGER, seller_name TEXT, address TEXT, phone TEXT)")
    con.execute("INSERT INTO leads VALUES (1, 'Müller, Max', 'Berlin 10115', '+49 171 1111111')")
    con.commit()
    con.close()
    extra = [
        {
            "id": "u1",
            "name": "Müller",
            "name_norm": "müller",
            "address": "Hamburg 20095",
            "plz": "20095",
            "phone_e164": "",
        }
    ]
    r = CrossReference.run(
        CrossReferenceConfig(homeowner_db_path=str(db), fuzzy_name_threshold=85, score_bonus=30),
        listings=extra,
    )
    assert len(r) == 2
