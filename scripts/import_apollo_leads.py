"""Apollo-Aggregator → HNI buyer_leads Import-Skript.

Konvertiert Apollo-CSV-Records in buyer_leads-Zeilen und persistiert sie nach
Bestehen des Quality-Gates sowie des Do-Not-Contact-/Suppression-Gates.

Aufruf:
    python scripts/import_apollo_leads.py --csv PATH [--dry-run | --execute]
                                           [--suppression-path PATH]
                                           [--db PATH]

Standard-Verhalten: --dry-run (kein Schreibzugriff ohne explizites --execute).
Owner-Freigabe + DSGVO-Clearance sind Voraussetzung für --execute.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Projektroot in sys.path, damit der CLI-Aufruf `python scripts/import_apollo_leads.py`
# das legal_osint_tracker-Package findet (ohne PYTHONPATH oder editable install).
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from feeds.apollo.contract import ApolloFeederContractError, assert_feeder_contract  # noqa: E402
from legal_osint_tracker.models.hni_profile import HNIProfile, merge_profiles  # noqa: E402
from legal_osint_tracker.suppression import SuppressionList  # noqa: E402

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Qualitäts-Gates (Owner-Entscheidung 2026-06-13 per Plan §4/§6)
# ---------------------------------------------------------------------------
MIN_QUALITY_SCORE = 5  # quality_1_10 Mindest-Schwelle
MIN_EMAIL_QUALITY = 50  # email_quality Mindest-Schwelle (0/50/100)

# ---------------------------------------------------------------------------
# Mapping-Konstanten
# ---------------------------------------------------------------------------
TIER_TO_OLF: dict[str, str] = {
    "luxury": "HOT",
    "premium": "WARM",
    "mass_premium": "POOL",
    "universal": "POOL",
}

TIER_TO_LUXURY_SCORE: dict[str, float] = {
    "luxury": 0.8,
    "premium": 0.5,
    "mass_premium": 0.3,
    "universal": 0.1,
}

# liquidity_score Sentinel für Apollo-Imports (Apollo hat keine Bilanzdaten)
APOLLO_LIQUIDITY_SCORE = 0.0

APOLLO_LIQUIDITY_JSON = json.dumps(
    {
        "source": "apollo_import",
        "note": "Kein Liquiditaetssignal — manuelle Pruefung erforderlich",
    }
)

SENIORITY_C_SUITE = "c_suite"

# ---------------------------------------------------------------------------
# Hilfsfunktionen (reine Daten-Transformationen, einzeln testbar)
# ---------------------------------------------------------------------------


def _safe_int(value: str | None, default: int = 0) -> int:
    """Parst einen String zu int; gibt default bei leerem oder ungültigem Wert zurück."""
    if not value:
        return default
    stripped = str(value).strip()
    if stripped.isdigit():
        return int(stripped)
    return default


def _file_sha256(path: Path) -> str:
    """Berechnet SHA256 einer Datei. Returns 'MISSING' bei FileNotFound."""
    if not path.exists():
        return "MISSING"
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_confidence(email_quality_str: str | None) -> float:
    """Normalisiert email_quality (0 / 50 / 100) auf 0.0–1.0."""
    try:
        return float(str(email_quality_str or "0").strip()) / 100.0
    except (ValueError, TypeError):
        return 0.0


# Personenbezogene Namen duerfen nicht im Klartext geloggt werden (DSGVO-
# Datenminimierung). firmenname ist meist ein Firmenname (kein PII), faellt aber
# auf einen Personennamen zurueck wenn company_name leer ist (build_firmenname).
# Heuristik: enthaelt der Name eine Rechtsform-Marke, ist es eine Firma und darf
# geloggt werden; sonst potenziell eine natuerliche Person -> maskieren.
_COMPANY_LEGAL_FORMS = frozenset(
    {
        "gmbh",
        "mbh",
        "ag",
        "ug",
        "kg",
        "kgaa",
        "ohg",
        "gbr",
        "se",
        "ek",
        "ev",
        "ltd",
        "inc",
    }
)
_MASK_SUFFIX = "***"


def looks_like_company(name: str) -> bool:
    """True wenn der Name eine Rechtsform-Marke traegt (z.B. GmbH, AG, UG)."""
    tokens = name.lower().replace("(", " ").replace(")", " ").split()
    normalized = {token.strip(".,") for token in tokens}
    return bool(normalized & _COMPANY_LEGAL_FORMS)


def mask_person_name(name: str) -> str:
    """Maskiert einen Personennamen fuer Logs: Initiale je Token + '***'."""
    tokens = [token for token in name.split() if token]
    if not tokens:
        return "<anonym>"
    return " ".join(token[0] + _MASK_SUFFIX for token in tokens)


def safe_log_name(record: dict[str, Any]) -> str:
    """Privacy-sichere firmenname-Form fuer Logs.

    Firmennamen mit Rechtsform werden unveraendert geloggt (keine PII);
    rechtsformlose Namen (moegliche natuerliche Personen aus dem full_name-
    Fallback) werden maskiert. Konservativ: im Zweifel wird maskiert.
    """
    name = (record.get("firmenname") or "").strip()
    if not name:
        return "Unbekannt"
    return name if looks_like_company(name) else mask_person_name(name)


def build_firmenname(row: dict[str, str]) -> str:
    """Baut Firmenname aus Apollo-Daten zusammen; Fallback auf full_name."""
    cn = (row.get("company_name") or "").strip()
    if cn:
        return cn
    fn = (row.get("full_name") or "").strip()
    return fn if fn else "Unbekannt"


def build_geschaeftsfuehrer(row: dict[str, str]) -> str | None:
    """Bevorzugt offene-Register-Name, danach Apollo-Personenname."""
    ogf = (row.get("offene_gf_name") or "").strip()
    if ogf:
        return ogf
    first = (row.get("first_name") or "").strip()
    last = (row.get("last_name") or "").strip()
    if first or last:
        return ("%s %s" % (first, last)).strip()
    full = (row.get("full_name") or "").strip()
    return full if full else None


def build_sitz(row: dict[str, str]) -> str | None:
    """Extrahiert Stadtname (letzte Komponente nach Komma) aus company_location."""
    loc = (row.get("company_location") or "").strip()
    if not loc:
        return None
    parts = loc.split(",")
    candidate = parts[-1].strip()
    return candidate[:100] if candidate else None


def row_passes_quality_gate(
    row: dict[str, str],
    min_quality: int = MIN_QUALITY_SCORE,
    min_email_quality: int = MIN_EMAIL_QUALITY,
) -> bool:
    """True wenn beide Quality-Schwellen erfüllt sind."""
    q = _safe_int(row.get("quality_1_10"))
    eq = _safe_int(row.get("email_quality"))
    return q >= min_quality and eq >= min_email_quality


def apollo_row_to_db_dict(row: dict[str, str], now_iso: str) -> dict[str, Any]:
    """Konvertiert eine Apollo-CSV-Zeile in ein buyer_leads-INSERT-Dict."""
    tier = (row.get("tier") or "").strip()
    email_quality_raw = row.get("email_quality")
    quality_raw = row.get("quality_1_10")
    email_val = (row.get("email") or "").strip() or None

    return {
        "firmenname": build_firmenname(row),
        "geschaeftsfuehrer": build_geschaeftsfuehrer(row),
        "rechtsform": None,
        "sitz": build_sitz(row),
        "registergericht": None,
        "register_nr": (row.get("offene_company_number") or "").strip() or None,
        "liquidity_score": APOLLO_LIQUIDITY_SCORE,
        "liquidity_score_json": APOLLO_LIQUIDITY_JSON,
        "quelle_url": (row.get("company_website") or "").strip() or None,
        "entdeckt_am": (row.get("collected_at") or "").strip() or now_iso,
        "zuletzt_aktualisiert": now_iso,
        "website": (row.get("company_website") or "").strip() or None,
        "telefon": (row.get("phone") or "").strip() or None,
        "email": email_val,
        "unternehmensgegenstand": (row.get("company_industry") or "").strip() or None,
        "stammkapital_eur": None,
        "ansprechpartner": (row.get("full_name") or "").strip() or None,
        "luxury_score": TIER_TO_LUXURY_SCORE.get(tier, 0.1),
        "luxury_signals": json.dumps(["apollo_tier:%s" % tier] if tier else []),
        "confidence": normalize_confidence(email_quality_raw),
        "entity_type": (
            "natuerliche_person"
            if (row.get("seniority") or "").strip() == SENIORITY_C_SUITE
            else "juristische_person"
        ),
        "insolvenz_flag": 0,
        "olf_tier": TIER_TO_OLF.get(tier),
        "ba_intent_score": 0.0,
        "role": (row.get("title") or "").strip() or None,
        "hinweis": "Apollo-Import | Branche: %s | Groesse: %s"
        % (
            row.get("company_industry", ""),
            row.get("company_size", ""),
        ),
        "entity_subtype": (row.get("seniority") or "").strip() or None,
        "data_source": "apollo_aggregator/%s" % (row.get("source") or "unknown"),
        "hni_trust_score": _safe_int(quality_raw),
        "is_natural_person": (
            1 if (row.get("seniority") or "").strip() == SENIORITY_C_SUITE else 0
        ),
        "luxury_buyer_signal": 1 if tier in ("luxury", "premium") else 0,
        "discovered_emails": json.dumps([email_val] if email_val else []),
    }


def db_dict_to_hni_profile(db_dict: dict[str, Any]) -> HNIProfile:
    """Baut ein HNIProfile aus einem apollo_row_to_db_dict-Ergebnis (für Suppression-Check)."""
    lux_sig_raw = db_dict.get("luxury_signals") or "[]"
    try:
        lux_sigs = json.loads(lux_sig_raw)
    except (json.JSONDecodeError, TypeError):
        lux_sigs = []
    et = db_dict.get("entity_type") or "juristische_person"
    if et not in ("juristische_person", "natuerliche_person"):
        et = "juristische_person"
    return HNIProfile(
        entity_type=et,  # type: ignore[arg-type]
        name=db_dict.get("firmenname") or "",
        register_nr=db_dict.get("register_nr"),
        liquidity_score=float(db_dict.get("liquidity_score") or 0.0),
        kontakt_email=db_dict.get("email"),
        kontakt_telefon=db_dict.get("telefon"),
        luxury_score=float(db_dict.get("luxury_score") or 0.0),
        luxury_signals=lux_sigs if isinstance(lux_sigs, list) else [],
        confidence=float(db_dict.get("confidence") or 0.0),
        olf_tier=db_dict.get("olf_tier"),
        company_affiliation=db_dict.get("firmenname"),
        role=db_dict.get("role"),
        hinweis=db_dict.get("hinweis"),
        entity_subtype=db_dict.get("entity_subtype"),
    )


# ---------------------------------------------------------------------------
# Dedup-Prüfung gegen bestehende Profiles via merge_profiles-Logik
# ---------------------------------------------------------------------------


def _existing_profile_for_name(
    conn: sqlite3.Connection,
    firmenname: str,
) -> dict[str, Any] | None:
    """Liest eine bestehende buyer_leads-Zeile (firmenname-Schlüssel) als dict."""
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT * FROM buyer_leads WHERE firmenname = ? LIMIT 1",
        (firmenname,),
    ).fetchone()
    if row is None:
        return None
    return dict(row)


def _merge_and_update(
    conn: sqlite3.Connection,
    existing_row: dict[str, Any],
    new_dict: dict[str, Any],
    now_iso: str,
) -> None:
    """Merged existing + new via merge_profiles und überschreibt die DB-Zeile."""
    from legal_osint_tracker.models.lead_store import _sqlite_row_to_hni

    existing_profile = _sqlite_row_to_hni(existing_row)
    new_profile = db_dict_to_hni_profile(new_dict)
    merged = merge_profiles(existing_profile, new_profile)

    conn.execute(
        """
        UPDATE buyer_leads SET
            geschaeftsfuehrer = COALESCE(?, geschaeftsfuehrer),
            telefon           = COALESCE(?, telefon),
            email             = COALESCE(?, email),
            website           = COALESCE(?, website),
            role              = COALESCE(?, role),
            hinweis           = COALESCE(?, hinweis),
            data_source       = COALESCE(?, data_source),
            hni_trust_score   = COALESCE(?, hni_trust_score),
            zuletzt_aktualisiert = ?
        WHERE firmenname = ?
        """,
        (
            new_dict.get("geschaeftsfuehrer"),
            new_dict.get("telefon"),
            new_dict.get("email"),
            new_dict.get("website"),
            new_dict.get("role"),
            new_dict.get("hinweis"),
            new_dict.get("data_source"),
            new_dict.get("hni_trust_score"),
            now_iso,
            existing_row["firmenname"],
        ),
    )
    logger.info(
        "Merge: firmenname=%s olf_tier=%s -> %s",
        safe_log_name(existing_row),
        existing_profile.olf_tier,
        merged.olf_tier,
    )


# ---------------------------------------------------------------------------
# Haupt-Import-Funktion
# ---------------------------------------------------------------------------


def run_import(
    csv_path: Path,
    db_path: Path,
    suppression_path: Path | None = None,
    dry_run: bool = True,
    min_quality: int = MIN_QUALITY_SCORE,
    min_email_quality: int = MIN_EMAIL_QUALITY,
    backup_path: Path | None = None,
    plan_path: Path | None = None,
    execute_prod: bool = False,
    i_understand: bool = False,
) -> dict[str, Any]:
    """Führt den Apollo-Import durch.

    Args:
        csv_path: Pfad zur Apollo-CSV (UTF-8-BOM oder UTF-8).
        db_path: Pfad zur buyer_leads.db.
        suppression_path: Pfad zur suppression_list.json; None = Default.
        dry_run: True = nur zählen, kein Schreibzugriff (Standard).
        min_quality: Mindest-quality_1_10 (default: MIN_QUALITY_SCORE=5).
        min_email_quality: Mindest-email_quality (default: MIN_EMAIL_QUALITY=50).
        backup_path: Pflicht bei execute_prod; Ziel für DB-Backup.
        plan_path: Pflicht bei execute_prod; JSON mit rows_to_import + db_sha256.
        execute_prod: True = SCHREIBT in target_db (Triple-Safety-Rail erforderlich).
        i_understand: Pflicht bei execute_prod; explizite Owner-Bestaetigung.

    Returns:
        Dict mit Zählern: total, filtered_out, suppressed, inserted, merged, dry_run.

    Raises:
        ValueError: bei fehlenden Safety-Flags (execute_prod ohne backup/plan/i_understand)
                    oder verletzten Hash-Guards.
        FileNotFoundError: wenn backup_path oder plan_path nicht existieren.
    """
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. CSV laden
    with open(csv_path, encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        header = list(reader.fieldnames or [])
        rows: list[dict[str, str]] = list(reader)
    logger.info("Apollo CSV geladen: %d Records aus %s", len(rows), csv_path.name)

    # 1b. Pre-Import-Gate: Header gegen den Feeder-Contract pruefen.
    #     Fail-closed bei fehlenden hart-kritischen / Name-Spalten (ApolloFeederContractError);
    #     tier-Absenz wird unten kontrolliert degradiert (KEIN stiller Qualitaetsverlust).
    contract_report = assert_feeder_contract(header)
    if contract_report["missing_signal"]:
        logger.warning(
            "Apollo-CSV ohne Signal-Spalte(n) %s — kein Luxus-/OLF-Signal; Leads erhalten "
            "konservativen Default (luxury_score=0.1, olf_tier=None, luxury_buyer_signal=0). "
            "KEIN Tier abgeleitet (waere erfundenes Signal).",
            ", ".join(contract_report["missing_signal"]),
        )

    # 2. Quality-Gate
    passing = [r for r in rows if row_passes_quality_gate(r, min_quality, min_email_quality)]
    filtered_out = len(rows) - len(passing)
    logger.info(
        "Quality-Gate (quality>=%d, email_quality>=%d): %d von %d bestanden",
        min_quality,
        min_email_quality,
        len(passing),
        len(rows),
    )

    # 3. Suppression-Gate — lädt die Liste EINMAL, schlägt fehl-closed bei
    #    kaputter Datei (SuppressionLoadError wird nach oben propagiert).
    suppression = SuppressionList.load(suppression_path)
    logger.info("Suppression-Liste geladen: %d Eintraege", len(suppression))

    # 4. Konvertieren + Suppression pro Record prüfen
    approved: list[dict[str, Any]] = []
    suppressed_count = 0
    tier_missing = 0  # genehmigte Leads ohne tier -> kontrollierte Degradation (sichtbar)
    for raw_row in passing:
        db_dict = apollo_row_to_db_dict(raw_row, now_iso)
        # Suppression via is_suppressed_row — exakt dieselbe Methode wie
        # batch_upsert_hni_to_sheet und _sync_kuzu_leads_into_worksheet
        if suppression.is_suppressed_row(db_dict):
            suppressed_count += 1
            logger.info(
                "Suppression-Gate: firmenname=%s — uebersprungen",
                safe_log_name(db_dict),
            )
            continue
        if not (raw_row.get("tier") or "").strip():
            tier_missing += 1
        approved.append(db_dict)

    logger.info(
        "Nach Suppression-Gate: %d genehmigt, %d unterdrueckt",
        len(approved),
        suppressed_count,
    )

    if dry_run:
        logger.info(
            "DRY-RUN — kein Schreibzugriff. %d Records wuerden importiert "
            "(%d davon OHNE tier -> kein Luxus-Signal).",
            len(approved),
            tier_missing,
        )
        for i, d in enumerate(approved[:3]):
            logger.info("Sample %d: firmenname=%s", i + 1, safe_log_name(d))
        return {
            "input_file": csv_path.name,
            "total": len(rows),
            "filtered_out": filtered_out,
            "suppressed": suppressed_count,
            "would_import": len(approved),
            "inserted": 0,
            "merged": 0,
            "tier_missing": tier_missing,
            "degraded_count": tier_missing,
            "missing_signal_columns": contract_report["missing_signal"],
            "write_mode": "dry_run",
            "dry_run": 1,
        }

    # =====================================================================
    # EXECUTE-PROD Triple-Safety-Rail (Wave 34)
    # Hard Guards VOR jedem DB-Write auf DEFAULT_DB:
    #   1. --i-understand-this-mutates-db Flag MUSS gesetzt sein
    #   2. --backup-path MUSS gesetzt sein + parent existieren
    #   3. --plan MUSS existieren + JSON-Valid + db_sha256 muss zu target_db passen
    #   4. target_db SHA256 PRE wird dokumentiert; backup wird via shutil.copy2 erzeugt
    #   5. POST-Write: bei n_written>0 muss target_sha256_post != pre (sonst Bug)
    #   6. POST-Write: bei n_written==0 muss target_sha256_post == pre (Idempotenz)
    # =====================================================================
    if execute_prod:
        if not i_understand:
            raise ValueError(
                "Safety-Guard: --execute-prod erfordert --i-understand-this-mutates-db"
            )
        if backup_path is None:
            raise ValueError("Safety-Guard: --execute-prod erfordert --backup-path <pfad>")
        if plan_path is None:
            raise ValueError("Safety-Guard: --execute-prod erfordert --plan <json>")
        if not plan_path.exists():
            raise FileNotFoundError(f"Plan-File fehlt: {plan_path}")
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        if backup_path.exists():
            raise FileExistsError(f"Safety-Guard: backup_path existiert bereits: {backup_path}")

    # Plan validieren
    plan: dict[str, Any] = {}
    if execute_prod and plan_path is not None:
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise ValueError(f"Plan-File ungueltig: {exc}") from exc
        for required_key in ("schema_version", "db_sha256", "rows_to_import"):
            if required_key not in plan:
                raise ValueError(f"Safety-Guard: Plan-File fehlt Pflichtfeld: {required_key}")
        try:
            plan_rows_to_import = int(plan["rows_to_import"])
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Safety-Guard: plan.rows_to_import muss int sein: {exc}") from exc

    target_sha_pre: str = ""
    backup_sha: str = ""
    if execute_prod and backup_path is not None:
        target_sha_pre = _file_sha256(db_path)
        if not target_sha_pre or target_sha_pre == "MISSING":
            raise FileNotFoundError(f"target_db fehlt: {db_path}")
        # Plan-SHA muss zur aktuellen DB passen
        if plan and str(plan.get("db_sha256") or "") != target_sha_pre:
            plan_sha = str(plan.get("db_sha256") or "")
            raise ValueError(
                f"Safety-Guard: plan.db_sha256 weicht von target_db ab: "
                f"plan={plan_sha[:16]} actual={target_sha_pre[:16]}"
            )
        # Backup erzeugen
        shutil.copy2(db_path, backup_path)
        backup_sha = _file_sha256(backup_path)
        if backup_sha != target_sha_pre:
            raise OSError(
                f"Safety-Guard: Backup-Hash weicht von Pre-Hash ab: "
                f"backup={backup_sha[:16]} pre={target_sha_pre[:16]}"
            )
        logger.warning(
            "EXECUTE-PROD: backup=%s sha256=%s",
            backup_path,
            backup_sha[:16],
        )

    # 5. DB-Schreibzugriff — nur bei --execute / --execute-prod
    inserted = 0
    merged = 0
    skipped_idempotent = 0
    with sqlite3.connect(db_path) as conn:
        for db_dict in approved:
            firmenname = db_dict["firmenname"]
            existing = _existing_profile_for_name(conn, firmenname)
            if existing is not None:
                # Idempotenz: skip wenn bereits apollo_aggregator-source
                existing_src = (existing.get("data_source") or "").strip()
                if execute_prod and existing_src.startswith("apollo_aggregator/"):
                    skipped_idempotent += 1
                    logger.info(
                        "Idempotent-Skip: %s bereits apollo_aggregator-source",
                        safe_log_name(db_dict),
                    )
                    continue
                _merge_and_update(conn, existing, db_dict, now_iso)
                merged += 1
                logger.info("Merge: %s", safe_log_name(db_dict))
            else:
                cols = ", ".join(db_dict.keys())
                placeholders = ", ".join("?" for _ in db_dict)
                conn.execute(
                    "INSERT INTO buyer_leads (%s) VALUES (%s)" % (cols, placeholders),
                    list(db_dict.values()),
                )
                inserted += 1
                logger.info("Insert: %s", safe_log_name(db_dict))
        conn.commit()

    n_written = inserted + merged
    logger.info(
        "Import abgeschlossen: %d eingefuegt, %d gemergt, %d idempotent-geskippt, "
        "%d unterdrueckt, %d herausgefiltert",
        inserted,
        merged,
        skipped_idempotent,
        suppressed_count,
        filtered_out,
    )

    result: dict[str, Any] = {
        "input_file": csv_path.name,
        "total": len(rows),
        "filtered_out": filtered_out,
        "suppressed": suppressed_count,
        "would_import": n_written,
        "inserted": inserted,
        "merged": merged,
        "skipped_idempotent": skipped_idempotent,
        "tier_missing": tier_missing,
        "degraded_count": tier_missing,
        "missing_signal_columns": contract_report["missing_signal"],
        "write_mode": "execute_prod" if execute_prod else "execute",
        "dry_run": 0,
    }

    # Hash-Invariant fuer execute_prod: backup != post wenn n_written>0
    if execute_prod and backup_path is not None:
        target_sha_post = _file_sha256(db_path)
        if n_written > 0 and target_sha_post == target_sha_pre:
            raise OSError(
                f"Safety-Guard FAIL: target_sha_pre == post trotz n_written={n_written}. "
                f"DB vermutlich unveraendert. Manuell pruefen."
            )
        if n_written == 0 and target_sha_post != target_sha_pre:
            raise OSError(
                f"Safety-Guard FAIL: target_sha_pre != post trotz n_written=0. "
                f"unerwartete Mutation ohne Write. Backup einspielen."
            )
        result["backup_path"] = str(backup_path)
        result["backup_sha256"] = backup_sha
        result["target_sha256_pre"] = target_sha_pre
        result["target_sha256_post"] = target_sha_post
        result["target_sha256_delta"] = (
            "changed" if target_sha_post != target_sha_pre else "unchanged"
        )
        result["plan_verified"] = True
    return result


# ---------------------------------------------------------------------------
# CLI-Entry-Point
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Apollo-Aggregator → HNI buyer_leads Import (dry-run by default)",
    )
    parser.add_argument(
        "--csv",
        required=True,
        type=Path,
        help="Pfad zur Apollo-CSV-Datei (UTF-8 oder UTF-8-BOM)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Pfad zur buyer_leads.db (Standard: Projekt-DB via config_loader)",
    )
    parser.add_argument(
        "--suppression-path",
        type=Path,
        default=None,
        help="Pfad zur suppression_list.json (Standard: data/suppression_list.json)",
    )

    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Nur Zählen, kein Schreibzugriff (Standard)",
    )
    mode_group.add_argument(
        "--execute",
        action="store_true",
        default=False,
        help="[DEPRECATED Wave 34] Echter Import auf angegebene --db. "
        "Bitte --execute-prod + --i-understand + --backup-path + --plan nutzen.",
    )
    mode_group.add_argument(
        "--execute-prod",
        action="store_true",
        default=False,
        help="PROD-Import auf --db (Triple-Safety-Rail: erfordert "
        "--i-understand-this-mutates-db + --backup-path + --plan).",
    )

    parser.add_argument(
        "--i-understand-this-mutates-db",
        action="store_true",
        default=False,
        help="Owner-Bestaetigung fuer --execute-prod (PFLICHT).",
    )
    parser.add_argument(
        "--backup-path",
        type=Path,
        default=None,
        help="Backup-Ziel fuer --execute-prod (PFLICHT, parent wird mkdir -p).",
    )
    parser.add_argument(
        "--plan",
        type=Path,
        default=None,
        help="Plan-JSON fuer --execute-prod (PFLICHT, Felder: schema_version, db_sha256, rows_to_import).",
    )

    parser.add_argument(
        "--min-quality",
        type=int,
        default=MIN_QUALITY_SCORE,
        help="Mindest-quality_1_10 (Standard: %d)" % MIN_QUALITY_SCORE,
    )
    parser.add_argument(
        "--min-email-quality",
        type=int,
        default=MIN_EMAIL_QUALITY,
        help="Mindest-email_quality (Standard: %d)" % MIN_EMAIL_QUALITY,
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Summary-JSON-Output (default: scripts/artifacts/import_apollo_leads_summary.json).",
    )
    parser.add_argument(
        "--no-stdout",
        action="store_true",
        help="Kein stdout-Output (nur JSON-File).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = _build_parser()
    args = parser.parse_args(argv)

    # Deprecation-Hinweis fuer --execute (Wave 34)
    if args.execute:
        logger.warning(
            "DEPRECATED: --execute ohne Triple-Safety-Rail. "
            "Bitte --execute-prod + --i-understand-this-mutates-db + "
            "--backup-path + --plan nutzen."
        )

    # Modus-Resolution: dry-run > execute-prod > execute
    if args.execute_prod:
        dry_run = False
    elif args.execute:
        dry_run = False
    else:
        dry_run = True

    # DB-Pfad auflösen
    db_path: Path
    if args.db is not None:
        db_path = args.db
    else:
        from legal_osint_tracker.config.config_loader import get_buyer_leads_db_path

        db_path = get_buyer_leads_db_path()

    if not args.csv.exists():
        logger.error("CSV nicht gefunden: %s", args.csv)
        return 1

    if dry_run:
        logger.info("Modus: DRY-RUN (kein Schreibzugriff)")
    else:
        logger.warning(
            "Modus: %s — echter Import in %s",
            "EXECUTE-PROD" if args.execute_prod else "EXECUTE",
            db_path,
        )

    try:
        result = run_import(
            csv_path=args.csv,
            db_path=db_path,
            suppression_path=args.suppression_path,
            dry_run=dry_run,
            min_quality=args.min_quality,
            min_email_quality=args.min_email_quality,
            backup_path=args.backup_path,
            plan_path=args.plan,
            execute_prod=args.execute_prod,
            i_understand=args.i_understand_this_mutates_db,
        )
    except ApolloFeederContractError as exc:
        logger.error("Feeder-Contract verletzt — Import abgebrochen (fail-closed): %s", exc)
        return 2
    except (ValueError, FileNotFoundError, FileExistsError, OSError) as exc:
        logger.error("Safety-Guard: %s", exc)
        return 2
    except Exception as exc:
        logger.error("Import fehlgeschlagen: %s", exc)
        raise

    # Summary-JSON-Output (default: scripts/artifacts/import_apollo_leads_summary.json)
    if args.out is None:
        _project_root = Path(__file__).resolve().parents[1]
        out_path = _project_root / "scripts" / "artifacts" / "import_apollo_leads_summary.json"
    else:
        out_path = args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    if not args.no_stdout:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
