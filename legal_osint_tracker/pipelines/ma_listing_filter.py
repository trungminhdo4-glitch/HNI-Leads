"""Filter und Sortierung für nexxt-change-M&A-Listings (Luxus-/Immobilien-Fokus)."""
from __future__ import annotations

import re
from datetime import date

from legal_osint_tracker.models.entities import MAListingRecord


LUXURY_NACHFOLGE_BRANCHES = (
    "Immobilien",
    "Grundstück",
    "Wohnungswesen",
    "Holding",
    "Vermögensverwaltung",
    "Vermoegensverwaltung",
    "Gastgewerbe",
    "Beherbergung",
)

NEXXT_MIN_PRICE_EUR = 500_000.0
HIGH_BUDGET_EUR = 2_000_000.0

# OLF-Whitelist: Teilstrings in `branche` (lowercase-Logik in Filter).
LUXURY_RELEVANT_BRANCHES = frozenset(
    {
        "grundstück",
        "wohnungswesen",
        "immobilien",
        "holding",
        "vermögensverwaltung",
        "vermoegensverwaltung",
        "finanzdienstleistung",
        "finanzdienstleistungen",
        "kapitalanlage",
        "beteiligung",
        "beteiligungsgesellschaft",
        "investment",
        "private equity",
        "family office",
    }
)

IRRELEVANT_TITLE_KEYWORDS = [
    "friseur",
    "friseursalon",
    "kosmetik",
    "nagelstudio",
    "imbiss",
    "döner",
    "doener",
    "bäckerei",
    "baeckerei",
    "kiosk",
    "dental",
    "zahntechnik",
    "praxis",
    "reinigung",
    "wäscherei",
    "waescherei",
]


def _branche_matches_luxury_nachfolge(branche: str) -> bool:
    b = (branche or "").strip().lower()
    if not b:
        return False
    return any(needle.lower() in b for needle in LUXURY_NACHFOLGE_BRANCHES)


def _branche_is_olf_luxury_relevant(branche: str) -> bool:
    b = (branche or "").strip().lower()
    if not b:
        return False
    return any(lux in b for lux in LUXURY_RELEVANT_BRANCHES) or any(
        needle.lower() in b for needle in LUXURY_NACHFOLGE_BRANCHES
    )


def nexxt_listing_passes_filter(rec: MAListingRecord) -> bool:
    """
    Nexxt-Listings: OLF-Filter (Titel, Preis, Luxus-Relevanz der Branche).
    """
    q = (rec.quelle_url or "").lower()
    if "nexxt-change" not in q and "nexxt_change" not in q:
        return True

    titel_lower = (rec.titel or "").lower()
    if any(kw in titel_lower for kw in IRRELEVANT_TITLE_KEYWORDS):
        return False

    kmin = rec.kaufpreis_min
    kmax = rec.kaufpreis_max
    kmin_f = float(kmin) if kmin is not None else None
    kmax_f = float(kmax) if kmax is not None else None

    if kmin is not None and kmin_f is not None and kmin_f < NEXXT_MIN_PRICE_EUR:
        if kmax is None or (kmax_f is not None and kmax_f < NEXXT_MIN_PRICE_EUR):
            return False

    high_price = (kmin_f is not None and kmin_f >= HIGH_BUDGET_EUR) or (
        kmax_f is not None and kmax_f >= HIGH_BUDGET_EUR
    )
    branche_lower = (rec.branche or "").lower().strip()
    if branche_lower and not _branche_is_olf_luxury_relevant(rec.branche):
        if not high_price:
            return False

    if kmin_f is not None and kmin_f >= NEXXT_MIN_PRICE_EUR:
        return True
    if kmax_f is not None and kmax_f >= NEXXT_MIN_PRICE_EUR:
        return True
    if rec.listing_typ == "Nachfolge" and _branche_matches_luxury_nachfolge(rec.branche):
        return True
    return False


def nexxt_listing_sort_key(rec: MAListingRecord) -> tuple:
    """Höherer Investor-/Preis-Fokus zuerst (Tuple-Sortierung aufsteigend → negierte Priorität)."""
    t = (rec.titel or "").lower()
    tier = 0
    if "investor" in t and ("mio" in t or "million" in t or "mn" in t):
        tier = 3
    if re.search(r"\b5\b\s*[-–]\s*\b200\b", t) and "mio" in t:
        tier = 5
    if re.search(r"\b5\b.*\b200\b.*mio", t):
        tier = max(tier, 4)
    price = max(float(rec.kaufpreis_min or 0), float(rec.kaufpreis_max or 0))
    return (-tier, -price, rec.titel or "")


def _row_dict_to_ma_record(row: dict) -> MAListingRecord:
    lt = str(row.get("listing_typ") or "Verkauf").strip()
    if lt not in ("Verkauf", "Nachfolge"):
        lt = "Verkauf"
    return MAListingRecord(
        titel=str(row.get("titel") or ""),
        branche=str(row.get("branche") or ""),
        standort=str(row.get("standort") or "Berlin"),
        kaufpreis_min=row.get("kaufpreis_min"),
        kaufpreis_max=row.get("kaufpreis_max"),
        umsatz=None,
        mitarbeiter=None,
        listing_typ=lt,  # type: ignore[arg-type]
        quelle_url=str(row.get("quelle_url") or ""),
        erfasst_am=date.today(),
    )


def ma_kuzu_row_passes_sheet_filter(row: dict) -> bool:
    """Sheet-Sync: alte DB-Zeilen ohne erneuten Crawl ausblenden (nexxt-Regeln)."""
    q = str(row.get("quelle_url") or "").lower()
    if "nexxt-change" not in q:
        return True
    return nexxt_listing_passes_filter(_row_dict_to_ma_record(row))


def ma_kuzu_row_sheet_sort_key(row: dict) -> tuple:
    """Nexxt-Einträge oben (Investor/Preis), übrige M&A danach."""
    q = str(row.get("quelle_url") or "").lower()
    if "nexxt-change" not in q:
        return (1, 0, 0, str(row.get("titel") or ""))
    t0, t1, tit = nexxt_listing_sort_key(_row_dict_to_ma_record(row))
    return (0, t0, t1, tit)
