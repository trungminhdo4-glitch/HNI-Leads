"""Abstraktion für Lead-Persistenz (SQLite vs. Kùzu)."""

from __future__ import annotations

import json
import logging
import sqlite3
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from legal_osint_tracker.config.config_loader import (
    get_buyer_leads_db_path,
    get_kuzu_reset_graph,
    get_settings,
)
from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.models.kuzu_connector import KuzuConnector, resolve_kuzu_database_path
from legal_osint_tracker.sqlite_schema import ensure_buyer_leads_hni_profile_columns

logger = logging.getLogger(__name__)


def _parse_created_at(raw: str | None) -> datetime:
    if not raw:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_json_str_list(raw: Any) -> list[str]:
    """Best-effort JSON-Liste (Evidence-IDs, Falsifier, Luecken)."""
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
    except json.JSONDecodeError:
        return []
    if isinstance(parsed, list):
        return [str(x) for x in parsed]
    return []


def _parse_json_float_dict(raw: Any) -> dict[str, float]:
    """Best-effort JSON-Dict (Score-Komponenten)."""
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
    except json.JSONDecodeError:
        return {}
    if isinstance(parsed, dict):
        out: dict[str, float] = {}
        for k, v in parsed.items():
            try:
                out[str(k)] = float(v)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                continue
        return out
    return {}


def _sqlite_row_to_hni(row: dict[str, Any]) -> HNIProfile:
    """Rekonstruiert ein HNIProfile aus einer buyer_leads-Zeile (best effort)."""
    et_raw = (row.get("entity_type") or "juristische_person") or "juristische_person"
    et = str(et_raw).strip()
    if et not in ("juristische_person", "natuerliche_person"):
        et = "juristische_person"
    sources: list[str] = []
    qu = row.get("quelle_url")
    if qu:
        sources.append(str(qu))
    insol = bool(row.get("insolvenz_flag"))
    lux_sig_raw = row.get("luxury_signals")
    luxury_signals: list[str] = []
    if lux_sig_raw:
        try:
            parsed = json.loads(str(lux_sig_raw))
            if isinstance(parsed, list):
                luxury_signals = [str(x) for x in parsed]
        except json.JSONDecodeError:
            pass
    return HNIProfile(
        entity_type=et,  # type: ignore[arg-type]
        name=str(row.get("firmenname") or ""),
        register_nr=row.get("register_nr"),
        liquidity_score=float(row.get("liquidity_score") or 0.0),
        insolvenz_flag=insol,
        kontakt_telefon=row.get("telefon"),
        kontakt_email=row.get("email"),
        impressum_url=str(qu) if qu else None,
        confidence=float(row.get("confidence") or 0.0),
        luxury_score=float(row.get("luxury_score") or 0.0),
        luxury_signals=luxury_signals,
        ba_intent_score=float(row.get("ba_intent_score") or 0.0),
        olf_tier=row.get("olf_tier"),
        risk_score=float(row.get("risk_score") or 0.0),  # Backlog #28
        score_components=_parse_json_float_dict(row.get("score_components_json")),
        evidence_ids=_parse_json_str_list(row.get("evidence_ids_json")),
        contradicting_evidence=_parse_json_str_list(row.get("contradicting_evidence_json")),
        missing_evidence=_parse_json_str_list(row.get("missing_evidence_json")),
        discovery_keywords=_parse_json_str_list(row.get("discovery_keywords_json")),
        exit_value_eur=row.get("exit_value_eur"),
        exit_event=row.get("exit_event"),
        company_affiliation=row.get("company_affiliation"),
        role=row.get("role"),
        hinweis=row.get("hinweis"),
        entity_subtype=row.get("entity_subtype"),
        sources=sources,
        created_at=_parse_created_at(row.get("entdeckt_am")),
    )


class LeadStore(ABC):
    """Einheitliche Schnittstelle für Lead-Lesen/Schreiben."""

    @abstractmethod
    def upsert_lead(self, lead: HNIProfile) -> None:
        """Persistiert oder aktualisiert einen Lead (optional je Backend)."""

    @abstractmethod
    def get_leads(self, filters: dict | None = None) -> list[HNIProfile]:
        """Liest Leads; ``filters`` kann u. a. ``min_score`` (float) oder ``olf_export`` (bool) enthalten."""

    @abstractmethod
    def get_leads_by_olf_tier(self, tier: str) -> list[HNIProfile]:
        """Liefert Leads mit ``olf_tier == tier`` (case-insensitive)."""


class SqliteLeadStore(LeadStore):
    """SQLite ``buyer_leads`` — Lese-Pfade wie zuvor in ``export_to_sheets``."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path if db_path is not None else get_buyer_leads_db_path()

    def upsert_lead(self, lead: HNIProfile) -> None:
        """Backlog #36: Real-UPSERT fuer einzelne HNI-Profile in ``buyer_leads``.

        Verwendet ON CONFLICT(register_nr) mit COALESCE fuer nicht-zerstoererische Updates.
        Existierende Werte bleiben erhalten, sofern das neue Profil dort nichts enthaelt.
        Numerische Scores (liquidity/confidence/luxury/ba_intent/risk): 0.0 gilt als
        "kein Signal" (vgl. ``merge_profiles`` max-Semantik und Apollo-Import mit
        liquidity_score=0.0 = unscored) und wird per NULLIF nicht uebernommen —
        analog zu ``run_discovery_v3.upsert_buyer_leads_v3`` (risk_score None-Erhalt)
        und zu leeren JSON-Vertragsfeldern (None-Erhalt). Eine explizite Abwertung
        auf exakt 0.0 ist daher nicht darstellbar und wird bewusst nicht uebernommen.
        """
        if not self._db_path.exists():
            raise FileNotFoundError(f"DB nicht gefunden: {self._db_path}")
        ensure_buyer_leads_hni_profile_columns(self._db_path)
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        # Leere Vertragsfelder -> None, damit COALESCE den Bestand behaelt.
        sc_json = (
            json.dumps(lead.score_components, ensure_ascii=True) if lead.score_components else None
        )
        ev_json = json.dumps(lead.evidence_ids, ensure_ascii=True) if lead.evidence_ids else None
        ce_json = (
            json.dumps(lead.contradicting_evidence, ensure_ascii=True)
            if lead.contradicting_evidence
            else None
        )
        me_json = (
            json.dumps(lead.missing_evidence, ensure_ascii=True) if lead.missing_evidence else None
        )
        # liquidity_score_json ist NOT NULL im Basis-Schema — Default '{}' beim Insert.
        # Discovery-Keywords: UNION (nicht Keep/Overwrite) — ein Reimport ueber
        # einen neuen Suchpfad addiert Provenance, statt sie zu ersetzen.
        # Dafuer Bestand lesen und in Python vereinen (SQLite hat kein JSON-Union).
        from legal_osint_tracker.pipelines.discovery_provenance import merge_discovery_keywords

        lead_key = lead.register_nr or lead.name
        with sqlite3.connect(self._db_path) as conn:
            # Sofort-Write-Lock: SELECT->UNION->INSERT ist sonst gegen
            # parallele Writer (z. B. zwei Pipeline-Prozesse) verlierbar.
            conn.execute("BEGIN IMMEDIATE")
            existing_kw_raw: object = None
            try:
                found = conn.execute(
                    "SELECT discovery_keywords_json FROM buyer_leads WHERE register_nr = ?",
                    (lead_key,),
                ).fetchone()
                existing_kw_raw = found[0] if found else None
            except sqlite3.OperationalError:
                existing_kw_raw = None
            merged_kw = merge_discovery_keywords(
                _parse_json_str_list(existing_kw_raw), lead.discovery_keywords
            )
            kw_json = json.dumps(merged_kw, ensure_ascii=True) if merged_kw else None
            conn.execute(
                """
                INSERT INTO buyer_leads (
                    register_nr, firmenname, liquidity_score, liquidity_score_json,
                    confidence, luxury_score, ba_intent_score, risk_score,
                    entity_type, insolvenz_flag, olf_tier,
                    email, telefon, impressum_url,
                    entdeckt_am, zuletzt_aktualisiert,
                    score_components_json, evidence_ids_json,
                    contradicting_evidence_json, missing_evidence_json,
                    discovery_keywords_json
                ) VALUES (?, ?, ?, '{}', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(register_nr) DO UPDATE SET
                    firmenname=COALESCE(NULLIF(excluded.firmenname, ''), buyer_leads.firmenname),
                    liquidity_score=COALESCE(NULLIF(excluded.liquidity_score, 0.0), buyer_leads.liquidity_score),
                    confidence=COALESCE(NULLIF(excluded.confidence, 0.0), buyer_leads.confidence),
                    luxury_score=COALESCE(NULLIF(excluded.luxury_score, 0.0), buyer_leads.luxury_score),
                    ba_intent_score=COALESCE(NULLIF(excluded.ba_intent_score, 0.0), buyer_leads.ba_intent_score),
                    risk_score=COALESCE(NULLIF(excluded.risk_score, 0.0), buyer_leads.risk_score),
                    entity_type=COALESCE(excluded.entity_type, buyer_leads.entity_type),
                    insolvenz_flag=COALESCE(excluded.insolvenz_flag, buyer_leads.insolvenz_flag),
                    olf_tier=COALESCE(NULLIF(excluded.olf_tier, ''), buyer_leads.olf_tier),
                    email=COALESCE(NULLIF(excluded.email, ''), buyer_leads.email),
                    telefon=COALESCE(NULLIF(excluded.telefon, ''), buyer_leads.telefon),
                    impressum_url=COALESCE(NULLIF(excluded.impressum_url, ''), buyer_leads.impressum_url),
                    zuletzt_aktualisiert=excluded.zuletzt_aktualisiert,
                    score_components_json=COALESCE(excluded.score_components_json, buyer_leads.score_components_json),
                    evidence_ids_json=COALESCE(excluded.evidence_ids_json, buyer_leads.evidence_ids_json),
                    contradicting_evidence_json=COALESCE(excluded.contradicting_evidence_json, buyer_leads.contradicting_evidence_json),
                    missing_evidence_json=COALESCE(excluded.missing_evidence_json, buyer_leads.missing_evidence_json),
                    discovery_keywords_json=excluded.discovery_keywords_json
                """,
                (
                    lead.register_nr or lead.name,
                    lead.name,
                    float(lead.liquidity_score),
                    float(lead.confidence),
                    float(lead.luxury_score),
                    float(lead.ba_intent_score),
                    float(lead.risk_score),
                    lead.entity_type,
                    1 if lead.insolvenz_flag else 0,
                    lead.olf_tier,
                    lead.kontakt_email or "",
                    lead.kontakt_telefon or "",
                    lead.impressum_url or "",
                    lead.created_at.isoformat() if lead.created_at else now_iso,
                    now_iso,
                    sc_json,
                    ev_json,
                    ce_json,
                    me_json,
                    kw_json,
                ),
            )
            conn.commit()

    def fetch_row_dicts_for_sheet(self, min_score: float) -> list[dict[str, Any]]:
        """Rohzeilen wie bisher für den klassischen Sheet-Export (inkl. ``liquidity_score_json``)."""
        if not self._db_path.exists():
            logger.warning("%s nicht gefunden, nichts zu exportieren.", self._db_path)
            return []
        with sqlite3.connect(self._db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT
                    firmenname,
                    geschaeftsfuehrer,
                    rechtsform,
                    sitz,
                    register_nr,
                    liquidity_score,
                    liquidity_score_json,
                    quelle_url,
                    entdeckt_am,
                    zuletzt_aktualisiert,
                    telefon,
                    email,
                    stammkapital_eur
                FROM buyer_leads
                WHERE liquidity_score >= ?
                ORDER BY liquidity_score DESC, firmenname ASC
                """,
                (min_score,),
            ).fetchall()
        return [dict(row) for row in rows]

    def fetch_olf_export_row_dicts(self) -> list[dict[str, Any]]:
        if not self._db_path.exists():
            logger.warning("%s nicht gefunden, OLF-Export leer.", self._db_path)
            return []
        ensure_buyer_leads_hni_profile_columns(self._db_path)
        with sqlite3.connect(self._db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT *
                FROM buyer_leads
                WHERE olf_tier IS NOT NULL AND TRIM(CAST(olf_tier AS TEXT)) != ''
                ORDER BY COALESCE(confidence, -1.0) DESC, firmenname ASC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_leads(self, filters: dict | None = None) -> list[HNIProfile]:
        f = filters or {}
        if f.get("olf_export"):
            return [_sqlite_row_to_hni(r) for r in self.fetch_olf_export_row_dicts()]
        min_score = float(f.get("min_score", 0.0))
        return [_sqlite_row_to_hni(r) for r in self.fetch_row_dicts_for_sheet(min_score)]

    def get_leads_by_olf_tier(self, tier: str) -> list[HNIProfile]:
        want = str(tier).strip().upper()
        return [
            p for p in self.get_leads({"olf_export": True}) if (p.olf_tier or "").upper() == want
        ]


class KuzuLeadStore(LeadStore):
    """Liest/schreibt HNIProfile-Knoten in Kùzu (OLF am Knoten nicht persistiert → Filter ggf. leer)."""

    def __init__(self, kuzu_db_path: str | None = None) -> None:
        raw = (kuzu_db_path or "").strip() or str(
            (get_settings().get("kuzu") or {}).get("db_path") or "./data/kuzu"
        )
        resolved = resolve_kuzu_database_path(raw)
        self._kuzu_file = resolved
        self._kuzu_dir = str(resolved.parent)

    def upsert_lead(self, lead: HNIProfile) -> None:
        with KuzuConnector(self._kuzu_dir, reset_graph=get_kuzu_reset_graph()) as db:
            db.upsert_hni_profile(lead)

    def get_leads(self, filters: dict | None = None) -> list[HNIProfile]:
        f = filters or {}
        min_score = float(f.get("min_score", 0.0))
        if not self._kuzu_file.is_file():
            return []
        with KuzuConnector(self._kuzu_dir, reset_graph=get_kuzu_reset_graph()) as db:
            rows = db.run(
                """
                MATCH (h:HNIProfile)
                RETURN h.entity_type AS entity_type,
                       h.name AS name,
                       h.liquidity_score AS liquidity_score,
                       h.luxury_score AS luxury_score,
                       h.confidence AS confidence,
                       h.insolvenz_flag AS insolvenz_flag,
                       h.has_ma_listing AS has_ma_listing,
                       h.sources AS sources,
                       h.created_at AS created_at
                """
            )
        out: list[HNIProfile] = []
        for r in rows:
            sources: list[str] = []
            if r.get("sources"):
                try:
                    parsed = json.loads(str(r["sources"]))
                    if isinstance(parsed, list):
                        sources = [str(x) for x in parsed]
                except (json.JSONDecodeError, TypeError):
                    pass
            et_raw = str(r.get("entity_type") or "juristische_person").strip()
            if et_raw not in ("juristische_person", "natuerliche_person"):
                et_raw = "juristische_person"
            prof = HNIProfile(
                entity_type=et_raw,  # type: ignore[arg-type]
                name=str(r.get("name") or ""),
                liquidity_score=float(r.get("liquidity_score") or 0.0),
                luxury_score=float(r.get("luxury_score") or 0.0),
                confidence=float(r.get("confidence") or 0.0),
                insolvenz_flag=bool(r.get("insolvenz_flag")),
                has_ma_listing=bool(r.get("has_ma_listing")),
                sources=sources,
                created_at=_parse_created_at(str(r.get("created_at") or "")),
            )
            if prof.liquidity_score >= min_score:
                out.append(prof)
        return out

    def get_leads_by_olf_tier(self, tier: str) -> list[HNIProfile]:
        return [
            p for p in self.get_leads() if (p.olf_tier or "").upper() == str(tier).strip().upper()
        ]


def get_lead_store(backend: str | None = None) -> LeadStore:
    """Factory: ``backend`` aus Argument oder ``settings.yaml`` → ``lead_store.backend``."""
    b = (backend or "").strip().lower()
    if not b:
        b = str((get_settings().get("lead_store") or {}).get("backend") or "sqlite").strip().lower()
    if b == "sqlite":
        return SqliteLeadStore()
    if b == "kuzu":
        return KuzuLeadStore()
    raise ValueError(f"Unsupported lead_store.backend: {b!r} (expected 'sqlite' or 'kuzu')")
