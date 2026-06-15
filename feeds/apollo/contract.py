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

# HART kritische Spalten: ohne sie produziert der Import GAR NICHTS bzw. Muell.
# quality_1_10/email_quality -> ohne sie filtert das Quality-Gate ALLE Zeilen weg
# (verifiziert: Roh-CSV ohne diese -> 0 von 774 bestanden); email -> Kernkontakt eines
# Buyer-Leads. Absenz = fail-closed (Import-Abbruch).
APOLLO_CRITICAL_COLUMNS: frozenset[str] = frozenset({
    "quality_1_10",
    "email_quality",
    "email",
})

# Mindestens EINE dieser Spalten muss vorhanden sein (build_firmenname-Aufbau).
APOLLO_NAME_COLUMNS: frozenset[str] = frozenset({"company_name", "full_name"})

# Anreicherungs-/Signal-Spalten: Fehlen ist KEIN Defekt, sondern kontrollierte Degradation.
# tier steuert luxury_score/olf_tier/luxury_buyer_signal; fehlt es, faellt der Import auf
# konservative Defaults zurueck (luxury_score=0.1, olf_tier=None, luxury_buyer_signal=0).
# BEWUSST nicht hart-kritisch: ein aus seniority/quality abgeleitetes "Luxus"-Tier waere
# erfundenes Signal ("alles high value") und damit fachlich falsch.
APOLLO_SIGNAL_COLUMNS: frozenset[str] = frozenset({"tier"})

# Vollstaendige Menge der von apollo_row_to_db_dict() gelesenen Spalten (Stand 2026-06-15).
APOLLO_KNOWN_COLUMNS: frozenset[str] = (
    APOLLO_CRITICAL_COLUMNS | APOLLO_NAME_COLUMNS | APOLLO_SIGNAL_COLUMNS | frozenset({
        "first_name", "last_name", "offene_gf_name", "company_location",
        "offene_company_number", "company_website", "collected_at",
        "company_industry", "seniority", "company_size", "title", "source",
    })
)


class ApolloFeederContractError(ValueError):
    """Apollo-CSV verletzt den Feeder-Contract (fehlende hart-kritische / Name-Spalten)."""


def validate_header(header: list[str] | set[str]) -> dict[str, list[str]]:
    """Prueft eine CSV-Kopfzeile gegen den Feeder-Contract (NUR Header, keine Daten).

    Returns:
        dict mit ``missing_critical`` (hart-kritisch -> fail-closed), ``missing_name``
        (leer wenn mind. eine Name-Spalte da ist, sonst beide), ``missing_signal``
        (Anreicherung wie tier fehlt -> kontrollierte Degradation, KEIN Abbruch) und
        ``missing_known`` (sonstige bekannte Spalten fehlen -> Daten degradieren).
    """
    present = {col.strip() for col in header}
    has_name = bool(APOLLO_NAME_COLUMNS & present)
    optional_known = (
        APOLLO_KNOWN_COLUMNS
        - APOLLO_CRITICAL_COLUMNS
        - APOLLO_NAME_COLUMNS
        - APOLLO_SIGNAL_COLUMNS
    )
    return {
        "missing_critical": sorted(APOLLO_CRITICAL_COLUMNS - present),
        "missing_name": [] if has_name else sorted(APOLLO_NAME_COLUMNS),
        "missing_signal": sorted(APOLLO_SIGNAL_COLUMNS - present),
        "missing_known": sorted(optional_known - present),
    }


def is_feeder_healthy(header: list[str] | set[str]) -> bool:
    """True, wenn alle hart-kritischen Spalten UND mindestens eine Name-Spalte da sind.

    tier (Signal) wird hier bewusst NICHT verlangt — sein Fehlen ist Degradation, kein Defekt.
    """
    result = validate_header(header)
    return not result["missing_critical"] and not result["missing_name"]


def assert_feeder_contract(header: list[str] | set[str]) -> dict[str, list[str]]:
    """Fail-closed-Gate: wirft ApolloFeederContractError bei fehlenden hart-kritischen
    oder Name-Spalten. Gibt sonst den ``validate_header``-Report zurueck (fuer die
    Aufrufer-seitige tier-Degradations-Behandlung)."""
    report = validate_header(header)
    blockers = list(report["missing_critical"])
    if report["missing_name"]:
        blockers.append("name(%s)" % "|".join(report["missing_name"]))
    if blockers:
        raise ApolloFeederContractError(
            "Apollo-CSV verletzt den Feeder-Contract — fehlende Pflichtspalten: %s"
            % ", ".join(blockers)
        )
    return report


def find_apollo_csv(data_dir: Path | None = None) -> Path | None:
    """Neueste ``*.csv`` im gitignorierten Operativ-Datenpfad (oder None). Liest KEINE Inhalte."""
    target = data_dir if data_dir is not None else APOLLO_DATA_DIR
    if not target.is_dir():
        return None
    csv_files = sorted(target.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    return csv_files[0] if csv_files else None
