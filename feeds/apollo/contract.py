"""Apollo-Aggregator -> HNI Feeder-Contract (Schema-/Header-Drift-Guard).

Apollo (eigenes Repo: D:\\projects\\anti_bot_experiments\\apollo_aggregator, eigene Git-
History, KEIN Remote) exportiert eine CSV mit Berliner Entscheidertraeger-Datensaetzen.
``scripts/import_apollo_leads.py:apollo_row_to_db_dict()`` liest daraus genau die hier
deklarierten Spalten und mappt sie auf das buyer_leads-Schema (tolerant via ``row.get()``).

Weil Apollo sich UNABHAENGIG weiterentwickelt, ist eine umbenannte/entfernte Spalte ein
stiller Defekt: der Import laeuft weiter, produziert aber degradierte Leads (alles
"Unbekannt" bzw. vom Quality-Gate weggefiltert). ``validate_header()`` macht so einen
Drift sichtbar — rein header-/schema-basiert, OHNE je eine PII-Zeile zu lesen.

WICHTIG: Aendert sich ``apollo_row_to_db_dict()``, die Spaltenmengen hier mitpflegen
(dies ist die Single Source of Truth fuer den Feeder-Header-Vertrag).
"""
from __future__ import annotations

from pathlib import Path

# Lokaler, gitignorierter Operativ-Datenpfad (HNI .gitignore deckt ``data/`` + ``*.csv``).
# Apollo-CSV hierhin legen — NIE committen (PII).
APOLLO_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "feeds" / "apollo"

# Spalten, deren Fehlen den Import fachlich unbrauchbar macht:
# quality_1_10/email_quality -> Quality-Gate filtert sonst ALLES weg; email -> Kernkontakt;
# tier -> luxury_score/olf_tier/luxury_buyer_signal. Absenz = harter Feeder-Defekt.
APOLLO_CRITICAL_COLUMNS: frozenset[str] = frozenset({
    "quality_1_10",
    "email_quality",
    "email",
    "tier",
})

# Mindestens EINE dieser Spalten muss vorhanden sein (build_firmenname-Aufbau).
APOLLO_NAME_COLUMNS: frozenset[str] = frozenset({"company_name", "full_name"})

# Vollstaendige Menge der von apollo_row_to_db_dict() gelesenen Spalten (Stand 2026-06-15).
APOLLO_KNOWN_COLUMNS: frozenset[str] = APOLLO_CRITICAL_COLUMNS | APOLLO_NAME_COLUMNS | frozenset({
    "first_name", "last_name", "offene_gf_name", "company_location",
    "offene_company_number", "company_website", "collected_at",
    "company_industry", "seniority", "company_size", "title", "source",
})


def validate_header(header: list[str] | set[str]) -> dict[str, list[str]]:
    """Prueft eine CSV-Kopfzeile gegen den Feeder-Contract (NUR Header, keine Daten).

    Returns:
        dict mit ``missing_critical`` (kritische Spalten fehlen -> Feeder defekt),
        ``missing_name`` (leer wenn mind. eine Name-Spalte da ist, sonst beide) und
        ``missing_known`` (sonstige bekannte Spalten fehlen -> Daten degradieren).
    """
    present = {col.strip() for col in header}
    has_name = bool(APOLLO_NAME_COLUMNS & present)
    optional_known = APOLLO_KNOWN_COLUMNS - APOLLO_CRITICAL_COLUMNS - APOLLO_NAME_COLUMNS
    return {
        "missing_critical": sorted(APOLLO_CRITICAL_COLUMNS - present),
        "missing_name": [] if has_name else sorted(APOLLO_NAME_COLUMNS),
        "missing_known": sorted(optional_known - present),
    }


def is_feeder_healthy(header: list[str] | set[str]) -> bool:
    """True, wenn alle kritischen Spalten UND mindestens eine Name-Spalte vorhanden sind."""
    result = validate_header(header)
    return not result["missing_critical"] and not result["missing_name"]


def find_apollo_csv(data_dir: Path | None = None) -> Path | None:
    """Neueste ``*.csv`` im gitignorierten Operativ-Datenpfad (oder None). Liest KEINE Inhalte."""
    target = data_dir if data_dir is not None else APOLLO_DATA_DIR
    if not target.is_dir():
        return None
    csv_files = sorted(target.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    return csv_files[0] if csv_files else None
