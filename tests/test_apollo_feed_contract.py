"""Offline contract tests for the apollo->HNI feeder (feeds/apollo/contract.py).

Schema/header only — no PII, no real data rows, no network, no DB.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from feeds.apollo.contract import (  # noqa: E402
    APOLLO_CRITICAL_COLUMNS,
    APOLLO_KNOWN_COLUMNS,
    APOLLO_NAME_COLUMNS,
    APOLLO_SIGNAL_COLUMNS,
    ApolloFeederContractError,
    assert_feeder_contract,
    find_apollo_csv,
    is_feeder_healthy,
    validate_header,
)

# Synthetischer, vollstaendiger Apollo-Header (keine echten Daten).
_FULL_HEADER = sorted(APOLLO_KNOWN_COLUMNS)


def test_full_header_is_healthy() -> None:
    assert is_feeder_healthy(_FULL_HEADER)
    assert validate_header(_FULL_HEADER) == {
        "missing_critical": [], "missing_name": [], "missing_signal": [], "missing_known": [],
    }


def test_missing_tier_is_degradation_not_failure() -> None:
    """tier fehlt -> Feeder bleibt 'healthy' (kontrollierte Degradation, kein Abbruch)."""
    header = [c for c in _FULL_HEADER if c != "tier"]
    assert is_feeder_healthy(header)
    report = validate_header(header)
    assert report["missing_signal"] == ["tier"]
    assert report["missing_critical"] == []


def test_assert_passes_without_tier_and_returns_report() -> None:
    header = [c for c in _FULL_HEADER if c != "tier"]
    report = assert_feeder_contract(header)  # darf NICHT werfen
    assert report["missing_signal"] == ["tier"]


def test_assert_raises_on_missing_hard_critical() -> None:
    header = [c for c in _FULL_HEADER if c != "email_quality"]
    with pytest.raises(ApolloFeederContractError):
        assert_feeder_contract(header)


def test_assert_raises_on_missing_name() -> None:
    header = [c for c in _FULL_HEADER if c not in {"company_name", "full_name"}]
    with pytest.raises(ApolloFeederContractError):
        assert_feeder_contract(header)


def test_tier_is_signal_not_critical() -> None:
    assert "tier" in APOLLO_SIGNAL_COLUMNS
    assert "tier" not in APOLLO_CRITICAL_COLUMNS


def test_missing_critical_column_detected() -> None:
    header = [c for c in _FULL_HEADER if c != "quality_1_10"]
    result = validate_header(header)
    assert "quality_1_10" in result["missing_critical"]
    assert not is_feeder_healthy(header)


def test_one_name_column_suffices() -> None:
    header = [c for c in _FULL_HEADER if c != "full_name"]  # company_name bleibt
    assert is_feeder_healthy(header)
    assert validate_header(header)["missing_name"] == []


def test_both_name_columns_missing_flagged() -> None:
    header = [c for c in _FULL_HEADER if c not in {"company_name", "full_name"}]
    assert validate_header(header)["missing_name"] == ["company_name", "full_name"]
    assert not is_feeder_healthy(header)


def test_missing_optional_does_not_break_health() -> None:
    header = [c for c in _FULL_HEADER if c != "company_size"]
    assert is_feeder_healthy(header)
    assert "company_size" in validate_header(header)["missing_known"]


def test_critical_and_name_are_subset_of_known() -> None:
    assert APOLLO_CRITICAL_COLUMNS <= APOLLO_KNOWN_COLUMNS
    assert APOLLO_NAME_COLUMNS <= APOLLO_KNOWN_COLUMNS


def test_header_whitespace_is_stripped() -> None:
    header = [f"  {c}  " for c in _FULL_HEADER]
    assert is_feeder_healthy(header)


def test_find_apollo_csv_empty_dir(tmp_path: Path) -> None:
    assert find_apollo_csv(tmp_path) is None


def test_find_apollo_csv_picks_newest(tmp_path: Path) -> None:
    old = tmp_path / "old.csv"
    old.write_text("a", encoding="utf-8")
    new = tmp_path / "new.csv"
    new.write_text("b", encoding="utf-8")
    os.utime(old, (1000, 1000))
    os.utime(new, (2000, 2000))
    assert find_apollo_csv(tmp_path) == new
