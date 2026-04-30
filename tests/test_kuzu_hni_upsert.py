"""Kùzu: HNIProfile-Schema und ``upsert_hni_profile`` (parametriert)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.models.kuzu_connector import KuzuConnector


def test_upsert_hni_profile_idempotent(tmp_path) -> None:
    db = str(tmp_path / "g" / "graph.kuzu")
    p = HNIProfile(
        entity_type="juristische_person",
        name="A GmbH",
        register_nr="HRB 1 B",
        liquidity_score=0.1,
        luxury_score=0.2,
        confidence=0.15,
        insolvenz_flag=False,
        has_ma_listing=True,
        sources=["test"],
    )
    with KuzuConnector(db) as con:
        con.upsert_hni_profile(p)
        con.upsert_hni_profile(p)
    assert tmp_path.joinpath("g", "graph.kuzu").is_file()
