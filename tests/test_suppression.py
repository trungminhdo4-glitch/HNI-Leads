"""Do-Not-Contact-/Suppression-Guard — nur Dummy-Fixtures, keine echte PII.

DSGVO Art. 21: Widersprechende duerfen in keinem Export-Pfad (batch_upsert,
Legacy, OLF) auftauchen. Fail-closed: kaputte Liste => kein Export.
"""
from __future__ import annotations

import json

import pytest

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.suppression import (
    SuppressionList,
    SuppressionLoadError,
)


def _profile(**overrides) -> HNIProfile:
    base = {
        "entity_type": "juristische_person",
        "name": "Dummy Firma GmbH",
        "liquidity_score": 0.5,
    }
    base.update(overrides)
    return HNIProfile(**base)


def _write_list(tmp_path, entries):
    path = tmp_path / "suppression_list.json"
    path.write_text(json.dumps({"entries": entries}), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Laden
# ---------------------------------------------------------------------------
def test_load_missing_file_is_empty(tmp_path):
    sup = SuppressionList.load(tmp_path / "gibt_es_nicht.json")
    assert len(sup) == 0
    assert sup.is_suppressed(name="Irgendwer") is False


def test_load_broken_json_fails_closed(tmp_path):
    path = tmp_path / "suppression_list.json"
    path.write_text("{kein json", encoding="utf-8")
    with pytest.raises(SuppressionLoadError):
        SuppressionList.load(path)


def test_load_wrong_shape_fails_closed(tmp_path):
    path = tmp_path / "suppression_list.json"
    path.write_text(json.dumps({"entries": "nicht-eine-liste"}), encoding="utf-8")
    with pytest.raises(SuppressionLoadError):
        SuppressionList.load(path)


# ---------------------------------------------------------------------------
# Matching / Normalisierung
# ---------------------------------------------------------------------------
def test_name_match_is_case_and_whitespace_insensitive(tmp_path):
    path = _write_list(tmp_path, [{"name": "  Max   Beispiel "}])
    sup = SuppressionList.load(path)
    assert sup.is_suppressed(name="max beispiel") is True
    assert sup.is_suppressed(name="MAX  BEISPIEL") is True
    assert sup.is_suppressed(name="Maxi Beispiel") is False


def test_each_field_blocks_independently(tmp_path):
    path = _write_list(
        tmp_path,
        [{"email": "Widerspruch@Beispiel.DE", "company": "Sperr GmbH"}],
    )
    sup = SuppressionList.load(path)
    # E-Mail blockt auch ohne Namens-Match
    assert sup.is_suppressed(name="Anderer Name", email="widerspruch@beispiel.de")
    # Firma blockt eigenstaendig
    assert sup.is_suppressed(company="sperr gmbh")
    # Nicht gelistete Felder blocken nicht
    assert sup.is_suppressed(name="Anderer Name", email="ok@beispiel.de") is False


def test_phone_suffix_match_tolerates_country_prefix(tmp_path):
    path = _write_list(tmp_path, [{"phone": "+49 30 1234567"}])
    sup = SuppressionList.load(path)
    assert sup.is_suppressed(phone="030 1234567") is True
    assert sup.is_suppressed(phone="+49-30-1234567") is True
    assert sup.is_suppressed(phone="030 7654321") is False


def test_short_phone_requires_exact_match(tmp_path):
    path = _write_list(tmp_path, [{"phone": "12345"}])
    sup = SuppressionList.load(path)
    assert sup.is_suppressed(phone="12345") is True
    # Suffix-Logik darf bei Kurz-Nummern nicht greifen (912345 endet auf 12345)
    assert sup.is_suppressed(phone="912345") is False


def test_register_nr_match(tmp_path):
    path = _write_list(tmp_path, [{"register_nr": "HRB 12345 B"}])
    sup = SuppressionList.load(path)
    assert sup.is_suppressed(register_nr="hrb 12345 b") is True
    assert sup.is_suppressed(register_nr="HRB 99999 B") is False


def test_empty_candidate_fields_never_match(tmp_path):
    """Leere Profil-Felder duerfen nicht gegen leere Listen-Felder matchen."""
    path = _write_list(tmp_path, [{"name": "Max Beispiel", "email": ""}])
    sup = SuppressionList.load(path)
    assert sup.is_suppressed(name="", email="", phone="", company="") is False


# ---------------------------------------------------------------------------
# Profile / Rows
# ---------------------------------------------------------------------------
def test_filter_profiles_counts_and_keeps_order(tmp_path):
    path = _write_list(tmp_path, [{"name": "Gesperrt GmbH"}])
    sup = SuppressionList.load(path)
    profiles = [
        _profile(name="Erlaubt A GmbH"),
        _profile(name="Gesperrt GmbH"),
        _profile(name="Erlaubt B GmbH"),
    ]
    kept, suppressed = sup.filter_profiles(profiles)
    assert suppressed == 1
    assert [p.name for p in kept] == ["Erlaubt A GmbH", "Erlaubt B GmbH"]


def test_profile_matches_via_email(tmp_path):
    path = _write_list(tmp_path, [{"email": "sperr@beispiel.de"}])
    sup = SuppressionList.load(path)
    blocked = _profile(name="Neutral GmbH", kontakt_email="SPERR@beispiel.de")
    assert sup.is_suppressed_profile(blocked) is True


def test_row_matches_firmenname_and_geschaeftsfuehrer(tmp_path):
    path = _write_list(tmp_path, [{"name": "Max Beispiel"}, {"company": "Sperr GmbH"}])
    sup = SuppressionList.load(path)
    assert sup.is_suppressed_row({"firmenname": "Sperr GmbH"}) is True
    assert sup.is_suppressed_row({"geschaeftsfuehrer": "Max Beispiel"}) is True
    # Firmenname wird auch gegen die Namens-Liste geprueft (natuerliche Person als Inhaber)
    assert sup.is_suppressed_row({"firmenname": "max beispiel"}) is True
    assert sup.is_suppressed_row({"firmenname": "Frei GmbH"}) is False


# ---------------------------------------------------------------------------
# Integration: batch_upsert_hni_to_sheet filtert VOR Sheet-I/O
# ---------------------------------------------------------------------------
def test_batch_upsert_suppresses_before_sheet_io(tmp_path, monkeypatch):
    import export_to_sheets as ets
    import legal_osint_tracker.suppression as sup_mod

    path = _write_list(tmp_path, [{"name": "Gesperrt GmbH"}])
    monkeypatch.setattr(sup_mod, "DEFAULT_SUPPRESSION_PATH", path)

    appended_rows: list[list] = []
    from unittest.mock import MagicMock

    ws = MagicMock()
    monkeypatch.setattr(ets, "ensure_chad_sheet", lambda *a, **k: ws)
    monkeypatch.setattr(ets, "verify_or_rebuild_headers", lambda *a, **k: {})
    monkeypatch.setattr(ets, "_retry_get_all_values", lambda _ws: [list(ets.CHAD_HEADERS)])
    monkeypatch.setattr(ets, "_retry_update", lambda *a, **k: None)
    monkeypatch.setattr(
        ets, "_retry_append_rows", lambda _ws, rows: appended_rows.extend(rows)
    )
    monkeypatch.setattr(ets.time, "sleep", lambda _s: None)

    result = ets.batch_upsert_hni_to_sheet(
        [_profile(name="Gesperrt GmbH"), _profile(name="Erlaubt GmbH")]
    )

    assert result["suppressed"] == 1
    assert result["added"] == 1
    exported_names = [row[0] for row in appended_rows]
    assert exported_names == ["Erlaubt GmbH"]


def test_batch_upsert_all_suppressed_touches_no_sheet(tmp_path, monkeypatch):
    import export_to_sheets as ets
    import legal_osint_tracker.suppression as sup_mod

    path = _write_list(tmp_path, [{"name": "Gesperrt GmbH"}])
    monkeypatch.setattr(sup_mod, "DEFAULT_SUPPRESSION_PATH", path)

    def _boom(*_a, **_k):
        raise AssertionError("Sheet-I/O darf bei 0 verbleibenden Profilen nicht passieren")

    monkeypatch.setattr(ets, "ensure_chad_sheet", _boom)

    result = ets.batch_upsert_hni_to_sheet([_profile(name="Gesperrt GmbH")])
    assert result == {
        "updated": 0,
        "added": 0,
        "skipped": 0,
        "suppressed": 1,
        "total": 0,
    }
