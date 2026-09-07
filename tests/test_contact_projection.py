"""Feldgranulares Kontakt-Update: Sheet-Projektion ohne Score-Wipe.

Luecke (Projection Contract): Alle Sheet-Writer (``batch_upsert_hni_to_sheet``,
``upsert_single_hni``) ueberschreiben ganze Zeilen. Wer nur ein Telefon kennt
(z. B. Backfill/Fast-Path), muss dafuer ein *vollstaendiges* Profil
mitliefern — sonst wuerden Score/Tier/Evidence/Confidence/Provenance still
auf 0.0/leer zurueckfallen (DB canonical truth vs. stale Sheet-Projektion).

Kontrakt von ``update_contact_fields``:
- Schreibt NUR TEL- + EMAIL-Zellen bestehender Zeilen (Match-Key NAME|COMPANY).
- Alle anderen Zellen (Scores, Tier, Evidence, Provenance, ...) bleiben
  unangetastet — auch wenn das uebergebene Profil dort 0.0/leer traegt.
- Fehlende Zeilen werden NICHT angelegt (kein unvollstaendiger Insert);
  sie kommen ueber den naechsten Voll-Export.
- Profile ohne Telefon UND ohne E-Mail werden geskippt (nichts zu projizieren).
- Do-Not-Contact-Gate wie der Batch-Pfad (fail-closed).
"""

from __future__ import annotations

import json
from datetime import datetime
from unittest.mock import MagicMock

import export_to_sheets as ets
import legal_osint_tracker.suppression as sup_mod
from legal_osint_tracker.models.hni_profile import HNIProfile


def _evi_profile(**overrides) -> HNIProfile:
    base = {
        "entity_type": "juristische_person",
        "name": "Kontakt GmbH",
        "company_affiliation": "Kontakt GmbH",
        "register_nr": "HRB 9090 B",
        "liquidity_score": 0.9,
        "confidence": 0.9,
        "luxury_score": 0.5,
        "ba_intent_score": 0.3,
        "olf_tier": "HOT",
        "kontakt_telefon": "030 ALT",
        "kontakt_email": "alt@example.test",
        "score_components": {"liquidity": 0.4},
        "evidence_ids": ["handelsregister", "bundesanzeiger"],
        "discovery_keywords": ["Keyword A"],
        "sources": ["handelsregister"],
        "created_at": datetime.fromisoformat("2026-09-01T10:00:00"),
    }
    base.update(overrides)
    return HNIProfile(**base)


def _empty_suppression(tmp_path, monkeypatch) -> None:
    path = tmp_path / "suppression_list.json"
    path.write_text(json.dumps({"entries": []}), encoding="utf-8")
    monkeypatch.setattr(sup_mod, "DEFAULT_SUPPRESSION_PATH", path)


def _fake_sheet(monkeypatch, existing: list[list]) -> tuple[MagicMock, list]:
    """Fake-Worksheet mit existierenden Zeilen; captured alle Updates."""
    ws = MagicMock()
    monkeypatch.setattr(ets, "ensure_chad_sheet", lambda *a, **k: ws)
    monkeypatch.setattr(
        ets, "_retry_get_all_values", lambda _ws: [list(ets.CHAD_HEADERS)] + existing
    )
    updates: list[tuple] = []
    monkeypatch.setattr(ets, "_retry_update", lambda *a, **k: updates.append((a, k)))
    monkeypatch.setattr(ets, "_retry_append_rows", lambda *a, **k: None)
    monkeypatch.setattr(ets.time, "sleep", lambda _s: None)
    return ws, updates


def test_contact_update_only_touches_tel_email(tmp_path, monkeypatch) -> None:
    """Projektion: nur TEL-/EMAIL-Zellen werden geschrieben, Rest unangetastet."""
    _empty_suppression(tmp_path, monkeypatch)
    full_row = ets._hni_to_chad_row(_evi_profile())
    _ws, updates = _fake_sheet(monkeypatch, [full_row])

    result = ets.update_contact_fields(
        [_evi_profile(kontakt_telefon="030 NEU", kontakt_email="neu@example.test")]
    )

    assert result == {"updated": 1, "skipped": 0, "suppressed": 0, "total": 1}
    # TEL+EMAIL sind benachbart -> ein atomarer Range-Write.
    assert len(updates) == 1
    (args, _kw) = updates[0]
    tel_col = ets._col_letter(ets.CHAD_HEADERS.index("TEL") + 1)
    mail_col = ets._col_letter(ets.CHAD_HEADERS.index("EMAIL") + 1)
    assert args[1] == f"{tel_col}2:{mail_col}2"
    assert args[2][0] == ["030 NEU", "neu@example.test"]


def test_phone_only_profile_cannot_destroy_scores(tmp_path, monkeypatch) -> None:
    """Negativkontrolle §20: DB kennt 0.9/HOT/[A,B], Update kennt nur Telefon.

    Nach dem Update: Telefon neu, Score/Tier/Evidence/Provenance identisch.
    (Der Fake wendet Updates auf eine Kopie an — beweist Zellgranularitaet.)
    """
    _empty_suppression(tmp_path, monkeypatch)
    stored = ets._hni_to_chad_row(_evi_profile())
    _ws, updates = _fake_sheet(monkeypatch, [stored])

    phone_only = _evi_profile(
        liquidity_score=0.0,
        confidence=0.0,
        luxury_score=0.0,
        ba_intent_score=0.0,
        olf_tier=None,
        kontakt_telefon="030 NEU",
        kontakt_email=None,
        score_components={},
        evidence_ids=[],
        discovery_keywords=[],
        hinweis=None,
    )
    result = ets.update_contact_fields([phone_only])

    assert result["updated"] == 1
    # Nur EIN Update (EMAIL leer -> nichts zu projizieren).
    assert len(updates) == 1
    (args, _kw) = updates[0]
    tel_col = ets._col_letter(ets.CHAD_HEADERS.index("TEL") + 1)
    assert args[1] == f"{tel_col}2"
    # Wende das Update an und vergleiche Zelle fuer Zelle.
    after = list(stored)
    after[ets.CHAD_HEADERS.index("TEL")] = args[2][0][0]
    assert after[ets.CHAD_HEADERS.index("TEL")] == "030 NEU"
    assert (
        after[ets.CHAD_HEADERS.index("LIQUIDITY_SCORE")]
        == stored[ets.CHAD_HEADERS.index("LIQUIDITY_SCORE")]
    )
    assert after[ets.CHAD_HEADERS.index("Beleg-IDs")] == stored[ets.CHAD_HEADERS.index("Beleg-IDs")]
    assert (
        after[ets.CHAD_HEADERS.index("Discovery-Keywords")]
        == stored[ets.CHAD_HEADERS.index("Discovery-Keywords")]
    )
    assert "None" not in " | ".join(str(c) for c in after)


def test_missing_row_is_skipped_not_appended(tmp_path, monkeypatch) -> None:
    """Kein unvollstaendiger Insert: unbekannte Keys -> skipped, kein Append."""
    _empty_suppression(tmp_path, monkeypatch)
    _ws, updates = _fake_sheet(monkeypatch, [])
    appended: list = []
    monkeypatch.setattr(ets, "_retry_append_rows", lambda _ws, rows: appended.extend(rows))

    result = ets.update_contact_fields([_evi_profile(kontakt_telefon="030 X")])

    assert result == {"updated": 0, "skipped": 1, "suppressed": 0, "total": 1}
    assert updates == []
    assert appended == []


def test_empty_contact_is_skipped(tmp_path, monkeypatch) -> None:
    """Weder Telefon noch E-Mail -> nichts zu projizieren."""
    _empty_suppression(tmp_path, monkeypatch)
    full_row = ets._hni_to_chad_row(_evi_profile())
    _ws, updates = _fake_sheet(monkeypatch, [full_row])

    result = ets.update_contact_fields([_evi_profile(kontakt_telefon=None, kontakt_email="")])

    assert result == {"updated": 0, "skipped": 1, "suppressed": 0, "total": 1}
    assert updates == []
