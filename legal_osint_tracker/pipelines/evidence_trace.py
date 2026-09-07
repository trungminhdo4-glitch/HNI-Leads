"""
Rein deterministische Evidence-Ableitung für OLF-Profile (kein IO, kein Netzwerk).

Schließt die Traceability-Lücke zwischen Empfehlung und Beleg:

    OLF-Tier <- confidence <- score_components <- evidence_ids <- source records

sowie Negativ-Evidenz (contradicting) und offene Lücken (missing) nach
Empfehlungs-Traceability-Vertrag. Alle Funktionen sind pure und arbeiten
nur auf dem übergebenen Profil.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - nur für Typisierung
    from legal_osint_tracker.models.hni_profile import HNIProfile

INSOLVENZ_EVIDENCE_LABEL = "insolvenzverfahren"


def _dedupe_preserve(seq: list[str]) -> list[str]:
    """Entfernt Duplikate, erhält Erst-Reihenfolge; ignoriert leere Einträge."""
    seen: set[str] = set()
    out: list[str] = []
    for x in seq:
        s = (x or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def derive_evidence_ids(p: HNIProfile) -> list[str]:
    """Beleg-IDs aus allen am Profil vorhandenen Quellen-Referenzen.

    Berücksichtigt ``sources`` plus qualifizierte Einzel-Referenzen
    (Impressum-URL, M&A-URL, Registernummer), damit auch Profile ohne
    ``sources``-Einträge noch rückverfolgbar bleiben.
    """
    ids: list[str] = list(p.sources or [])
    if p.impressum_url and str(p.impressum_url).strip():
        ids.append(f"impressum:{str(p.impressum_url).strip()}")
    if p.ma_listing_url and str(p.ma_listing_url).strip():
        ids.append(f"ma_listing:{str(p.ma_listing_url).strip()}")
    if p.register_nr and str(p.register_nr).strip():
        ids.append(f"register:{str(p.register_nr).strip()}")
    return _dedupe_preserve(ids)


def derive_contradicting_evidence(p: HNIProfile) -> list[str]:
    """Negativ-Evidenz, die gegen eine Kaufkraft-Empfehlung spricht."""
    out: list[str] = []
    if p.insolvenz_flag:
        out.append(INSOLVENZ_EVIDENCE_LABEL)
    return out


def derive_missing_evidence(p: HNIProfile) -> list[str]:
    """Offene Beleg-Lücken, die einer Export-/Anruf-Empfehlung im Weg stehen."""
    missing: list[str] = []
    if not (p.kontakt_telefon or "").strip():
        missing.append("telefon")
    if not (p.kontakt_email or "").strip():
        missing.append("email")
    if not derive_evidence_ids(p):
        missing.append("quelle")
    if not (p.register_nr or "").strip():
        missing.append("register_nr")
    return missing
