"""Tests für Homeowner-Adapter (CSV/JSONL)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from legal_osint_tracker.pipelines.homeowner_adapter import HomeownerAdapter


def test_csv_load(tmp_path: Path) -> None:
    f = tmp_path / "h.csv"
    f.write_text(
        "url,title,price_eur,address_raw,kontakt_name,raw_text,scraped_at\n"
        "http://a/A,A Titel,500000,Str. 1,Max,Text h,2020-01-01\n",
        encoding="utf-8",
    )
    a = HomeownerAdapter()
    rows = a.load(f)
    assert len(rows) == 1
    assert rows[0].url == "http://a/A"
    assert rows[0].kontakt_name == "Max"


def test_jsonl_load(tmp_path: Path) -> None:
    f = tmp_path / "h.jsonl"
    line = {
        "url": "https://u",
        "title": "T",
        "raw_text": "Hallo",
        "scraped_at": "2021-05-05",
    }
    f.write_text(json.dumps(line) + "\n", encoding="utf-8")
    a = HomeownerAdapter()
    rows = a.load(f)
    assert len(rows) == 1
    assert rows[0].raw_text == "Hallo"


def test_missing_columns_no_keyerror(tmp_path: Path) -> None:
    f = tmp_path / "sparse.csv"
    f.write_text("x,y\n1,2\n", encoding="utf-8")
    a = HomeownerAdapter()
    rows = a.load(f)
    assert len(rows) == 1
    d = a.to_property_match_input(rows)
    assert "name_norm" in d[0] and d[0]["id"].startswith("csv-row-")
