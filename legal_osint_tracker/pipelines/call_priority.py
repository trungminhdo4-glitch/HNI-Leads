"""Call-Prioritaet: deterministische Anruf-Reihenfolge innerhalb eines OLF-Tiers.

Der Broker arbeitet HOT/WARM-Listen von oben nach unten ab. Reine
Confidence-Ordnung stellt dabei unbelegte oder nicht kontaktierbare Leads
nach vorn. Diese Regel sortiert nach:

1. Risikoabzug zuletzt (Insolvenz-Flag, Risiko-Score > 0.3 wie Pipeline-Warnschwelle)
2. Kontaktierbarkeit (Telefon vor E-Mail vor keinem Kontakt)
3. Confidence (hoch zuerst), dann Belegdichte, dann Liquiditaet
4. Name (stabile, deterministische Gleichstandsaufloesung)

Rein, ohne IO, ohne Modell — erklaerbar und testbar. Keine Schema-Aenderung:
nur Export-Reihenfolge.
"""

from __future__ import annotations

from typing import Any

from legal_osint_tracker.models.hni_profile import HNIProfile

#: Risiko-Schwelle analog zur Pipeline-Warnung (run_discovery_v3: Risiko-Log).
RISK_PENALTY_ABOVE = 0.3


def call_priority_key(p: HNIProfile) -> tuple[Any, ...]:
    """Sortierschluessel (kleiner = frueher anrufen)."""
    insolvent = 1 if p.insolvenz_flag else 0
    try:
        risk_hi = 1 if float(p.risk_score or 0.0) > RISK_PENALTY_ABOVE else 0
    except (TypeError, ValueError):
        risk_hi = 0
    has_phone = 0 if (p.kontakt_telefon or "").strip() else 1
    has_email = 0 if (p.kontakt_email or "").strip() else 1
    try:
        confidence = round(float(p.confidence or 0.0), 4)
    except (TypeError, ValueError):
        confidence = 0.0
    evidence_depth = len(p.evidence_ids or [])
    try:
        liquidity = round(float(p.liquidity_score or 0.0), 4)
    except (TypeError, ValueError):
        liquidity = 0.0
    return (
        insolvent,
        risk_hi,
        has_phone,
        has_email,
        -confidence,
        -evidence_depth,
        -liquidity,
        (p.name or "").strip().lower(),
    )


def sort_for_call(profiles: list[HNIProfile]) -> list[HNIProfile]:
    """Stabil nach Call-Prioritaet sortiert (Eingabeliste unveraendert)."""
    return sorted(profiles, key=call_priority_key)
