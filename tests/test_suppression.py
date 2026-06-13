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


def test_profile_company_suppressed_by_company_field(tmp_path):
    """Regression: {"company": "X GmbH"} muss ein juristische_person-Profil blocken.

    Frueher kam der Firmenname nur als ``name`` (gegen _names) durch; der
    ``company``-Parameter erhielt company_affiliation (=None fuer Firmen) -> ein
    Company-Eintrag blockte ein Firmen-Profil nie (DSGVO Art. 21 Bypass).
    """
    path = _write_list(tmp_path, [{"company": "Sperr GmbH"}])
    sup = SuppressionList.load(path)
    blocked = _profile(name="Sperr GmbH")  # juristische_person, company_affiliation=None
    assert sup.is_suppressed_profile(blocked) is True


def test_profile_natural_person_company_affiliation_still_suppressed(tmp_path):
    """Guard: natuerliche Person mit gesperrter Firmen-Zugehoerigkeit bleibt geblockt.

    Schuetzt gegen den naiven Fix (company=profile.name), der die Firmen-
    Zugehoerigkeit einer Person nicht mehr pruefen wuerde.
    """
    path = _write_list(tmp_path, [{"company": "Beispiel GmbH"}])
    sup = SuppressionList.load(path)
    blocked = _profile(
        entity_type="natuerliche_person",
        name="Max Beispiel",
        company_affiliation="Beispiel GmbH",
    )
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


# ---------------------------------------------------------------------------
# Integration: Kuzu-Lead-Sync (lead_sheet.py) respektiert das Gate
# ---------------------------------------------------------------------------
def _fake_kuzu(company_rows, gf_rows=None):
    class FakeDb:
        def run(self, query: str, params=None):
            if "MAListing" in query:
                return []
            if "IST_GESCHAEFTSFUEHRER" in query:
                return gf_rows or []
            return company_rows

    class FakeKuzu:
        def __init__(self, _path: str, reset_graph: bool = False):
            pass

        def __enter__(self):
            return FakeDb()

        def __exit__(self, *args):
            return False

    return FakeKuzu


def _kuzu_company(firmenname: str, register_nr: str) -> dict:
    return {
        "firmenname": firmenname,
        "register_nr": register_nr,
        "sitz": "Berlin",
        "liquiditaet_score": 0.5,
        "status": "aktiv",
        "rechtsform": "GmbH",
        "registergericht": "Charlottenburg",
        "umsatz_eur": 1_000_000.0,
        "eigenkapital_eur": 500_000.0,
        "bilanzsumme_eur": 2_000_000.0,
        "gewinn_verlust_eur": None,
        "quelle_url": "https://example.com/x",
        "geschaeftsfuehrer": "",
    }


def _patch_lead_sheet_deps(monkeypatch, ws, fake_kuzu) -> None:
    from unittest.mock import MagicMock

    base = "legal_osint_tracker.pipelines.lead_sheet"
    monkeypatch.setattr(f"{base}.KuzuConnector", fake_kuzu)
    monkeypatch.setattr(f"{base}.get_leads_worksheet", lambda _t: (MagicMock(), ws))
    monkeypatch.setattr(
        f"{base}.PropertyMatcher",
        lambda *a, **k: MagicMock(find_matches=lambda *x, **y: []),
    )
    monkeypatch.setattr(
        f"{base}.CrossReferenceMatcher",
        lambda *a, **k: MagicMock(match_person=lambda *x, **y: False),
    )
    monkeypatch.setattr(
        f"{base}.get_settings",
        lambda: {"kuzu": {"db_path": "x"}, "property_matching": {}, "cross_reference": {}},
    )


def _lead_sheet_ws(existing_data_rows):
    """MagicMock-Worksheet mit LEAD_COLUMNS-Headern + gegebenen Datenzeilen."""
    from unittest.mock import MagicMock

    from legal_osint_tracker.pipelines.lead_sheet import LEAD_COLUMNS

    ws = MagicMock()
    ws.get_all_values.return_value = [list(LEAD_COLUMNS)] + existing_data_rows
    ws.row_values.return_value = list(LEAD_COLUMNS)
    ws.get.return_value = [list(LEAD_COLUMNS) + [""] * (25 - len(LEAD_COLUMNS))]
    return ws


def test_kuzu_sync_skips_suppressed_company(tmp_path, monkeypatch):
    import legal_osint_tracker.suppression as sup_mod
    from legal_osint_tracker.pipelines.lead_sheet import (
        LEAD_COLUMNS,
        _sync_kuzu_leads_into_worksheet,
    )

    monkeypatch.setattr(
        sup_mod, "DEFAULT_SUPPRESSION_PATH",
        _write_list(tmp_path, [{"company": "Gesperrt GmbH"}]),
    )
    ws = _lead_sheet_ws([])
    _patch_lead_sheet_deps(
        monkeypatch,
        ws,
        _fake_kuzu([
            _kuzu_company("Gesperrt GmbH", "R1"),
            _kuzu_company("Erlaubt GmbH", "R2"),
        ]),
    )

    n_companies, n_ma = _sync_kuzu_leads_into_worksheet("Leads")

    assert (n_companies, n_ma) == (1, 0)
    ws.append_rows.assert_called_once()
    appended = ws.append_rows.call_args[0][0]
    firma_idx = LEAD_COLUMNS.index("Firma")
    assert [r[firma_idx] for r in appended] == ["Erlaubt GmbH"]


def test_kuzu_sync_suppressed_existing_row_not_updated(tmp_path, monkeypatch):
    import legal_osint_tracker.suppression as sup_mod
    from legal_osint_tracker.pipelines.lead_sheet import (
        LEAD_COLUMNS,
        _sync_kuzu_leads_into_worksheet,
    )

    monkeypatch.setattr(
        sup_mod, "DEFAULT_SUPPRESSION_PATH",
        _write_list(tmp_path, [{"register_nr": "R1"}]),
    )
    reg_idx = LEAD_COLUMNS.index("register_nr")
    existing = [""] * len(LEAD_COLUMNS)
    existing[reg_idx] = "R1"
    ws = _lead_sheet_ws([existing])
    _patch_lead_sheet_deps(
        monkeypatch, ws, _fake_kuzu([_kuzu_company("Gesperrt GmbH", "R1")])
    )

    n_companies, _ = _sync_kuzu_leads_into_worksheet("Leads")

    assert n_companies == 0
    ws.update_cells.assert_not_called()
    ws.append_rows.assert_not_called()


def test_kuzu_sync_suppresses_via_geschaeftsfuehrer_name(tmp_path, monkeypatch):
    import legal_osint_tracker.suppression as sup_mod
    from legal_osint_tracker.pipelines.lead_sheet import _sync_kuzu_leads_into_worksheet

    monkeypatch.setattr(
        sup_mod, "DEFAULT_SUPPRESSION_PATH",
        _write_list(tmp_path, [{"name": "Max Beispiel"}]),
    )
    ws = _lead_sheet_ws([])
    _patch_lead_sheet_deps(
        monkeypatch,
        ws,
        _fake_kuzu(
            [_kuzu_company("Neutral GmbH", "R9")],
            gf_rows=[{"register_nr": "R9", "name": "Max Beispiel"}],
        ),
    )

    n_companies, _ = _sync_kuzu_leads_into_worksheet("Leads")

    assert n_companies == 0
    ws.append_rows.assert_not_called()


# ---------------------------------------------------------------------------
# Integration: Personen-Leads-Export (Name + Telefon) respektiert das Gate
# ---------------------------------------------------------------------------
def test_export_person_leads_filters_suppressed_person(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    import legal_osint_tracker.suppression as sup_mod
    from legal_osint_tracker.pipelines.lead_sheet import export_person_leads

    monkeypatch.setattr(
        sup_mod, "DEFAULT_SUPPRESSION_PATH",
        _write_list(tmp_path, [{"phone": "+49 30 1234567"}]),
    )
    persons = [
        {"id": "p1", "name": "Gesperrte Person", "phone": "030 1234567", "plz": "10115"},
        {"id": "p2", "name": "Erlaubte Person", "phone": "030 9999999", "plz": "10117"},
    ]

    class FakeDb:
        def run(self, query, params=None):
            return persons

    class FakeKuzu:
        def __init__(self, _path, reset_graph=False):
            pass

        def __enter__(self):
            return FakeDb()

        def __exit__(self, *args):
            return False

    base = "legal_osint_tracker.pipelines.lead_sheet"
    monkeypatch.setattr(f"{base}.KuzuConnector", FakeKuzu)
    monkeypatch.setattr(
        f"{base}.get_settings",
        lambda: {"google_sheets": {}, "kuzu": {"db_path": "x"}, "cross_reference": {}},
    )
    monkeypatch.setattr(
        f"{base}.CrossReferenceMatcher",
        lambda *a, **k: MagicMock(match_person=lambda *x, **y: False),
    )
    monkeypatch.setattr(
        f"{base}.compute_aggregated_person_detail",
        lambda _pid, _db: {"anzahl_firmen": 1, "total_score": 0.5, "firmen": ["X GmbH"]},
    )
    pws = MagicMock()
    wb = MagicMock()
    wb.worksheet.return_value = pws
    monkeypatch.setattr(f"{base}.open_workbook", lambda: wb)

    written = export_person_leads("Personen-Leads")

    assert written == 1
    data_update = pws.update.call_args_list[-1]
    rows = data_update[0][1]
    assert [r[0] for r in rows] == ["Erlaubte Person"]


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
