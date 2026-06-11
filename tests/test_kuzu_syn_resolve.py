from __future__ import annotations

from pathlib import Path

from legal_osint_tracker.kuzu_syn_resolve import _merge_company_minimal, resolve_syn_keys
from legal_osint_tracker.models.company_key import company_register_key
from legal_osint_tracker.models.kuzu_connector import KuzuConnector


def test_resolve_syn_merges_duplicate_company(tmp_path: Path) -> None:
    gdir = tmp_path / "kuzu_graph"
    gdir.mkdir(parents=True, exist_ok=True)

    syn_nr = company_register_key(None, "Acme GmbH", "Berlin")
    assert syn_nr.startswith("SYN-")
    can_nr = "HRB 999998 B"

    with KuzuConnector(str(gdir)) as db:
        _merge_company_minimal(db, register_nr=syn_nr, firmenname="Acme GmbH", sitz="Berlin")
        _merge_company_minimal(db, register_nr=can_nr, firmenname="Acme GmbH", sitz="Berlin")
        before = db.run("MATCH (c:Company) RETURN c.register_nr AS nr ORDER BY nr")
        nrs_before = {str(r["nr"]) for r in before}
        assert syn_nr in nrs_before
        assert can_nr in nrs_before

    lines = resolve_syn_keys(str(gdir), dry_run=False)
    assert any(can_nr in ln and syn_nr in ln for ln in lines) or any("Resolved" in ln for ln in lines)

    with KuzuConnector(str(gdir)) as db:
        after = db.run("MATCH (c:Company) RETURN c.register_nr AS nr ORDER BY nr")
        nrs_after = {str(r["nr"]) for r in after}
    assert syn_nr not in nrs_after
    assert can_nr in nrs_after
