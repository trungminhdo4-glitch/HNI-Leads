"""Call-Prioritaet: deterministische Anruf-Reihenfolge je OLF-Blatt (Broker-Nutzen).

Luecke: HOT/WARM-Listen sind reine Confidence-Schwellen ohne Reihenfolge —
ein telefonloser 0.9-Lead steht vor einem anrufbaren 0.75-Lead, jeder
Outreach-Stunde fehlt die Ordnung. Diese Tests beweisen die Sortierregel
(kontaktierbar > belegt > Score, insolvent/risikoabzug zuletzt, stabil).
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.call_priority import call_priority_key
from legal_osint_tracker.pipelines.olf_classifier import OLFTier
from legal_osint_tracker.pipelines.olf_export import OLFExporter


def _p(name: str, **over) -> HNIProfile:
    base = {
        "entity_type": "juristische_person",
        "name": name,
        "register_nr": f"HRB {name}",
        "liquidity_score": 0.7,
        "confidence": 0.7,
        "luxury_score": 0.4,
        "ba_intent_score": 0.2,
        "kontakt_telefon": "030 1",
        "kontakt_email": "a@example.test",
        "evidence_ids": ["handelsregister"],
        "sources": ["handelsregister"],
        "created_at": datetime.fromisoformat("2026-09-01T10:00:00"),
    }
    base.update(over)
    return HNIProfile(**base)


def test_phone_first_confidence_second() -> None:
    """Anrufbarer 0.75 schlaegt telefonlosen 0.9 (Kontaktierbarkeit zuerst)."""
    no_phone = _p("Ohne", kontakt_telefon=None, kontakt_email=None, confidence=0.9)
    callable_lead = _p("Mit", confidence=0.75)
    assert sorted([no_phone, callable_lead], key=call_priority_key)[0].name == "Mit"


def test_email_beats_no_contact() -> None:
    mail_only = _p("Mail", kontakt_telefon=None, confidence=0.6)
    silent = _p("Still", kontakt_telefon=None, kontakt_email=None, confidence=0.85)
    assert sorted([silent, mail_only], key=call_priority_key)[0].name == "Mail"


def test_insolvent_and_high_risk_last() -> None:
    """Insolvenz/Risikoabzug sortieren hinter gleich stark belegte Leads."""
    risky = _p("Riskant", insolvenz_flag=True, confidence=0.95)
    clean = _p("Sauber", confidence=0.71)
    assert sorted([risky, clean], key=call_priority_key)[0].name == "Sauber"


def test_more_evidence_wins_ties() -> None:
    thin = _p("Duenn", confidence=0.8, evidence_ids=["handelsregister"])
    rich = _p(
        "Reich",
        confidence=0.8,
        evidence_ids=["handelsregister", "bundesanzeiger", "impressum"],
    )
    assert sorted([thin, rich], key=call_priority_key)[0].name == "Reich"


def test_order_is_deterministic_and_total() -> None:
    """Gleiche Eingabe -> gleiche Reihenfolge; kein Crash bei leeren Feldern."""
    bare = HNIProfile(entity_type="juristische_person", name="Kahl")
    leads = [_p("B"), bare, _p("A")]
    first = [p.name for p in sorted(leads, key=call_priority_key)]
    second = [p.name for p in sorted(leads, key=call_priority_key)]
    assert first == second
    assert sorted(first) == sorted(p.name for p in leads)


@patch("legal_osint_tracker.pipelines.olf_export.get_sheets_client")
def test_exporter_writes_priority_order(mock_gc: MagicMock) -> None:
    """OLF-Export schreibt Bucket-Zeilen in Call-Prioritaet (nicht Eingabereihenfolge)."""
    ws = MagicMock()
    ws.id = 7
    ws.get_all_values.return_value = []
    sh = MagicMock()
    sh.worksheet.return_value = ws
    mock_gc.return_value.open_by_key.return_value = sh

    low_first = _p("OhneTel", kontakt_telefon=None, kontakt_email=None, confidence=0.9)
    high_first = _p("MitTel", confidence=0.72)
    counts = OLFExporter().export([(low_first, OLFTier.HOT), (high_first, OLFTier.HOT)], "sid")

    assert counts.get("OLF_HOT") == 2
    args, _kw = ws.append_rows.call_args
    names = [row[0] for row in args[0]]
    assert names == ["MitTel", "OhneTel"]
