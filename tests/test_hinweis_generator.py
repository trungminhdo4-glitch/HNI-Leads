"""Tests für rule-based Hinweis / Typ (kein LLM)."""

from __future__ import annotations

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.hinweis_generator import HinweisGenerator


def test_exit_hnwi_million_range() -> None:
    p = HNIProfile(
        entity_type="natuerliche_person",
        name="Christoph",
        exit_value_eur=750_000_000,
        exit_event="Acquisition: Adyen",
        role="Gründer",
        company_affiliation="Talon.One",
        liquidity_score=0.1,
        luxury_score=0.2,
    )
    out = HinweisGenerator().generate(p)
    assert "750" in out and "Mio." in out and "Exit" in out
    assert "Gründer" in out and "Talon.One" in out


def test_exit_milliarden_branch() -> None:
    p = HNIProfile(
        entity_type="natuerliche_person",
        name="A",
        exit_value_eur=1_000_000_000,
        exit_event="IPO: X",
        role="Gründer",
        company_affiliation="Co",
        liquidity_score=0.1,
        luxury_score=0.1,
    )
    out = HinweisGenerator().generate(p)
    assert "Mrd." in out


def test_role_without_exit_liquiditaet_suffix() -> None:
    p = HNIProfile(
        entity_type="natuerliche_person",
        name="Mario",
        role="Gründer",
        company_affiliation="Enpal",
        liquidity_score=0.55,
        luxury_score=0.1,
    )
    out = HinweisGenerator().generate(p)
    assert "Gründer Enpal" in out
    assert "/Liquidität" in out


def test_juristische_person_ma_listing() -> None:
    p = HNIProfile(
        entity_type="juristische_person",
        name="H+W GmbH",
        liquidity_score=0.42,
        luxury_score=0.1,
        has_ma_listing=True,
        insolvenz_flag=False,
    )
    out = HinweisGenerator().generate(p)
    assert "Liquiditäts-Score:" in out
    assert "Aktives Kaufgesuch" in out


def test_juristische_person_insolvenz() -> None:
    p = HNIProfile(
        entity_type="juristische_person",
        name="X GmbH",
        liquidity_score=0.2,
        luxury_score=0.0,
        has_ma_listing=False,
        insolvenz_flag=True,
    )
    out = HinweisGenerator().generate(p)
    assert "⚠️" in out


def test_no_literal_none_substrings() -> None:
    gen = HinweisGenerator()
    cases = [
        HNIProfile(entity_type="natuerliche_person", name="N"),
        HNIProfile(
            entity_type="juristische_person",
            name="Co",
            liquidity_score=0.1,
            luxury_score=0.0,
        ),
        HNIProfile(
            entity_type="natuerliche_person",
            name="S",
            entity_subtype="HNWI/Stiftung",
            role="Vorsitz",
            company_affiliation="Stiftung",
            liquidity_score=0.1,
            luxury_score=0.1,
        ),
    ]
    for p in cases:
        assert "None" not in gen.generate(p)
        assert "None" not in gen.get_typ(p)


def test_get_typ_mapping() -> None:
    assert (
        HinweisGenerator.get_typ(
            HNIProfile(
                entity_type="natuerliche_person",
                name="x",
                entity_subtype="HNWI/Stiftung",
                liquidity_score=0.1,
                luxury_score=0.0,
            )
        )
        == "HNWI/Stiftung"
    )
    assert (
        HinweisGenerator.get_typ(
            HNIProfile(
                entity_type="natuerliche_person",
                name="y",
                exit_value_eur=1.0,
                liquidity_score=0.1,
                luxury_score=0.0,
            )
        )
        == "HNWI"
    )
