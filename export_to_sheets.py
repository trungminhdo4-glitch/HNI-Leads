"""
Google Sheets Export — Chad Edition.
Retry, Batch-Upsert, Auto-Create, Correlation-ID. Kein None-Telefon mehr.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import gspread
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from legal_osint_tracker.config.config_loader import (
    get_buyer_leads_db_path,
    get_settings,
    get_spreadsheet_id,
)
from legal_osint_tracker.integrations.google_sheets import get_sheets_client
from legal_osint_tracker.integrations.sheet_rate_limiter import (
    default_sheet_rate_limiter,
)
from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.models.lead_store import (
    SqliteLeadStore,
    _sqlite_row_to_hni,
    get_lead_store,
)
from legal_osint_tracker.pipelines.hinweis_generator import (
    HinweisGenerator,
    primary_source_url,
)
from legal_osint_tracker.pipelines.olf_classifier import OLFTier
from legal_osint_tracker.pipelines.olf_export import OLFExporter
from legal_osint_tracker.suppression import SuppressionList

logger = logging.getLogger(__name__)

CREDENTIALS_FILE = Path("credentials.json")

# ---------------------------------------------------------------------------
# Chad Sheet-Spalten: Von blossem Auge lesbar. Keine versteckten Spalten.
# ---------------------------------------------------------------------------
CHAD_HEADERS: list[str] = [
    "HNI_NAME",
    "COMPANY",
    "LIQUIDITY_SCORE",
    "LUXURY_SCORE",
    "CONFIDENCE",
    "TEL",
    "EMAIL",
    "SOURCE_URL",
    "LAST_SEEN",
    "HINWEIS",
    "TYP",
    "IS_NATURAL_PERSON",
    "ASSET_HOLDING",
    "LUXURY_BUYER",
    "RISK_SCORE",
    "TRUST_SCORE",
    "DISCOVERED_EMAILS",
    "DOCUMENT_AUTHORS",
    "Beleg-IDs",
    "Score-Komponenten",
    "Discovery-Keywords",
]

# Kompatibilitaets-HEADERS (alte Export-API)
LEGACY_HEADERS: list[str] = [
    "Firmenname",
    "Geschaeftsfuehrer",
    "Rechtsform",
    "Sitz",
    "Registernummer",
    "Liquiditaets-Score",
    "Kapitalerhoehung",
    "Gesellschafterwechsel",
    "Meldungen 12M",
    "HR-Link",
    "Entdeckt am",
    "Telefon",
    "Status",
    "Notizen",
    "Letzte Aktivitaet",
    "Zuletzt aktualisiert",
    "E-Mail",
    "Stammkapital (EUR)",
]

# Google Sheets Rate-Limit: 60 req/min → 1 req/sec Minimum
_BATCH_DELAY_SECONDS: float = 1.2
_RETRY_MAX_ATTEMPTS: int = 5
_RETRY_MIN_WAIT: int = 2
_RETRY_MAX_WAIT: int = 30


# ---------------------------------------------------------------------------
# Transient-Fehler-Marker fuer tenacity Retry
# ---------------------------------------------------------------------------
class _SheetTransientError(Exception):
    """Rate-Limit, Timeout, temporaerer API-Fehler — retryable."""


def _is_transient_sheet_error(exc: BaseException) -> bool:
    if isinstance(exc, gspread.exceptions.APIError):
        code = getattr(exc, "code", 0)
        if code in (429, 500, 502, 503, 504):
            return True
        msg = str(exc).lower()
        if any(kw in msg for kw in ("rate", "quota", "timeout", "unavailable", "backend")):
            return True
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    return False


def _wrap_sheet_call(fn):
    """Decorator: wandelt Sheet-Transient-Fehler in _SheetTransientError fuer tenacity."""

    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            if _is_transient_sheet_error(e):
                raise _SheetTransientError(str(e)) from e
            raise

    return wrapper


# ---------------------------------------------------------------------------
# Retry-dekorierte Sheet-Operationen
# ---------------------------------------------------------------------------
@retry(
    retry=retry_if_exception_type(_SheetTransientError),
    stop=stop_after_attempt(_RETRY_MAX_ATTEMPTS),
    wait=wait_exponential(multiplier=1, min=_RETRY_MIN_WAIT, max=_RETRY_MAX_WAIT),
    reraise=True,
)
def _retry_update(ws: gspread.Worksheet, range_str: str, values: list[list[Any]]) -> None:
    default_sheet_rate_limiter.wait_if_needed()
    _wrap_sheet_call(ws.update)(
        values=values, range_name=range_str, value_input_option="USER_ENTERED"
    )


@retry(
    retry=retry_if_exception_type(_SheetTransientError),
    stop=stop_after_attempt(_RETRY_MAX_ATTEMPTS),
    wait=wait_exponential(multiplier=1, min=_RETRY_MIN_WAIT, max=_RETRY_MAX_WAIT),
    reraise=True,
)
def _retry_append_rows(ws: gspread.Worksheet, rows: list[list[Any]]) -> None:
    default_sheet_rate_limiter.wait_if_needed()
    _wrap_sheet_call(ws.append_rows)(values=rows, value_input_option="USER_ENTERED")


@retry(
    retry=retry_if_exception_type(_SheetTransientError),
    stop=stop_after_attempt(_RETRY_MAX_ATTEMPTS),
    wait=wait_exponential(multiplier=1, min=_RETRY_MIN_WAIT, max=_RETRY_MAX_WAIT),
    reraise=True,
)
def _retry_get_all_values(ws: gspread.Worksheet) -> list[list[str]]:
    default_sheet_rate_limiter.wait_if_needed()
    return _wrap_sheet_call(ws.get_all_values)() or []


@retry(
    retry=retry_if_exception_type(_SheetTransientError),
    stop=stop_after_attempt(_RETRY_MAX_ATTEMPTS),
    wait=wait_exponential(multiplier=1, min=_RETRY_MIN_WAIT, max=_RETRY_MAX_WAIT),
    reraise=True,
)
def _retry_open_by_key(gc: gspread.Client, key: str) -> gspread.Spreadsheet:
    default_sheet_rate_limiter.wait_if_needed()
    return _wrap_sheet_call(gc.open_by_key)(key)


@retry(
    retry=retry_if_exception_type(_SheetTransientError),
    stop=stop_after_attempt(_RETRY_MAX_ATTEMPTS),
    wait=wait_exponential(multiplier=1, min=_RETRY_MIN_WAIT, max=_RETRY_MAX_WAIT),
    reraise=True,
)
def _retry_add_worksheet(
    sh: gspread.Spreadsheet, title: str, rows: int, cols: int
) -> gspread.Worksheet:
    default_sheet_rate_limiter.wait_if_needed()
    return _wrap_sheet_call(sh.add_worksheet)(title=title, rows=rows, cols=cols)


# ---------------------------------------------------------------------------
# HNIProfile → Sheet-Row
# ---------------------------------------------------------------------------
def _hni_to_chad_row(
    p: HNIProfile,
    correlation_id: str = "",
    *,
    is_natural_person: int = 0,
    asset_holding: int = 0,
    luxury_buyer: int = 0,
    trust_score: int = 0,
    discovered_emails: str = "",
    document_authors: str = "",
) -> list[Any]:
    """Konvertiert ein HNIProfile in eine Chad-Sheet-Zeile."""
    _ = correlation_id
    gen = HinweisGenerator()
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    return [
        p.name or "NO_DATA",
        p.company_affiliation or p.name or "NO_DATA",
        round(float(p.liquidity_score), 4),
        round(float(p.luxury_score), 4),
        round(float(p.confidence), 4),
        p.kontakt_telefon or "",
        p.kontakt_email or "",
        primary_source_url(p),
        p.created_at.isoformat() if p.created_at else now_iso,
        (p.hinweis or "").strip() or gen.generate(p) or "",
        HinweisGenerator.get_typ(p),
        is_natural_person,
        asset_holding,
        luxury_buyer,
        round(float(p.risk_score), 2),
        trust_score,
        discovered_emails,
        document_authors,
        "; ".join(p.evidence_ids),
        "; ".join(f"{k}={v:.2f}" for k, v in sorted(p.score_components.items())),
        "; ".join(p.discovery_keywords),
    ]


def _sqlite_row_to_chad_row(row: dict[str, Any]) -> list[Any]:
    """SQLite buyer_leads-Zeile → Chad-Sheet-Zeile."""
    p = _sqlite_row_to_hni(row)
    return _hni_to_chad_row(
        p,
        is_natural_person=int(row.get("is_natural_person") or 0),
        asset_holding=int(row.get("asset_holding_company") or 0),
        luxury_buyer=int(row.get("luxury_buyer_signal") or 0),
        trust_score=int(row.get("hni_trust_score") or 0),
        discovered_emails=str(row.get("discovered_emails") or ""),
        document_authors=str(row.get("document_authors") or ""),
    )


def _match_key_from_chad(row: list[Any]) -> str:
    """Schluessel: NAME|COMPANY (case-insensitive, stripped)."""
    name = str(row[0] or "").strip().lower()
    company = str(row[1] or "").strip().lower()
    return f"{name}|{company}"


def _col_letter(n: int) -> str:
    """1-basierter Spaltenindex -> A1-Notation (1=A ... 20=T, 27=AA)."""
    if n < 1:
        raise ValueError(f"Ungueltiger Spaltenindex: {n}")
    letters = ""
    while n:
        n, rest = divmod(n - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


# ---------------------------------------------------------------------------
# Sheet-Auto-Create / Ensure
# ---------------------------------------------------------------------------
def ensure_chad_sheet(
    spreadsheet_id: str | None = None,
    sheet_title: str = "HNI_Leads",
    *,
    correlation_id: str | None = None,
) -> gspread.Worksheet:
    """
    Stellt sicher, dass das Chad-Sheet existiert und Headers in Zeile 1 hat.
    Gibt das Worksheet zurueck.
    """
    cid = correlation_id or str(uuid.uuid4())
    sid = (spreadsheet_id or "").strip() or get_spreadsheet_id()
    if not sid:
        raise ValueError(
            f"[{cid}] Keine Spreadsheet-ID konfiguriert (GOOGLE_SHEETS_SPREADSHEET_ID / google_sheets.spreadsheet_id)."
        )

    gc = get_sheets_client()
    sh = _retry_open_by_key(gc, str(sid))

    try:
        ws = sh.worksheet(sheet_title)
        existing = _retry_get_all_values(ws)
        first_row = existing[0] if existing else []
        if [str(x) for x in first_row] != CHAD_HEADERS:
            _retry_update(ws, "A1", [CHAD_HEADERS])
        logger.info("[%s] Sheet '%s' existiert bereits.", cid, sheet_title)
        return ws
    except gspread.exceptions.WorksheetNotFound:
        ws = _retry_add_worksheet(sh, title=sheet_title, rows=3000, cols=len(CHAD_HEADERS) + 2)
        _retry_update(ws, "A1", [CHAD_HEADERS])
        logger.info(
            "[%s] Sheet '%s' neu erstellt mit %d Headers.",
            cid,
            sheet_title,
            len(CHAD_HEADERS),
        )
        return ws


# ---------------------------------------------------------------------------
# Schema-Validierung für Chad Headers
# ---------------------------------------------------------------------------
def _build_col_index_map(headers: list[str]) -> dict[str, int]:
    """Baut Mapping header_name → 1-basierter Spaltenindex."""
    return {h.strip().lower(): idx + 1 for idx, h in enumerate(headers)}


def verify_or_rebuild_headers(ws: gspread.Worksheet, expected: list[str]) -> dict[str, int]:
    """
    Prueft Spalte 1 auf die erwarteten Headers.
    Wenn mismatch: ueberschreibt Zeile 1 mit ``expected``.
    Gibt ein col_index_map zurueck (header_name → 1-basierter Spaltenindex).
    """
    existing = _retry_get_all_values(ws)
    first_row = existing[0] if existing else []
    if [str(x) for x in first_row] != expected:
        logger.warning(
            "Sheet-Headers abweichend — rebuild. Alt=%s Neu=%s",
            first_row[:5],
            expected[:5],
        )
        _retry_update(ws, "A1", [expected])
    return _build_col_index_map(expected)


# ---------------------------------------------------------------------------
# Key-basierte Zeilensuche
# ---------------------------------------------------------------------------
def _find_row_by_key(existing_rows: list[list[str]], key: str) -> int | None:
    """
    Sucht nach ``key`` in den Spalten HNI_NAME (A) und COMPANY (B).
    Gibt den 1-basierten Zeilenindex zurueck oder None.
    """
    for idx, row in enumerate(existing_rows):
        row_key = _match_key_from_chad(row)
        if row_key == key:
            return idx + 1
    return None


# ---------------------------------------------------------------------------
# Batch Upsert: UPDATE existierende Zeilen + INSERT neue
# ---------------------------------------------------------------------------
def batch_upsert_hni_to_sheet(
    profiles: list[HNIProfile],
    *,
    spreadsheet_id: str | None = None,
    sheet_title: str = "HNI_Leads",
    correlation_id: str | None = None,
) -> dict[str, int]:
    """
    Echtes UPSERT: Existierende HNIs werden UPDATED (ganze Zeile ueberschrieben),
    neue HNIs werden APPENDED. Keine Duplikate.
    Returns: {updated, added, skipped, total}
    """
    cid = correlation_id or str(uuid.uuid4())

    # Do-Not-Contact-Gate VOR jedem Sheet-I/O (DSGVO Art. 21; fail-closed bei kaputter Liste)
    profiles, suppressed_count = SuppressionList.load().filter_profiles(list(profiles))

    if not profiles:
        logger.info("[%s] batch_upsert: 0 Profile — nichts zu tun.", cid)
        return {
            "updated": 0,
            "added": 0,
            "skipped": 0,
            "suppressed": suppressed_count,
            "total": 0,
        }

    ws = ensure_chad_sheet(spreadsheet_id, sheet_title, correlation_id=cid)
    col_map = verify_or_rebuild_headers(ws, CHAD_HEADERS)
    _ = col_map

    existing = _retry_get_all_values(ws)
    data_rows = existing[1:] if len(existing) > 1 else []

    key_to_row: dict[str, int] = {}
    seen_keys: set[str] = set()
    for idx, row in enumerate(data_rows):
        key = _match_key_from_chad(row)
        if key:
            key_to_row[key] = idx + 2
            seen_keys.add(key)

    to_update: list[tuple[int, list[Any]]] = []
    to_append: list[list[Any]] = []
    updated = 0
    added = 0

    for p in profiles:
        row = _hni_to_chad_row(p, correlation_id=cid)
        key = _match_key_from_chad(row)
        if key in key_to_row:
            row_idx = key_to_row[key]
            to_update.append((row_idx, row))
            updated += 1
        elif key not in seen_keys:
            to_append.append(row)
            seen_keys.add(key)
            added += 1

    for row_idx, row_data in to_update:
        range_str = f"A{row_idx}:{_col_letter(len(CHAD_HEADERS))}{row_idx}"
        _retry_update(ws, range_str, [row_data])

    if to_append:
        _retry_append_rows(ws, to_append)

    if to_update or to_append:
        time.sleep(_BATCH_DELAY_SECONDS)

    logger.info(
        "[%s] batch_upsert: %d gesamt, %d updated, %d neu, %d skippt, %d suppressed.",
        cid,
        len(profiles),
        updated,
        added,
        0,
        suppressed_count,
    )
    return {
        "updated": updated,
        "added": added,
        "skipped": 0,
        "suppressed": suppressed_count,
        "total": len(profiles),
    }


def upsert_single_hni(
    profile: HNIProfile,
    *,
    spreadsheet_id: str | None = None,
    sheet_title: str = "HNI_Leads",
    correlation_id: str | None = None,
) -> bool:
    """
    Schreibt EIN HNI-Profil sofort ins Sheet (fuer Pipeline-Echtzeit-Upsert).
    True = wurde geschrieben/updated, False = Duplikat ohne Änderung.
    """
    result = batch_upsert_hni_to_sheet(
        [profile],
        spreadsheet_id=spreadsheet_id,
        sheet_title=sheet_title,
        correlation_id=correlation_id,
    )
    return (result["added"] + result["updated"]) > 0


def update_contact_fields(
    profiles: list[HNIProfile],
    *,
    spreadsheet_id: str | None = None,
    sheet_title: str = "HNI_Leads",
    correlation_id: str | None = None,
) -> dict[str, int]:
    """Feldgranulares Kontakt-Update (Sheet-Projektion, kein Score-Wipe).

    Schreibt NUR TEL- + EMAIL-Zellen bestehender Zeilen (Match-Key NAME|COMPANY).
    Alle anderen Zellen (Scores, Evidence, Provenance, ...) bleiben unangetastet —
    auch wenn das uebergebene Profil dort 0.0/leer traegt (Fast-/Backfill-Pfade
    kennen oft nur das Telefon). DB bleibt canonical truth, Sheet ist Projektion.

    Fehlende Zeilen werden NICHT angelegt (kein unvollstaendiger Insert);
    sie kommen ueber den naechsten Voll-Export. Profile ohne Telefon UND ohne
    E-Mail werden geskippt (nichts zu projizieren).
    Returns: {updated, skipped, suppressed, total}
    """
    cid = correlation_id or str(uuid.uuid4())

    # Do-Not-Contact-Gate VOR jedem Sheet-I/O (wie der Batch-Pfad).
    profiles, suppressed_count = SuppressionList.load().filter_profiles(list(profiles))

    if not profiles:
        logger.info("[%s] update_contact_fields: 0 Profile — nichts zu tun.", cid)
        return {"updated": 0, "skipped": 0, "suppressed": suppressed_count, "total": 0}

    ws = ensure_chad_sheet(spreadsheet_id, sheet_title, correlation_id=cid)
    col_map = verify_or_rebuild_headers(ws, CHAD_HEADERS)
    tel_col = col_map.get("tel") or (CHAD_HEADERS.index("TEL") + 1)
    mail_col = col_map.get("email") or (CHAD_HEADERS.index("EMAIL") + 1)

    existing = _retry_get_all_values(ws)
    data_rows = existing[1:] if len(existing) > 1 else []

    key_to_row: dict[str, int] = {}
    for idx, row in enumerate(data_rows):
        key = _match_key_from_chad(row)
        if key:
            # Wie batch_upsert: letzte Zeile gewinnt (Duplikate sollten nicht
            # existieren; beide Pfade verhalten sich identisch).
            key_to_row[key] = idx + 2

    updated = 0
    skipped = 0
    for p in profiles:
        probe = _hni_to_chad_row(p, correlation_id=cid)
        key = _match_key_from_chad(probe)
        row_idx = key_to_row.get(key)
        if row_idx is None:
            skipped += 1
            continue
        tel = (p.kontakt_telefon or "").strip()
        mail = (p.kontakt_email or "").strip()
        if not tel and not mail:
            skipped += 1
            continue
        if tel and mail and mail_col == tel_col + 1:
            # Benachbarte Spalten (TEL|EMAIL): ein atomarer Range-Write
            # statt zwei Einzel-Writes (halbe Quote, keine Halb-Zeilen).
            _retry_update(
                ws,
                f"{_col_letter(tel_col)}{row_idx}:{_col_letter(mail_col)}{row_idx}",
                [[tel, mail]],
            )
        else:
            if tel:
                _retry_update(ws, f"{_col_letter(tel_col)}{row_idx}", [[tel]])
            if mail:
                _retry_update(ws, f"{_col_letter(mail_col)}{row_idx}", [[mail]])
        updated += 1

    if updated:
        time.sleep(_BATCH_DELAY_SECONDS)

    logger.info(
        "[%s] update_contact_fields: %d gesamt, %d updated, %d skippt, %d suppressed.",
        cid,
        len(profiles),
        updated,
        skipped,
        suppressed_count,
    )
    return {
        "updated": updated,
        "skipped": skipped,
        "suppressed": suppressed_count,
        "total": len(profiles),
    }


# ---------------------------------------------------------------------------
# Legacy-Kompatibilitaet (DEPRECATED, nur fuer existierende Aufrufer)
# ---------------------------------------------------------------------------
def _ensure_credentials() -> None:
    env_c = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if env_c and os.path.isfile(env_c):
        return
    if CREDENTIALS_FILE.exists():
        return
    logger.error(
        "Keine Service-Account-JSON (credentials.json oder GOOGLE_APPLICATION_CREDENTIALS)."
    )
    logger.error(
        "Anleitung: https://docs.gspread.org/en/latest/oauth2.html#for-bots-using-service-account"
    )
    sys.exit(1)


def _open_or_create_worksheet(sheet_name: str) -> gspread.Worksheet:
    gc = get_sheets_client()
    sid = get_spreadsheet_id()
    if not sid:
        raise RuntimeError("Keine Spreadsheet-ID konfiguriert.")
    spreadsheet = _retry_open_by_key(gc, str(sid))
    try:
        worksheet = spreadsheet.worksheet("Leads")
    except gspread.WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(title="Leads", rows=2000, cols=30)
    return worksheet


def _kuzu_hni_to_sheet_source_row(p: HNIProfile) -> dict[str, Any]:
    qu = p.impressum_url or (p.sources[0] if p.sources else "")
    return {
        "firmenname": p.name,
        "geschaeftsfuehrer": "",
        "rechtsform": "",
        "sitz": "",
        "register_nr": p.register_nr or "",
        "liquidity_score": float(p.liquidity_score),
        "liquidity_score_json": "{}",
        "quelle_url": qu,
        "entdeckt_am": p.created_at.isoformat() if p.created_at else "",
        "zuletzt_aktualisiert": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "telefon": p.kontakt_telefon or "",
        "email": p.kontakt_email or "",
        "stammkapital_eur": None,
    }


def _from_score_json(raw: str) -> dict[str, Any]:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}


def _row_to_sheet_row(row: dict[str, Any]) -> list[Any]:
    meta = _from_score_json(str(row.get("liquidity_score_json") or ""))
    kap_sum = meta.get("kapitalerhoehung_summe")
    kap_str = "Nein"
    if meta.get("kapitalerhoehung_detected"):
        kap_str = f"Ja ({kap_sum})" if kap_sum else "Ja"
    ges_str = "Ja" if meta.get("gesellschafterwechsel_detected") else "Nein"
    last_activity = meta.get("letzte_aktivitaet") or ""
    return [
        row.get("firmenname") or "",
        row.get("geschaeftsfuehrer") or "",
        row.get("rechtsform") or "",
        row.get("sitz") or "",
        row.get("register_nr") or "",
        float(row.get("liquidity_score") or 0.0),
        kap_str,
        ges_str,
        int(meta.get("anzahl_meldungen_12m") or 0),
        row.get("quelle_url") or "",
        row.get("entdeckt_am") or "",
        row.get("telefon") or "",
        "",
        "",
        last_activity,
        row.get("zuletzt_aktualisiert")
        or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        row.get("email") or "",
        row.get("stammkapital_eur") if row.get("stammkapital_eur") is not None else "",
    ]


def _ensure_headers_legacy(ws: gspread.Worksheet) -> None:
    first_row = ws.row_values(1)
    if first_row[: len(LEGACY_HEADERS)] != LEGACY_HEADERS:
        ws.update("A1", [LEGACY_HEADERS], value_input_option="USER_ENTERED")


def _index_by_register(rows: list[list[str]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for idx, row in enumerate(rows, start=2):
        if len(row) < 5:
            continue
        reg = (row[4] or "").strip()
        if reg:
            out[reg] = idx
    return out


def _update_only_legacy(ws: gspread.Worksheet, lead_rows: list[list[Any]]) -> tuple[int, int]:
    existing_rows = ws.get_all_values()[1:]
    by_reg = _index_by_register(existing_rows)
    appended = 0
    updated = 0
    for row in lead_rows:
        reg = str(row[4]).strip()
        if not reg:
            continue
        if reg not in by_reg:
            ws.append_row(row, value_input_option="USER_ENTERED")
            appended += 1
            continue
        rnum = by_reg[reg]
        ws.update(f"F{rnum}", [[row[5]]], value_input_option="USER_ENTERED")
        ws.update(f"O{rnum}", [[row[14]]], value_input_option="USER_ENTERED")
        ws.update(f"P{rnum}", [[row[15]]], value_input_option="USER_ENTERED")
        updated += 1
    return appended, updated


def run_export(
    sheet_name: str,
    min_score: float,
    *,
    update_only: bool = False,
    configure_logging: bool = True,
) -> int:
    """Legacy-Export: buyer_leads → Google Sheets (DEPRECATED, nutze batch_upsert_hni_to_sheet)."""
    if configure_logging:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    _ensure_credentials()
    store = get_lead_store()
    if isinstance(store, SqliteLeadStore):
        rows = store.fetch_row_dicts_for_sheet(float(min_score))
    else:
        rows = [
            _kuzu_hni_to_sheet_source_row(h)
            for h in store.get_leads({"min_score": float(min_score)})
        ]
    suppression = SuppressionList.load()
    rows_before_suppression = len(rows)
    rows = [r for r in rows if not suppression.is_suppressed_row(r)]
    if len(rows) < rows_before_suppression:
        logger.warning(
            "Legacy-Export: %d Zeile(n) durch Do-Not-Contact-Liste unterdrueckt.",
            rows_before_suppression - len(rows),
        )
    ws = _open_or_create_worksheet(sheet_name)
    _ensure_headers_legacy(ws)
    sheet_rows = [_row_to_sheet_row(row) for row in rows]

    if update_only:
        appended, updated = _update_only_legacy(ws, sheet_rows)
        logger.info("Legacy update-only: appended=%d updated=%d", appended, updated)
        return 0

    ws.clear()
    ws.update("A1", [LEGACY_HEADERS], value_input_option="USER_ENTERED")
    if sheet_rows:
        ws.append_rows(sheet_rows, value_input_option="USER_ENTERED")
    logger.info("Legacy Voll-Export: %d Zeilen", len(sheet_rows))
    return 0


def run_olf_export(*, configure_logging: bool = True) -> int:
    """Exportiert alle buyer_leads mit gesetztem olf_tier in die OLF-Worksheets."""
    if configure_logging:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    _ensure_credentials()
    sid = get_spreadsheet_id()
    if not sid:
        logger.error("OLF-Export: keine Spreadsheet-ID.")
        return 1
    store = get_lead_store()
    if isinstance(store, SqliteLeadStore):
        rows = store.fetch_olf_export_row_dicts()
    else:
        rows = []

    def _tier_from_db(raw: str | None) -> OLFTier | None:
        if not raw:
            return None
        s = str(raw).strip().upper()
        try:
            return OLFTier(s)
        except ValueError:
            return None

    suppression = SuppressionList.load()
    olf_suppressed = 0
    pairs: list[tuple[HNIProfile, OLFTier]] = []
    for row in rows:
        t = _tier_from_db(row.get("olf_tier"))
        if t is None or t == OLFTier.DISCARD:
            continue
        profile = _sqlite_row_to_hni(row)
        if suppression.is_suppressed_profile(profile):
            olf_suppressed += 1
            continue
        pairs.append((profile, t))
    if olf_suppressed:
        logger.warning(
            "OLF-Export: %d Lead(s) durch Do-Not-Contact-Liste unterdrueckt.",
            olf_suppressed,
        )
    if not pairs:
        logger.info("OLF-Export: keine Zeilen mit klassifiziertem olf_tier.")
        return 0
    counts = OLFExporter().export(pairs, str(sid))
    logger.info("OLF-Reexport abgeschlossen: %s", counts)
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="HNI Leads → Google Sheets Export (Chad Edition)")
    parser.add_argument(
        "--mode",
        choices=("leads", "olf", "chad"),
        default="chad",
        help="chad: neues HNI_NAME|TEL|EMAIL Format; leads: Legacy-Format; olf: OLF-Pipeline",
    )
    parser.add_argument("--sheet-name", default="HNI_Leads", help="Name des Worksheet-Tabs")
    parser.add_argument("--update-only", action="store_true")
    parser.add_argument("--min-score", type=float, default=0.0)
    parser.add_argument(
        "--spreadsheet-id", default="", help="Spreadsheet-ID (ueberschreibt Config)"
    )
    args = parser.parse_args()
    return args


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = parse_args()

    if args.mode == "olf":
        return run_olf_export(configure_logging=False)

    if args.mode == "leads":
        return run_export(
            str(args.sheet_name).strip(),
            float(args.min_score),
            update_only=bool(args.update_only),
            configure_logging=False,
        )

    cid = str(uuid.uuid4())
    logger.info("[%s] Chad-Export gestartet.", cid)

    sid = args.spreadsheet_id.strip() or get_spreadsheet_id()
    if not sid:
        logger.error("[%s] Keine Spreadsheet-ID — Abbruch.", cid)
        return 1

    store = get_lead_store()
    if isinstance(store, SqliteLeadStore):
        rows = store.fetch_row_dicts_for_sheet(float(args.min_score))
    else:
        rows = [
            _kuzu_hni_to_sheet_source_row(h)
            for h in store.get_leads({"min_score": float(args.min_score)})
        ]

    profiles: list[HNIProfile] = []
    for row in rows:
        try:
            profiles.append(_sqlite_row_to_hni(row))
        except Exception:
            logger.warning("[%s] Zeile konnte nicht als HNIProfile geparst werden.", cid)

    if not profiles:
        ws = ensure_chad_sheet(sid, args.sheet_name, correlation_id=cid)
        logger.info("[%s] Keine Profile in DB — leeres Sheet sichergestellt.", cid)
        return 0

    result = batch_upsert_hni_to_sheet(
        profiles,
        spreadsheet_id=sid,
        sheet_title=args.sheet_name,
        correlation_id=cid,
    )
    logger.info(
        "[%s] Export abgeschlossen: added=%d skipped=%d total=%d",
        cid,
        result["added"],
        result["skipped"],
        result["total"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
