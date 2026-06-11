import pytest

from legal_osint_tracker.models.kuzu_connector import (
    KuzuConnector,
    migrate_schema_if_legacy,
    resolve_kuzu_database_path,
)


def test_kuzu_minimal_query(tmp_path):
    kpath = str(tmp_path / "unit.kuzu")
    with KuzuConnector(kpath) as db:
        # setup_schema legt u. a. Company an; einfache Leseprobe reicht
        rows = db.run("MATCH (c:Company) RETURN c.register_nr AS r LIMIT 1", {})
    assert rows == [] or "r" in rows[0]


def test_migrate_schema_if_legacy_no_file(tmp_path):
    p = tmp_path / "nonexistent.kuzu"
    migrate_schema_if_legacy(p, reset_graph=False)


def test_resolve_kuzu_dir_gets_file(tmp_path, monkeypatch):
    import legal_osint_tracker.models.kuzu_connector as kc

    monkeypatch.setattr(kc, "_PROJECT_ROOT", tmp_path)
    p = resolve_kuzu_database_path("data/kuzu")
    assert p.name == "graph.kuzu"
    assert (p.parent.name == "kuzu" or "kuzu" in p.parts)
