"""Tests für die Discovery-v3-Pipeline (mocks, Dry-Run, Filter)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from legal_osint_tracker.models.entities import (
    CompanyRecord,
    LiquidityScore,
    ScoreKomponenten,
)
from run_discovery_v3 import (
    DiscoveryV3Config,
    _filter_by_min_score,
    run_pipeline,
)
from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.ba_intent_nlp import BAIntentResult

import run_discovery_v3 as v3


def _company() -> CompanyRecord:
    return CompanyRecord(
        firmenname="DemoCo GmbH",
        register_nr="HRB 999",
        rechtsform="GmbH",
        sitz="Berlin",
        registergericht="AG Berlin",
        status="aktiv",
        letzte_eintragung_datum=None,
        quelle_url="https://hr.example/x",
        abfrage_timestamp=datetime.now(UTC),
        geschaeftsfuehrer="Max Mustermann",
    )


def _liq() -> LiquidityScore:
    return LiquidityScore(
        firmen_id="x",
        score=0.6,
        komponenten=ScoreKomponenten(
            kapitalerhoehung_detected=False,
            kapitalerhoehung_summe=None,
            gesellschafterwechsel_detected=False,
            presse_exit_signal=False,
            anzahl_meldungen_12m=0,
        ),
        letzte_aktivitaet=None,
        berechnet_am=datetime.now(UTC),
    )


def test_dry_run_returns_hni_list(monkeypatch: pytest.MonkeyPatch) -> None:
    c = _company()

    class HR:
        def search_companies(self, *a, **k):
            return [c]

        def get_company_details(self, u):
            return {}

    class BA:
        def __init__(self, *a, **k):
            pass

        def get_reports(self, *a, **k):
            return []

    def _fake_liq_score(self, comp, anns):
        return _liq()

    monkeypatch.setattr(v3, "HandelsregisterClient", lambda: HR())
    monkeypatch.setattr(v3, "BundesanzeigerClient", BA)
    monkeypatch.setattr(v3.LiquidityScorer, "score", _fake_liq_score)
    rcfg = DiscoveryV3Config(
        schlagwort="X",
        homeowner_file=None,
        min_score=0.0,
        max_results=5,
        skip_insolvenz=True,
        dry_run=True,
        output="sqlite",
        bundesland="Berlin",
        ba_page_limit=1,
        skip_impressum=True,
        include_exits=False,
        include_foundations=False,
        include_northdata=False,
        skip_enrichment=False,
        min_confidence=0.1,
        debug_scores=False,
        resume=False,
    )
    out = run_pipeline(rcfg)
    assert len(out) == 1
    assert isinstance(out[0], HNIProfile)


def test_resume_skips_processed_register_nrs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    c_done = _company()
    c_todo = c_done.model_copy(
        update={"register_nr": "HRB 888 B", "firmenname": "OtherCo GmbH", "quelle_url": "https://hr.example/y"}
    )
    state_file = tmp_path / "discovery_v3_state.json"
    state_file.write_text(
        '{"run_id":"test-run","processed":["HRB 999"],"last_register_nr":"HRB 999","timestamp":"2026-01-01T00:00:00"}',
        encoding="utf-8",
    )
    monkeypatch.setenv("DISCOVERY_STATE_PATH", str(state_file.resolve()))

    calls: list[str] = []

    class HR:
        def search_companies(self, *a, **k):
            return [c_done, c_todo]

        def get_company_details(self, url: str):
            calls.append(url)
            return {}

    class BA:
        def __init__(self, *a, **k):
            pass

        def get_reports(self, *a, **k):
            return []

    def _fake_liq_score(self, comp, anns):
        return _liq()

    monkeypatch.setattr(v3, "HandelsregisterClient", lambda: HR())
    monkeypatch.setattr(v3, "BundesanzeigerClient", BA)
    monkeypatch.setattr(v3.LiquidityScorer, "score", _fake_liq_score)
    monkeypatch.setattr(v3, "upsert_buyer_leads_v3", lambda *a, **k: 0)
    monkeypatch.setattr(v3, "ensure_buyer_leads_hni_profile_columns", lambda *a, **k: None)
    monkeypatch.setattr(v3, "get_buyer_leads_db_path", lambda: tmp_path / "buyer.db")
    import run_discovery_v2 as v2mod

    monkeypatch.setattr(v2mod, "ensure_discovery_v2_schema", lambda *a, **k: None)

    rcfg = DiscoveryV3Config(
        schlagwort="X",
        homeowner_file=None,
        min_score=0.0,
        max_results=5,
        skip_insolvenz=True,
        dry_run=False,
        output="sqlite",
        bundesland="Berlin",
        ba_page_limit=1,
        skip_impressum=True,
        include_exits=False,
        include_foundations=False,
        include_northdata=False,
        skip_enrichment=False,
        min_confidence=0.1,
        debug_scores=False,
        resume=True,
    )
    run_pipeline(rcfg)
    assert len(calls) == 1
    assert calls[0] == c_todo.quelle_url


def test_min_score_filter_unit() -> None:
    a = HNIProfile(
        entity_type="juristische_person",
        name="A",
        register_nr="R1",
        liquidity_score=0.1,
        luxury_score=0.1,
    )
    b = HNIProfile(
        entity_type="juristische_person",
        name="B",
        register_nr="R2",
        liquidity_score=0.8,
        luxury_score=0.0,
    )
    f = _filter_by_min_score([a, b], 0.4)
    assert len(f) == 1
    assert f[0].register_nr == "R2"


@patch("run_discovery_v3.ConfidenceAggregator")
@patch("run_discovery_v3.BAIntentAnalyzer")
def test_ba_intent_in_sources_and_aggregate(mock_an_cls, mock_agg, monkeypatch: pytest.MonkeyPatch) -> None:
    c = _company()

    class HR:
        def search_companies(self, *a, **k):
            return [c]

        def get_company_details(self, u):
            return {}

    class BA:
        def __init__(self, *a, **k):
            pass

        def get_reports(self, *a, **k):
            return []

    def _fake_liq_score(self, comp, anns):
        return _liq()

    inst = MagicMock()
    inst.analyze = MagicMock(
        return_value=BAIntentResult(
            company_name=c.firmenname,
            acquisition_intent=True,
            investment_intent=False,
            real_estate_intent=False,
            matched_keywords=["Erwerb"],
            intent_score=0.5,
        )
    )
    mock_an_cls.return_value = inst
    from legal_osint_tracker.pipelines.confidence_aggregator import ConfidenceAggregator as _CA

    def _one(*a, **k):
        return _CA().aggregate(*a, **k)

    mock_inst = MagicMock()
    mock_inst.aggregate = MagicMock(side_effect=_one)
    mock_agg.return_value = mock_inst

    monkeypatch.setattr(v3, "HandelsregisterClient", lambda: HR())
    monkeypatch.setattr(v3, "BundesanzeigerClient", BA)
    monkeypatch.setattr(v3.LiquidityScorer, "score", _fake_liq_score)
    rcfg = DiscoveryV3Config(
        schlagwort="X",
        homeowner_file=None,
        min_score=0.0,
        max_results=5,
        skip_insolvenz=True,
        dry_run=True,
        output="sqlite",
        bundesland="Berlin",
        ba_page_limit=1,
        skip_impressum=True,
        include_exits=False,
        include_foundations=False,
        include_northdata=False,
        skip_enrichment=False,
        min_confidence=0.1,
        debug_scores=False,
        resume=False,
    )
    out = run_pipeline(rcfg)
    assert len(out) == 1
    assert "ba_intent" in out[0].sources
    assert out[0].confidence == pytest.approx(0.335, rel=0, abs=0.01)
    assert mock_inst.aggregate.call_count == 1
