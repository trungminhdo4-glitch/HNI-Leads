"""
Discovery v3: Handelsregister → BA → Liquidität → Insolvenz → Impressum →
Homeowner-Cross-Reference → Luxus-Score → HNIProfile → SQLite/Sheets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sqlite3
import sys
import time
import uuid

import requests
from dataclasses import dataclass
from datetime import UTC, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from legal_osint_tracker.config.config_loader import (
    get_buyer_leads_db_path,
    get_discovery_settings,
    get_settings,
    get_spreadsheet_id,
)
from legal_osint_tracker.models.entities import (
    CompanyRecord,
    ImpressumData,
    InsolvenzLead,
    LiquidityScore,
    ScoreKomponenten,
)
from legal_osint_tracker.crawlers.exit_crawler import ExitCrawler, ExitEvent
from legal_osint_tracker.crawlers.foundation_crawler import FoundationCrawler
from legal_osint_tracker.models.hni_profile import HNIProfile, merge_profiles
from legal_osint_tracker.pipelines.ba_intent_nlp import BAIntentAnalyzer
from legal_osint_tracker.pipelines.confidence_aggregator import ConfidenceAggregator
from legal_osint_tracker.pipelines.cross_reference import (
    CrossReferenceConfig,
    CrossReferenceMatcher,
)
from legal_osint_tracker.pipelines.homeowner_adapter import HomeownerAdapter
from legal_osint_tracker.pipelines.liquidity_scorer import LiquidityScorer
from legal_osint_tracker.pipelines.hinweis_generator import HinweisGenerator
from legal_osint_tracker.pipelines.luxury_scorer import LuxuryScorer
from legal_osint_tracker.pipelines.olf_classifier import OLFClassifier
from legal_osint_tracker.pipelines.olf_export import OLFExporter
from legal_osint_tracker.pipelines.discovery_provenance import (
    merge_discovery_keywords,
    normalize_discovery_keyword,
)
from legal_osint_tracker.sqlite_schema import (
    ensure_buyer_leads_hni_profile_columns,
    ensure_insolvenz_leads_table,
)
from legal_osint_tracker.sources.bundesanzeiger_client import BundesanzeigerClient
from legal_osint_tracker.sources.handelsregister_client import HandelsregisterClient
from legal_osint_tracker.sources.impressum_scraper import (
    ImpressumScraper,
    extract_phone_robust,
    fallback_telefon,
    impressum_for_persistence,
)
from legal_osint_tracker.sources.northdata_client import NorthDataClient
from legal_osint_tracker.crawlers.northdata_crawler import NorthDataCrawler
from legal_osint_tracker.crawlers.baukultur_crawler import BaukulturCrawler
from legal_osint_tracker.crawlers.lobbyregister_crawler import LobbyregisterCrawler
from legal_osint_tracker.crawlers.startup_monitor_crawler import StartupMonitorCrawler
from legal_osint_tracker.crawlers.negative_news import (
    NegativeNewsCrawler,
    company_risk_score,
)
from export_to_sheets import (
    upsert_single_hni,
    ensure_chad_sheet,
    batch_upsert_hni_to_sheet,
)

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parent


def _compute_hni_trust(
    hni: HNIProfile, is_asset: int = 0, is_nat: int = 0, ubo_count: int = 0
) -> int:
    """HNI Trust Score 0-100: Liquiditaet(25) + Luxus(20) + UBO(20) + NaturalPerson(15) + Asset(10) + Risk-Inv(10)."""
    ubo_bonus = min(20, ubo_count * 5)
    trust = (
        float(hni.liquidity_score) * 25
        + float(hni.luxury_score) * 20
        + ubo_bonus
        + (is_nat * 15)
        + (is_asset * 10)
        + ((1.0 - float(hni.risk_score)) * 10)
    )
    return min(100, max(0, int(trust)))


# Singleton-Helper für wiederholte Nutzung im Pipeline-Loop
_NEWS_CRAWLER: Optional[NegativeNewsCrawler] = None
_COMPANY_GRAPH: Any = None


def _get_news_crawler() -> NegativeNewsCrawler:
    global _NEWS_CRAWLER
    if _NEWS_CRAWLER is None:
        _NEWS_CRAWLER = NegativeNewsCrawler()
    return _NEWS_CRAWLER


def _get_company_graph():
    from legal_osint_tracker.models.kuzu_connector import KuzuConnector
    from legal_osint_tracker.pipelines.company_graph import CompanyGraph
    from legal_osint_tracker.config.config_loader import get_settings

    global _COMPANY_GRAPH
    if _COMPANY_GRAPH is not None:
        return _COMPANY_GRAPH

    s = get_settings()
    kuzu_cfg = s.get("kuzu") or {}
    db_path = str(kuzu_cfg.get("db_path", "./data/kuzu"))
    reset = bool(kuzu_cfg.get("reset_graph", False))

    conn = KuzuConnector(db_path, reset_graph=reset)
    conn.__enter__()
    graph = CompanyGraph(conn)
    _COMPANY_GRAPH = graph
    return _COMPANY_GRAPH


DEFAULT_GRAPH_DEPTH = 2
DEFAULT_SHEET_TITLE = "HNI_Leads"


@dataclass(frozen=True)
class DiscoveryV3Config:
    """Einstellungen der Discovery-Pipeline (Tests / CLI)."""

    schlagwort: str
    homeowner_file: Path | None
    min_score: float
    max_results: int
    skip_insolvenz: bool
    dry_run: bool
    output: str
    bundesland: str
    ba_page_limit: int
    skip_impressum: bool
    include_exits: bool
    include_foundations: bool
    include_northdata: bool
    skip_enrichment: bool
    min_confidence: float
    debug_scores: bool
    resume: bool
    # Optionale Quellen/Features: Defaults entsprechen den argparse-Defaults der CLI
    include_baukultur: bool = False
    include_lobbyregister: bool = False
    include_startup_monitor: bool = False
    include_negative_news: bool = False
    enable_graph: bool = False
    graph_depth: int = DEFAULT_GRAPH_DEPTH
    include_ubo: bool = False
    include_harvest_emails: bool = False
    include_extract_metadata: bool = False
    include_hr_bekanntmachungen: bool = False
    include_linkedin: bool = False
    real_time_sheet: bool = False
    sheet_title: str = DEFAULT_SHEET_TITLE
    fast_mode: bool = False
    skip_ba: bool = False


def _discovery_state_path() -> Path:
    raw = (os.environ.get("DISCOVERY_STATE_PATH") or "").strip()
    if raw:
        p = Path(raw)
        if not p.is_absolute():
            p = _REPO_ROOT / p
        return p.resolve()
    return (_REPO_ROOT / "data" / "discovery_v3_state.json").resolve()


def _emit_score_debug(
    firmenname: str,
    n_ann: int,
    hni: HNIProfile,
    cfg: DiscoveryV3Config,
) -> None:
    if not cfg.debug_scores:
        return
    mx = max(float(hni.liquidity_score), float(hni.luxury_score))
    ms_ok = mx >= float(cfg.min_score)
    mc_ok = float(hni.confidence) >= float(cfg.min_confidence)
    print(f"[SCORE] {firmenname}", file=sys.stderr, flush=True)
    print(
        f"liquidity_score : {hni.liquidity_score:.2f}  <- BA-Announcements: {n_ann}",
        file=sys.stderr,
        flush=True,
    )
    print(f"luxury_score    : {hni.luxury_score:.2f}", file=sys.stderr, flush=True)
    print(f"ba_intent_score : {hni.ba_intent_score:.2f}", file=sys.stderr, flush=True)
    print(f"confidence      : {hni.confidence:.2f}", file=sys.stderr, flush=True)
    print(
        f"Filter min_score: {cfg.min_score:.2f}  -> {'PASS' if ms_ok else 'FAIL'} (max(liq, lux) = {mx:.2f})",
        file=sys.stderr,
        flush=True,
    )
    print(
        f"Filter min_confidence: {cfg.min_confidence:.2f}  -> {'PASS' if mc_ok else 'FAIL'}",
        file=sys.stderr,
        flush=True,
    )


def _iter_companies(
    company_list: list[CompanyRecord],
    *,
    processed_set: frozenset[str] | None = None,
) -> list[CompanyRecord] | Any:
    """Nutzt tqdm fuer Fortschrittsanzeige. Resume: filtert bereits verarbeitete."""
    if processed_set:
        remaining = [c for c in company_list if c.register_nr not in processed_set]
    else:
        remaining = list(company_list)
    try:
        from tqdm import tqdm

        return tqdm(remaining, desc="Firmen (v3)", unit="firma")
    except ImportError:
        return remaining


def _score_to_json(score: LiquidityScore) -> str:
    """Serialisiert Liquidity-Metadaten für die SQLite-Spalte ``liquidity_score_json``."""
    payload = {
        "kapitalerhoehung_detected": score.komponenten.kapitalerhoehung_detected,
        "kapitalerhoehung_summe": score.komponenten.kapitalerhoehung_summe,
        "gesellschafterwechsel_detected": score.komponenten.gesellschafterwechsel_detected,
        "anzahl_meldungen_12m": score.komponenten.anzahl_meldungen_12m,
        "letzte_aktivitaet": score.letzte_aktivitaet.isoformat()
        if score.letzte_aktivitaet
        else None,
    }
    return json.dumps(payload, ensure_ascii=True)


def _insolvenz_name_set(leads: list[InsolvenzLead]) -> set[str]:
    """Normalisiert Firmenbezeichnungen für Trefferprüfungen (lowercase, trim)."""
    return {x.firmenname.strip().lower() for x in leads if x.firmenname and x.firmenname.strip()}


def _profile_merge_key(p: HNIProfile) -> str:
    """Schlüssel für Zusammenführung (HR-Register oder natürliche Person nach Name)."""
    reg = (p.register_nr or "").strip()
    if reg:
        return reg
    if p.entity_type == "natuerliche_person":
        return f"np:{p.name.strip().lower()}"
    return f"name:{p.name.strip().lower()}"


def _merge_hni_by_register(profiles: list[HNIProfile]) -> list[HNIProfile]:
    """Dedupliziert Profile mit gleichem Register oder NP-Schlüssel."""
    m: dict[str, HNIProfile] = {}
    for p in profiles:
        key = _profile_merge_key(p)
        if key in m:
            m[key] = merge_profiles(m[key], p)
        else:
            m[key] = p
    return list(m.values())


def _exit_confidence(event: ExitEvent) -> float:
    """Exit-spezifische Confidence (0–1)."""
    base = 0.60
    if (event.exit_value_eur or 0) > 100_000_000:
        base += 0.20
    if (event.city or "") == "Berlin":
        base += 0.20
    return min(1.0, base)


def _exit_luxury_score(event: ExitEvent) -> float:
    """Grobe Luxus-Analogie aus Exit-Volumen."""
    return min(1.0, (event.exit_value_eur or 0) / 500_000_000.0)


def _filter_by_min_score(profiles: list[HNIProfile], min_score: float) -> list[HNIProfile]:
    """Behält nur Profile mit ``max(liquidity, luxury) >= min_score``."""
    out: list[HNIProfile] = []
    for p in profiles:
        if max(p.liquidity_score, p.luxury_score) >= min_score:
            out.append(p)
    return out


def _filter_by_confidence_floor(profiles: list[HNIProfile], floor: float) -> list[HNIProfile]:
    """Untere Confidence-Grenze (Signal-Noise); Schwelle aus ``settings.olf``."""
    return [p for p in profiles if p.confidence >= float(floor)]


def upsert_buyer_leads_v3(
    db_path: Path,
    company_rows: Iterable[tuple[Any, ...]],
    *,
    dry_run: bool,
) -> int:
    """Schreibt HR-Felder plus HNI-Spalten in ``buyer_leads`` (idempotent, ON CONFLICT).

    Erwartetes Tuple-Schema pro Firma (Reihenfolge, optionale Felder per Index):
        [0] company   (CompanyRecord)
        [1] liq       (LiquidityScore)
        [2] score_json (str)
        [3] hni       (HNIProfile)
        [4] is_nat    (int 0/1, default 0)
        [5] is_asset  (int 0/1, default 0)
        [6] discovered_emails (str, default "")
        [7] document_authors  (str, default "")
        [8] risk_score_for_upsert (Optional[float]) — None = kein News-Scan in diesem Run,
            COALESCE erhaelt bestehenden Wert; float = explizit dieser Wert ueberschreibt.
        [9] last_news_check_iso (Optional[str]) — None = kein News-Scan, existing bleibt.
        [10] preserve_scores (bool, default False) — True = Skip-BA/Fast-Modus:
             BA-abgeleitete Numerik (liquidity/luxury/confidence/ba_intent)
             per NULLIF-0.0; zugehoerige JSONs sowie hinweis per Keep; olf_tier
             per Keep, ausser frische Insolvenz (excluded.insolvenz_flag=1)
             loescht den Tier (kein staler HOT-Zombie); Kontakte/HR-Felder
             sowie luxury_signals werden weiter aktualisiert.
             Discovery-Keywords werden auch im Preserve-Modus UNIONIERT
             (neuer Suchpfad = neues Faktum, kein Score).
        [11] data_source (Optional[str], default "handelsregister") — stabile
             Herkunftsmarke. First-wins: bestehender nicht-leerer Wert bleibt
             (schuetzt manuelle Backfills), NULL/Legacy wird gesetzt.
    """
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    sql_rows: list[tuple[Any, ...]] = []
    preserve_flags: list[bool] = []
    incoming_kw: list[list[str]] = []
    data_sources: list[str] = []
    for row_data in company_rows:
        company, liq, score_json, hni = (
            row_data[0],
            row_data[1],
            row_data[2],
            row_data[3],
        )
        is_nat = row_data[4] if len(row_data) > 4 else 0
        is_asset = row_data[5] if len(row_data) > 5 else 0
        discovered_emails = row_data[6] if len(row_data) > 6 else ""
        document_authors = row_data[7] if len(row_data) > 7 else ""
        # Optional indices 8/9: nur uebergeben wenn explizit gesetzt.
        # Andernfalls: risk_score_for_upsert = None (= COALESCE erhaelt),
        #              last_news_check_iso = None (kein Update).
        risk_score_for_upsert: Optional[float] = row_data[8] if len(row_data) > 8 else None
        last_news_check_iso: Optional[str] = row_data[9] if len(row_data) > 9 else None
        # Optionaler Index 10: Skip-BA/Fast-Erhalt (default False = Fresh-Truth).
        preserve_scores: bool = bool(row_data[10]) if len(row_data) > 10 else False
        # Optionaler Index 11: stabile Herkunftsmarke (default "handelsregister").
        raw_ds = row_data[11] if len(row_data) > 11 else None
        data_source = str(raw_ds).strip() if raw_ds else ""
        if not data_source:
            data_source = "handelsregister"
        lux_sig = json.dumps(hni.luxury_signals, ensure_ascii=True) if hni.luxury_signals else ""
        sc_json = (
            json.dumps(hni.score_components, ensure_ascii=True) if hni.score_components else None
        )
        ev_json = json.dumps(hni.evidence_ids, ensure_ascii=True) if hni.evidence_ids else None
        ce_json = (
            json.dumps(hni.contradicting_evidence, ensure_ascii=True)
            if hni.contradicting_evidence
            else None
        )
        me_json = (
            json.dumps(hni.missing_evidence, ensure_ascii=True) if hni.missing_evidence else None
        )
        insol_i = 1 if hni.insolvenz_flag else 0
        imp_url = (
            getattr(company, "impressum_url", None) or getattr(hni, "impressum_url", None) or ""
        )
        preserve_flags.append(preserve_scores)
        incoming_kw.append(merge_discovery_keywords(hni.discovery_keywords))
        data_sources.append(data_source)
        sql_rows.append(
            (
                company.register_nr,
                company.firmenname,
                company.geschaeftsfuehrer,
                company.rechtsform,
                company.sitz,
                company.registergericht,
                liq,
                score_json,
                company.quelle_url,
                now_iso,
                now_iso,
                company.website,
                company.telefon,
                company.email,
                company.unternehmensgegenstand,
                company.stammkapital_eur,
                company.ansprechpartner,
                company.ansprechpartner_hash,
                float(hni.luxury_score),
                lux_sig,
                float(hni.confidence),
                hni.entity_type,
                insol_i,
                hni.olf_tier,
                float(hni.ba_intent_score),
                hni.exit_value_eur,
                hni.exit_event,
                hni.company_affiliation,
                hni.role,
                hni.hinweis,
                hni.entity_subtype,
                risk_score_for_upsert,
                is_nat,
                is_asset,
                0,
                _compute_hni_trust(hni, is_asset, is_nat, 0),
                discovered_emails,
                document_authors,
                imp_url,
                last_news_check_iso,
                sc_json,
                ev_json,
                ce_json,
                me_json,
            )
        )
    if dry_run:
        logger.info("Dry-run: %d Zeilen würden in buyer_leads (v3) geschrieben.", len(sql_rows))
        return len(sql_rows)
    # Additive Vertrags-Spalten sicherstellen (idempotent; schuetzt auch die
    # Discovery-SELECTs/INSERTs unten auf DBs ohne ensure-Aufruf).
    ensure_buyer_leads_hni_profile_columns(db_path)
    std_rows = [t for t, keep in zip(sql_rows, preserve_flags) if not keep]
    pres_rows = [t for t, keep in zip(sql_rows, preserve_flags) if keep]
    std_kw = [k for k, keep in zip(incoming_kw, preserve_flags) if not keep]
    pres_kw = [k for k, keep in zip(incoming_kw, preserve_flags) if keep]
    std_ds = [d for d, keep in zip(data_sources, preserve_flags) if not keep]
    pres_ds = [d for d, keep in zip(data_sources, preserve_flags) if keep]
    with sqlite3.connect(db_path) as conn:
        # Sofort-Write-Lock: Batch-SELECT->UNION->INSERT ist sonst gegen
        # parallele Writer (z. B. zwei Pipeline-Prozesse) verlierbar.
        conn.execute("BEGIN IMMEDIATE")
        # Discovery-Provenance: Bestand lesen und UNION bilden (ein SELECT fuer
        # alle Keys; SQLite hat kein JSON-Union). Danach enthaelt jede Zeile
        # die vereinigte Keyword-Liste (A+B statt Overwrite).
        stored: dict[str, list[str]] = {}
        regs = [str(t[0]) for t in sql_rows]
        if regs:
            try:
                placeholders = ",".join("?" for _ in regs)
                for reg_nr, raw_kw in conn.execute(
                    f"SELECT register_nr, discovery_keywords_json FROM buyer_leads"
                    f" WHERE register_nr IN ({placeholders})",
                    regs,
                ).fetchall():
                    if raw_kw:
                        try:
                            parsed = json.loads(str(raw_kw))
                            if isinstance(parsed, list):
                                stored[str(reg_nr)] = [str(x) for x in parsed if str(x).strip()]
                        except (json.JSONDecodeError, TypeError, ValueError):
                            continue
            except sqlite3.OperationalError:
                # Spalte fehlt (DB ohne ensure-Migration) — dann nur Incoming.
                stored = {}

        def _enriched(
            rows: list[tuple[Any, ...]], kws: list[list[str]], dss: list[str]
        ) -> list[tuple[Any, ...]]:
            out: list[tuple[Any, ...]] = []
            for t, kw, ds in zip(rows, kws, dss):
                merged = merge_discovery_keywords(stored.get(str(t[0]), []), kw)
                kw_json = json.dumps(merged, ensure_ascii=True) if merged else None
                out.append((*t, kw_json, ds))
            return out

        std_rows = _enriched(std_rows, std_kw, std_ds)
        pres_rows = _enriched(pres_rows, pres_kw, pres_ds)
        conn.executemany(
            """
            INSERT INTO buyer_leads (
                register_nr, firmenname, geschaeftsfuehrer, rechtsform, sitz, registergericht,
                liquidity_score, liquidity_score_json, quelle_url, entdeckt_am, zuletzt_aktualisiert,
                website, telefon, email, unternehmensgegenstand, stammkapital_eur, ansprechpartner,
                ansprechpartner_hash,
                luxury_score, luxury_signals, confidence, entity_type, insolvenz_flag,
                olf_tier, ba_intent_score,
                exit_value_eur, exit_event, company_affiliation, role, hinweis, entity_subtype, risk_score,
                is_natural_person, asset_holding_company, luxury_buyer_signal, hni_trust_score,
                discovered_emails, document_authors, impressum_url, last_news_check,
                score_components_json, evidence_ids_json, contradicting_evidence_json, missing_evidence_json,
                discovery_keywords_json, data_source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(register_nr) DO UPDATE SET
                firmenname=excluded.firmenname,
                geschaeftsfuehrer=COALESCE(excluded.geschaeftsfuehrer, buyer_leads.geschaeftsfuehrer),
                rechtsform=excluded.rechtsform,
                sitz=excluded.sitz,
                registergericht=excluded.registergericht,
                liquidity_score=excluded.liquidity_score,
                liquidity_score_json=excluded.liquidity_score_json,
                quelle_url=excluded.quelle_url,
                zuletzt_aktualisiert=excluded.zuletzt_aktualisiert,
                website=COALESCE(excluded.website, buyer_leads.website),
                telefon=COALESCE(excluded.telefon, buyer_leads.telefon),
                email=COALESCE(excluded.email, buyer_leads.email),
                unternehmensgegenstand=COALESCE(excluded.unternehmensgegenstand, buyer_leads.unternehmensgegenstand),
                stammkapital_eur=COALESCE(excluded.stammkapital_eur, buyer_leads.stammkapital_eur),
                ansprechpartner=COALESCE(excluded.ansprechpartner, buyer_leads.ansprechpartner),
                ansprechpartner_hash=COALESCE(excluded.ansprechpartner_hash, buyer_leads.ansprechpartner_hash),
                luxury_score=excluded.luxury_score,
                luxury_signals=excluded.luxury_signals,
                confidence=excluded.confidence,
                entity_type=excluded.entity_type,
                insolvenz_flag=excluded.insolvenz_flag,
                olf_tier=excluded.olf_tier,
                ba_intent_score=excluded.ba_intent_score,
                exit_value_eur=excluded.exit_value_eur,
                exit_event=excluded.exit_event,
                company_affiliation=excluded.company_affiliation,
                role=excluded.role,
                hinweis=excluded.hinweis,
                entity_subtype=excluded.entity_subtype,
                risk_score=COALESCE(excluded.risk_score, buyer_leads.risk_score),
                is_natural_person=excluded.is_natural_person,
                asset_holding_company=excluded.asset_holding_company,
                luxury_buyer_signal=excluded.luxury_buyer_signal,
                hni_trust_score=excluded.hni_trust_score,
                discovered_emails=COALESCE(excluded.discovered_emails, buyer_leads.discovered_emails),
                document_authors=COALESCE(excluded.document_authors, buyer_leads.document_authors),
                impressum_url=COALESCE(excluded.impressum_url, buyer_leads.impressum_url),
                last_news_check=COALESCE(excluded.last_news_check, buyer_leads.last_news_check),
                score_components_json=COALESCE(excluded.score_components_json, buyer_leads.score_components_json),
                evidence_ids_json=COALESCE(excluded.evidence_ids_json, buyer_leads.evidence_ids_json),
                contradicting_evidence_json=COALESCE(excluded.contradicting_evidence_json, buyer_leads.contradicting_evidence_json),
                missing_evidence_json=COALESCE(excluded.missing_evidence_json, buyer_leads.missing_evidence_json),
                discovery_keywords_json=excluded.discovery_keywords_json,
                data_source=COALESCE(NULLIF(buyer_leads.data_source, ''), excluded.data_source)
            """,
            std_rows,
        )
        if pres_rows:
            conn.executemany(
                """
            INSERT INTO buyer_leads (
                register_nr, firmenname, geschaeftsfuehrer, rechtsform, sitz, registergericht,
                liquidity_score, liquidity_score_json, quelle_url, entdeckt_am, zuletzt_aktualisiert,
                website, telefon, email, unternehmensgegenstand, stammkapital_eur, ansprechpartner,
                ansprechpartner_hash,
                luxury_score, luxury_signals, confidence, entity_type, insolvenz_flag,
                olf_tier, ba_intent_score,
                exit_value_eur, exit_event, company_affiliation, role, hinweis, entity_subtype, risk_score,
                is_natural_person, asset_holding_company, luxury_buyer_signal, hni_trust_score,
                discovered_emails, document_authors, impressum_url, last_news_check,
                score_components_json, evidence_ids_json, contradicting_evidence_json, missing_evidence_json,
                discovery_keywords_json, data_source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(register_nr) DO UPDATE SET
                firmenname=excluded.firmenname,
                geschaeftsfuehrer=COALESCE(excluded.geschaeftsfuehrer, buyer_leads.geschaeftsfuehrer),
                rechtsform=excluded.rechtsform,
                sitz=excluded.sitz,
                registergericht=excluded.registergericht,
                liquidity_score=COALESCE(NULLIF(excluded.liquidity_score, 0.0), buyer_leads.liquidity_score),
                liquidity_score_json=buyer_leads.liquidity_score_json,
                quelle_url=excluded.quelle_url,
                zuletzt_aktualisiert=excluded.zuletzt_aktualisiert,
                website=COALESCE(excluded.website, buyer_leads.website),
                telefon=COALESCE(excluded.telefon, buyer_leads.telefon),
                email=COALESCE(excluded.email, buyer_leads.email),
                unternehmensgegenstand=COALESCE(excluded.unternehmensgegenstand, buyer_leads.unternehmensgegenstand),
                stammkapital_eur=COALESCE(excluded.stammkapital_eur, buyer_leads.stammkapital_eur),
                ansprechpartner=COALESCE(excluded.ansprechpartner, buyer_leads.ansprechpartner),
                ansprechpartner_hash=COALESCE(excluded.ansprechpartner_hash, buyer_leads.ansprechpartner_hash),
                luxury_score=COALESCE(NULLIF(excluded.luxury_score, 0.0), buyer_leads.luxury_score),
                luxury_signals=excluded.luxury_signals,
                confidence=COALESCE(NULLIF(excluded.confidence, 0.0), buyer_leads.confidence),
                entity_type=excluded.entity_type,
                insolvenz_flag=excluded.insolvenz_flag,
                olf_tier=CASE WHEN excluded.insolvenz_flag = 1 THEN NULL ELSE buyer_leads.olf_tier END,
                ba_intent_score=COALESCE(NULLIF(excluded.ba_intent_score, 0.0), buyer_leads.ba_intent_score),
                exit_value_eur=excluded.exit_value_eur,
                exit_event=excluded.exit_event,
                company_affiliation=excluded.company_affiliation,
                role=excluded.role,
                hinweis=buyer_leads.hinweis,
                entity_subtype=excluded.entity_subtype,
                risk_score=COALESCE(excluded.risk_score, buyer_leads.risk_score),
                is_natural_person=excluded.is_natural_person,
                asset_holding_company=excluded.asset_holding_company,
                luxury_buyer_signal=excluded.luxury_buyer_signal,
                hni_trust_score=excluded.hni_trust_score,
                discovered_emails=COALESCE(excluded.discovered_emails, buyer_leads.discovered_emails),
                document_authors=COALESCE(excluded.document_authors, buyer_leads.document_authors),
                impressum_url=COALESCE(excluded.impressum_url, buyer_leads.impressum_url),
                last_news_check=COALESCE(excluded.last_news_check, buyer_leads.last_news_check),
                score_components_json=buyer_leads.score_components_json,
                evidence_ids_json=buyer_leads.evidence_ids_json,
                contradicting_evidence_json=buyer_leads.contradicting_evidence_json,
                missing_evidence_json=buyer_leads.missing_evidence_json,
                discovery_keywords_json=excluded.discovery_keywords_json,
                data_source=COALESCE(NULLIF(buyer_leads.data_source, ''), excluded.data_source)
            """,
                pres_rows,
            )
        conn.commit()
    return len(sql_rows)


def _build_hni(
    c: CompanyRecord,
    liq: LiquidityScore,
    matches: list[str],
    hni: HNIProfile,
) -> HNIProfile:
    """Aktualisiert HNI-Basis; ``confidence`` setzt ausschließlich der ``ConfidenceAggregator``."""
    sources: list[str] = ["handelsregister", "bundesanzeiger"]
    if matches:
        sources.append("homeowner")
    for s in hni.sources:
        if s and s not in sources:
            sources.append(s)
    return hni.model_copy(
        update={
            "name": c.firmenname,
            "register_nr": c.register_nr,
            "liquidity_score": float(liq.score),
            "property_matches": matches,
            "kontakt_name": hni.kontakt_name,
            "kontakt_email": hni.kontakt_email,
            "kontakt_telefon": hni.kontakt_telefon,
            "sources": sorted(sources),
        }
    )


def _apply_impressum(h: HNIProfile, imp: ImpressumData | None, c: CompanyRecord) -> HNIProfile:
    """Kontaktfelder und Impressum-URL aus ``ImpressumData`` bzw. Firmendaten."""
    if imp is None:
        return h.model_copy(
            update={
                "kontakt_telefon": c.telefon or h.kontakt_telefon,
                "kontakt_email": c.email or h.kontakt_email,
            }
        )
    return h.model_copy(
        update={
            "kontakt_name": imp.ansprechpartner or c.geschaeftsfuehrer or h.kontakt_name,
            "kontakt_email": imp.email or c.email or h.kontakt_email,
            "kontakt_telefon": imp.telefon or c.telefon or h.kontakt_telefon,
            "impressum_url": imp.impressum_url or h.impressum_url,
        }
    )


def run_pipeline(cfg: DiscoveryV3Config) -> list[HNIProfile]:
    """
    Führt die v3-Pipeline aus und liefert die (ggf. gefilterten) HNI-Profile in Memory.

    Führt ggf. SQLite- und Google-Sheet-Ausgaben aus, je nach ``cfg.dry_run``/``output``.
    """
    from run_discovery_v2 import (
        ensure_discovery_v2_schema,
    )  # lokal, um Zirkel zu vermeiden

    db_path = get_buyer_leads_db_path()
    if not cfg.dry_run:
        ensure_discovery_v2_schema(db_path)
        ensure_buyer_leads_hni_profile_columns(db_path)
    if not cfg.skip_insolvenz and not cfg.dry_run:
        ensure_insolvenz_leads_table(db_path)

    cr_settings = (get_settings().get("cross_reference") or {}) or {}
    hpath = str(cfg.homeowner_file.resolve()) if cfg.homeowner_file else ""
    cr_cfg = CrossReferenceConfig(
        homeowner_db_path=str(cr_settings.get("homeowner_db_path") or hpath or ""),
        fuzzy_name_threshold=int(cr_settings.get("fuzzy_name_threshold", 85)),
        score_bonus=int(cr_settings.get("score_bonus", 30)),
    )
    adapter = HomeownerAdapter()
    h_listings: list = []
    if cfg.homeowner_file and cfg.homeowner_file.is_file():
        h_listings = adapter.load(cfg.homeowner_file)
    l_dicts = adapter.to_property_match_input(h_listings) if h_listings else None
    cr = CrossReferenceMatcher(cr_cfg, listings=l_dicts)

    hr = HandelsregisterClient()
    ba = BundesanzeigerClient(page_limit=cfg.ba_page_limit)
    sc_liq = LiquidityScorer()
    lux = LuxuryScorer()
    insol_leads: list[InsolvenzLead] = []
    insol_set: set[str] = set()
    if not cfg.skip_insolvenz:
        from legal_osint_tracker.sources.insolvenz_client import InsolvenzClient
        from run_discovery_v2 import upsert_insolvenz_leads

        insol_leads = InsolvenzClient().get_recent_berlin()
        if not cfg.dry_run and insol_leads:
            upsert_insolvenz_leads(db_path, insol_leads, dry_run=False)
        insol_set = _insolvenz_name_set(insol_leads)

    enrich = not cfg.skip_enrichment
    impress: ImpressumScraper | None = (
        ImpressumScraper() if (enrich and not cfg.skip_impressum) else None
    )
    company_list = hr.search_companies(
        cfg.schlagwort,
        bundesland=cfg.bundesland,
        max_results=cfg.max_results,
    )
    # Discovery-Provenance dieses Runs (ein Keyword pro Run; Merge/DB
    # vereinen ueber Runs hinweg). "" = keine Provenance (nie erfinden).
    run_keyword = normalize_discovery_keyword(cfg.schlagwort)
    state_path: Path | None = None
    run_uuid = ""
    processed_set: set[str] = set()
    if not cfg.dry_run:
        state_path = _discovery_state_path()
        state_path.parent.mkdir(parents=True, exist_ok=True)
        if cfg.resume and state_path.is_file():
            try:
                prev = json.loads(state_path.read_text(encoding="utf-8"))
                processed_set = {str(x) for x in (prev.get("processed") or [])}
                run_uuid = str(prev.get("run_id") or "").strip() or str(uuid.uuid4())
                logger.info(
                    "Discovery v3: Resume-State gefunden unter %s (%d bereits verarbeitete register_nr).",
                    state_path,
                    len(processed_set),
                )
            except (json.JSONDecodeError, OSError):
                run_uuid = str(uuid.uuid4())
                logger.warning(
                    "Discovery v3: Resume-State unter %s nicht lesbar — Neustart.",
                    state_path,
                )
        else:
            run_uuid = str(uuid.uuid4())
            if cfg.resume:
                logger.info(
                    "Discovery v3: kein Resume-State unter %s (--resume ohne Datei).",
                    state_path,
                )
            else:
                logger.info(
                    "Discovery v3: State-Datei für Fortschritt %s (ohne --resume: kein Überspringen).",
                    state_path,
                )
        company_list = [x for x in company_list if x.register_nr not in processed_set]
    all_raw = " ".join(x.raw_text for x in h_listings) if h_listings else ""

    out_profiles: list[HNIProfile] = []
    to_db: list[Any] = []  # tuple[CompanyRecord, float, str, HNIProfile, int, int, str, str]

    # Pre-loop: Baukultur (batch, 1x/Tag), Lobbyregister, StartupMonitor Instanzen
    baukultur_companies: set[str] = set()
    if cfg.include_baukultur and not cfg.dry_run:
        try:
            bau = BaukulturCrawler()
            bau_projects = bau.fetch_projects()
            for proj in bau_projects[:50]:
                for name in (proj.bauherr, proj.architekt, *proj.investoren):
                    if name:
                        baukultur_companies.add(name.lower())
            bau_status = bau.source_status()
            if baukultur_companies:
                logger.info("Baukultur: %d beteiligte Firmen geladen.", len(baukultur_companies))
            elif not bau_status["healthy"]:
                logger.warning(
                    "Baukultur Pre-Fetch %s: %s",
                    bau_status["status"],
                    bau_status["error"],
                )
            else:
                logger.info("Baukultur: 0 relevante Projekte (Quelle erreichbar).")
        except Exception as exc:
            logger.warning("Baukultur Pre-Fetch unerwartet fehlgeschlagen: %s", exc)

    lr_crawler: LobbyregisterCrawler | None = None
    if cfg.include_lobbyregister and not cfg.dry_run:
        lr_crawler = LobbyregisterCrawler()

    sm_crawler: StartupMonitorCrawler | None = None
    if cfg.include_startup_monitor and not cfg.dry_run:
        sm_crawler = StartupMonitorCrawler()

    for c in _iter_companies(company_list, processed_set=frozenset(processed_set)):
        d = hr.get_company_details(c.quelle_url) or {}
        c = c.model_copy(
            update={
                "geschaeftsfuehrer": d.get("geschaeftsfuehrer") or c.geschaeftsfuehrer,
                "unternehmensgegenstand": d.get("unternehmensgegenstand")
                or c.unternehmensgegenstand,
                "stammkapital_eur": d.get("stammkapital_eur")
                if d.get("stammkapital_eur") is not None
                else c.stammkapital_eur,
            }
        )
        if cfg.skip_ba:
            announcements = []
            ba_blob = ""
            intent = BAIntentAnalyzer().analyze("", c.firmenname)
            liq = LiquidityScore(
                firmen_id=str(c.register_nr or c.firmenname),
                score=0.0,
                komponenten=ScoreKomponenten(
                    kapitalerhoehung_detected=False,
                    kapitalerhoehung_summe=0.0,
                    gesellschafterwechsel_detected=False,
                    presse_exit_signal=False,
                    anzahl_meldungen_12m=0,
                ),
                letzte_aktivitaet=None,
                berechnet_am=datetime.now(UTC),
            )
        else:
            announcements = ba.get_reports(c.firmenname)
            ba_blob = " ".join(f"{(a.volltext_snippet or '')} {a.kategorie}" for a in announcements)
            intent = BAIntentAnalyzer().analyze(ba_blob, c.firmenname)
            liq = sc_liq.score(c, announcements)
        in_ins = (c.firmenname or "").strip().lower() in insol_set

        hni0 = HNIProfile(
            entity_type="juristische_person",
            name=c.firmenname,
            register_nr=c.register_nr,
            liquidity_score=float(liq.score),
            insolvenz_flag=in_ins,
            liquidity_source="bundesanzeiger",
            has_ma_listing=False,
            # Discovery-Provenance: Das Such-Keyword, das diesen Lead
            # erzeugte (Merge/DB bilden spaeter die Vereinigung).
            discovery_keywords=([run_keyword] if run_keyword else []),
        )
        imp: ImpressumData | None = None
        c2: CompanyRecord = c
        if impress is not None:
            imp = impress.find_and_scrape(c.firmenname, c.website)
            u: dict[str, str | None] = {}
            if imp.telefon:
                u["telefon"] = imp.telefon
            if imp.email:
                u["email"] = imp.email
            if imp.ansprechpartner:
                imp_p = impressum_for_persistence(imp)
                if imp_p.ansprechpartner_hash:
                    u["ansprechpartner_hash"] = imp_p.ansprechpartner_hash
                u["ansprechpartner"] = None
            if imp.website and not c.website:
                u["website"] = imp.website
            if imp.impressum_url:
                u["impressum_url"] = imp.impressum_url
            c2 = c.model_copy(update=u) if u else c
        hni0 = _apply_impressum(hni0, imp, c2)

        # Telefon-Fallback: Gelbe Seiten, Telefonbuch, Firmenwissen
        if not (c2.telefon or "").strip():
            fb = fallback_telefon(str(c2.firmenname), str(c2.sitz or ""))
            if fb:
                c2 = c2.model_copy(update={"telefon": fb})
                hni0 = hni0.model_copy(update={"kontakt_telefon": fb})

        matches: list[str] = []
        gfn = c2.geschaeftsfuehrer or c2.firmenname
        for hl in h_listings:
            if cr.match_person(
                gfn,
                f"{hl.address_raw or ''} {hl.bezirk or ''}",
                hl.kontakt_telefon or "",
            ):
                if hl.url:
                    matches.append(hl.url)

        listing_lux = f"{c2.sitz or ''} {all_raw}".strip()
        company_addr = f"{c2.sitz or ''} {(c2.unternehmensgegenstand or '')}".strip()
        hni0 = lux.score(hni0, listing_lux, company_address=company_addr)
        hni0 = _build_hni(c2, liq, matches, hni0)
        hni0 = hni0.model_copy(update={"ba_intent_score": float(intent.intent_score)})
        if intent.intent_score > 0.3:
            hni0 = hni0.model_copy(
                update={"sources": list(dict.fromkeys([*hni0.sources, "ba_intent"]))}
            )
        hni0 = ConfidenceAggregator().aggregate(hni0, intent)
        _emit_score_debug(c2.firmenname, len(announcements), hni0, cfg)

        # Person Detection: Natural person? Asset holding?
        _NATURAL_PERSON_RE = {"GbR", "PartG", "e.K.", "Einzelunternehmen"}
        _ASSET_HOLDING_TERMS = (
            "vermoegensverwaltung",
            "asset management",
            "family office",
            "vermögensverwaltung",
            "holding",
        )
        rf = (c2.rechtsform or "").strip()
        fn = (c2.firmenname or "").strip().lower()
        is_nat = 1 if rf in _NATURAL_PERSON_RE or not rf else 0
        is_asset = 1 if any(t in fn for t in _ASSET_HOLDING_TERMS) else 0

        if is_nat:
            logger.info(
                "NATURAL PERSON: %s (%s) — HNI per Definition (persoenliche Haftung).",
                c2.firmenname,
                rf,
            )
        if is_asset:
            logger.info(
                "ASSET HOLDING: %s — Vermoegensverwaltende GmbH, UBO empfohlen.",
                c2.firmenname,
            )

        # UBO Search: Transparenzregister nach wirtschaftlich Berechtigten
        ubo_records = 0
        if cfg.include_ubo and not cfg.dry_run:
            try:
                from legal_osint_tracker.crawlers.transparenzregister import (
                    TransparenzregisterCrawler,
                )

                ubo_crawler = TransparenzregisterCrawler()
                ubos = ubo_crawler.search_ubo(str(c2.register_nr or ""), str(c2.firmenname))
                if ubos:
                    import sqlite3 as _sql

                    _conn = _sql.connect(str(db_path))
                    for u in ubos:
                        _conn.execute(
                            "INSERT INTO ubo (company_name, register_nr, ubo_name, ubo_share, "
                            "ubo_residence_city, ubo_nationality, source_url, found_at) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                u.company_name,
                                u.register_nr,
                                u.ubo_name,
                                u.ubo_share,
                                u.ubo_residence_city,
                                u.ubo_nationality,
                                u.source_url,
                                u.found_at.isoformat() if getattr(u, "found_at", None) else "",
                            ),
                        )
                        ubo_records += 1
                    _conn.commit()
                    _conn.close()
                    logger.info(
                        "UBO: %d wirtschaftlich Berechtigte fuer %s gefunden.",
                        ubo_records,
                        c2.firmenname,
                    )
            except Exception:
                logger.debug("UBO-Suche fehlgeschlagen fuer %s", c2.firmenname)

        # HR-Bekanntmachungen: Gesellschafterlisten aus Handelsregister-PDFs
        gesellschafter_count = 0
        if cfg.include_hr_bekanntmachungen and not cfg.dry_run:
            try:
                from legal_osint_tracker.crawlers.handelsregister_bekanntmachungen import (
                    HRBekanntmachungenCrawler,
                )

                hr_crawler = HRBekanntmachungenCrawler()
                gesellschafter = hr_crawler.search_gesellschafter(
                    str(c2.register_nr or ""), str(c2.firmenname)
                )
                if gesellschafter:
                    import sqlite3 as _sql

                    _conn = _sql.connect(
                        str(get_buyer_leads_db_path())
                        if cfg.output != "sheets"
                        else Path("buyer_leads.db")
                    )
                    for g in gesellschafter:
                        _conn.execute(
                            "INSERT INTO gesellschafter "
                            "(company_name, register_nr, name, anteil, einlage, quelle_url, gefunden_am) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (
                                str(c2.firmenname),
                                str(c2.register_nr or ""),
                                g.name,
                                g.anteil,
                                g.einlage,
                                g.quelle_url,
                                g.gefunden_am,
                            ),
                        )
                        gesellschafter_count += 1
                    _conn.commit()
                    _conn.close()
                    logger.info(
                        "HR-BKM: %d Gesellschafter fuer %s gefunden.",
                        gesellschafter_count,
                        c2.firmenname,
                    )
            except Exception:
                logger.debug("HR-Bekanntmachungen fehlgeschlagen fuer %s", c2.firmenname)

        # LinkedIn Dork: GF-Profile via site:linkedin.com/in/ DDG-Suche
        if cfg.include_linkedin and not cfg.dry_run:
            try:
                from legal_osint_tracker.crawlers.linkedin_dork import (
                    LinkedInDorkCrawler,
                )

                gf_name = str(c2.geschaeftsfuehrer or "")
                li_crawler = LinkedInDorkCrawler()
                profiles = li_crawler.search_gf(gf_name, str(c2.firmenname))
                if profiles:
                    import sqlite3 as _sql

                    _conn = _sql.connect(
                        str(get_buyer_leads_db_path())
                        if cfg.output != "sheets"
                        else Path("buyer_leads.db")
                    )
                    for lp in profiles:
                        _conn.execute(
                            "INSERT INTO linkedin_profiles "
                            "(company_name, register_nr, gf_name, profil_url, position, found_at) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (
                                str(c2.firmenname),
                                str(c2.register_nr or ""),
                                gf_name,
                                lp.profil_url,
                                lp.position,
                                lp.found_at,
                            ),
                        )
                    _conn.commit()
                    _conn.close()
                    logger.info(
                        "LinkedIn: %d Profile fuer %s gefunden.",
                        len(profiles),
                        c2.firmenname,
                    )
                    time.sleep(10.0)
            except Exception:
                logger.debug("LinkedIn Dork fehlgeschlagen fuer %s", c2.firmenname)

        # EmailHarvester: Zusaetzliche E-Mails via DDG-Suche
        discovered_emails = ""
        if cfg.include_harvest_emails and not cfg.dry_run:
            try:
                from scripts.external.theharvester_wrapper import EmailHarvester

                harvester = EmailHarvester()
                results = harvester.harvest(
                    str(c2.firmenname),
                    str(getattr(c2, "website", "") or ""),
                    max_results=5,
                )
                emails_found = [r.email for r in results if r.email]
                if emails_found:
                    discovered_emails = ", ".join(emails_found[:3])
                    logger.info(
                        "EMAILS: %d gefunden fuer %s — %s",
                        len(emails_found),
                        c2.firmenname,
                        discovered_emails[:60],
                    )
            except Exception:
                logger.debug("EmailHarvester fehlgeschlagen fuer %s", c2.firmenname)

        # Metagoofil: PDF-Metadaten (Autoren) von Firmenwebsite
        document_authors = ""
        if cfg.include_extract_metadata and not cfg.dry_run:
            try:
                from scripts.external.metagoofil_wrapper import MetadataExtractor

                extractor = MetadataExtractor()
                metas = extractor.extract_from_website(str(c2.website or ""), str(c2.firmenname))
                authors = [m.author for m in metas if m.author]
                if authors:
                    document_authors = ", ".join(authors[:5])
                    logger.info(
                        "METAGOOFIL: %d Autoren fuer %s gefunden",
                        len(authors),
                        c2.firmenname,
                    )
            except Exception:
                logger.debug("Metagoofil fehlgeschlagen fuer %s", c2.firmenname)

        # Palantir Enrichment: Negativ-News (Risiko) + Graph (Netzwerk)
        # Backlog #27 + #26:
        #   - risk_score_for_upsert: None wenn News NICHT gescannt (COALESCE erhaelt bestehend).
        #   - last_news_check_iso: None wenn nicht gescannt, sonst now-ISO.
        #   - Auch bei RSS-Fehler: last_news_check wird gesetzt (signalisiert "wir haben
        #     geschaut"), risk_score bleibt None (kein Ueberschreiben eines evtl. bestehenden).
        risk_score_for_upsert: Optional[float] = None
        last_news_check_iso: Optional[str] = None
        if cfg.include_negative_news and not cfg.dry_run:
            try:
                news_crawler = _get_news_crawler()
                articles = news_crawler.fetch_for_company(c2.firmenname)
                risk_score_for_upsert = float(company_risk_score(articles))
                hni0 = hni0.model_copy(update={"risk_score": risk_score_for_upsert})
                last_news_check_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
                if risk_score_for_upsert > 0.3:
                    logger.warning(
                        "RISIKO: %s risk_score=%.2f (%d Artikel)",
                        c2.firmenname,
                        risk_score_for_upsert,
                        len(articles),
                    )
            except Exception:
                logger.debug("Negativ-News fehlgeschlagen fuer %s", c2.firmenname)
                # Backlog #26: Auch bei Fehlern last_news_check setzen (sichtbares Signal).
                # risk_score_for_upsert bleibt None, damit COALESCE existing erhaelt.
                last_news_check_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

        if cfg.enable_graph and not cfg.dry_run:
            try:
                graph = _get_company_graph()
                n_gf = graph.extract_and_add_gf(
                    {
                        "register_nr": c2.register_nr,
                        "geschaeftsfuehrer": c2.geschaeftsfuehrer or "",
                    }
                )
                if n_gf > 0:
                    logger.info(
                        "Graph: %d GF-Knoten fuer %s hinzugefuegt.",
                        n_gf,
                        c2.firmenname,
                    )
            except Exception:
                logger.debug("Graph-Add fehlgeschlagen fuer %s", c2.firmenname)

        # Q1: Bundesstiftung Baukultur — Projektbeteiligung (>10M EUR, Berlin, Pre-Fetch)
        baukultur_flag = (
            1 if (baukultur_companies and str(c2.firmenname).lower() in baukultur_companies) else 0
        )
        if baukultur_flag:
            logger.info("BAUKULTUR: %s an Grossprojekt beteiligt.", c2.firmenname)

        # Q4: Lobbyregister Bundestag — Interessenbereiche
        lobby_data = ""
        if lr_crawler is not None:
            try:
                lobby_records = lr_crawler.search(str(c2.firmenname))
                if lobby_records:
                    import json as _json

                    lobby_data = _json.dumps(
                        [
                            {"org": r.organization_name, "interests": r.interests}
                            for r in lobby_records[:3]
                        ],
                        ensure_ascii=False,
                        default=str,
                    )
                    logger.info(
                        "LOBBYREGISTER: %d Eintraege fuer %s",
                        len(lobby_records),
                        c2.firmenname,
                    )
            except Exception:
                logger.debug("Lobbyregister fehlgeschlagen fuer %s", c2.firmenname)

        # Q5: Startup Monitor — Finanzierungsrunden, Berlin-Bezug
        if sm_crawler is not None:
            try:
                startups = sm_crawler.search(str(c2.firmenname))
                if startups:
                    logger.info(
                        "STARTUP-MONITOR: %d Matches fuer %s (%.0f EUR letzte Runde)",
                        len(startups),
                        c2.firmenname,
                        startups[0].last_funding_eur or 0,
                    )
            except Exception:
                logger.debug("Startup-Monitor fehlgeschlagen fuer %s", c2.firmenname)

        # Real-Time Sheet Upsert: JEDER HNI SOFORT ins Sheet — kein verlorenes Signal.
        if cfg.real_time_sheet and not cfg.dry_run:
            try:
                upsert_single_hni(
                    hni0,
                    sheet_title=cfg.sheet_title,
                    correlation_id=run_uuid,
                )
            except Exception:
                logger.exception(
                    "Real-time Sheet-Upsert fehlgeschlagen fuer %s — Pipeline laeuft weiter.",
                    c2.firmenname,
                )
        s_json = _score_to_json(liq)
        out_profiles.append(hni0)
        to_db.append(
            (
                c2,
                liq.score,
                s_json,
                hni0,
                is_nat,
                is_asset,
                discovered_emails,
                document_authors,
                risk_score_for_upsert,
                last_news_check_iso,
                # Skip-BA/Fast: kein Scoring in diesem Run — Bestand erhalten.
                bool(cfg.skip_ba),
            )
        )
        if not cfg.dry_run and state_path is not None:
            processed_set.add(c.register_nr)
            state_body = {
                "run_id": run_uuid,
                "last_register_nr": c.register_nr,
                "processed": sorted(processed_set),
                "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            }
            state_path.write_text(json.dumps(state_body), encoding="utf-8")

    combined: list[HNIProfile] = list(out_profiles)
    if cfg.include_exits:
        for event in ExitCrawler().fetch(max_items=100):
            founders = event.founders or [event.company_name]
            tel_e = ""
            if enrich and event.article_url.startswith("http"):
                try:
                    r = requests.get(
                        event.article_url,
                        timeout=18,
                        headers={
                            "User-Agent": "LegalOSINT-ExitEnrich/1.0",
                        },
                    )
                    if r.ok:
                        tel_e = extract_phone_robust(r.text) or ""
                except Exception:
                    tel_e = ""
            for founder in founders:
                exp = HNIProfile(
                    entity_type="natuerliche_person",
                    entity_subtype="HNWI",
                    name=founder,
                    company_affiliation=event.company_name,
                    exit_value_eur=event.exit_value_eur,
                    exit_event=f"{event.exit_type}: {event.acquirer or 'unbekannt'}",
                    role="Gründer",
                    sources=[event.article_url],
                    luxury_score=_exit_luxury_score(event),
                    confidence=_exit_confidence(event),
                    kontakt_telefon=tel_e or None,
                )
                combined.append(exp)
    if cfg.include_foundations:
        for fc in FoundationCrawler().fetch():
            combined.append(
                HNIProfile(
                    entity_type="natuerliche_person",
                    entity_subtype="HNWI/Stiftung",
                    name=fc.name,
                    role=fc.role,
                    company_affiliation=fc.organization,
                    kontakt_telefon=fc.kontakt_telefon,
                    sources=[fc.source_url],
                    confidence=0.50,
                    luxury_score=0.30,
                )
            )
    merged = _merge_hni_by_register(combined)
    hg = HinweisGenerator()
    with_hinweis = [p.model_copy(update={"hinweis": hg.generate(p)}) for p in merged]
    if cfg.include_northdata and enrich:
        nd = NorthDataCrawler()
        logger.info("NorthData: Starte Suche fuer %d Profile...", len(with_hinweis))
        for p in with_hinweis:
            if p.entity_type != "juristische_person":
                continue
            try:
                _ = nd.fetch_and_persist(
                    p.name,
                    str(p.register_nr or ""),
                    sitz="",
                    db_path=str(db_path),
                )
            except Exception:
                logger.debug("NorthData fehlgeschlagen fuer %s", p.name)

    min_f = _filter_by_min_score(with_hinweis, cfg.min_score)
    min_f2 = _filter_by_confidence_floor(min_f, float(cfg.min_confidence))
    tw = OLFClassifier().classify_batch(min_f2)
    final = [x[0] for x in tw]
    if cfg.dry_run:
        for p in final:
            tier = p.olf_tier or "—"
            typ = HinweisGenerator.get_typ(p)
            tel = p.kontakt_telefon or ""
            htxt = (p.hinweis or "").replace("\n", " ")[:120]
            print(
                f"[{tier}] {p.name} | {typ} | Confidence: {p.confidence:.2f} | Tel: {tel} | Hinweis: {htxt}",
                file=sys.stderr,
                flush=True,
            )
        return final
    out_sql = cfg.output in ("sqlite", "both", "all")
    out_sh = cfg.output in ("sheets", "both", "all")
    out_olf = cfg.output in ("olf", "all")
    if out_sql:
        ensure_buyer_leads_hni_profile_columns(db_path)
        to_write: list[
            Any
        ] = []  # tuple[CompanyRecord, float, str, HNIProfile, int, int, str, str, float|None, str|None, bool, str|None]
        if final:
            final_keys = {_profile_merge_key(p) for p in final}
            for row in to_db:
                mk = _profile_merge_key(row[3])
                if mk not in final_keys:
                    continue
                p_hni = next((p for p in final if _profile_merge_key(p) == mk), row[3])
                # Optionen (is_nat/is_asset/Emails/Autoren/risk/news/preserve)
                # aus der Loop-Zeile uebernehmen — sonst wuerden sie still auf
                # Defaults fallen (z. B. risk_score-Verlust, preserve-Verlust).
                to_write.append((row[0], row[1], row[2], p_hni) + tuple(row[4:]))
            for p in final:
                if p.entity_type != "natuerliche_person":
                    continue
                mk = _profile_merge_key(p)
                if any(_profile_merge_key(row[3]) == mk for row in to_db):
                    continue
                reg = (p.register_nr or "").strip() or (
                    "NP-" + hashlib.sha256(f"{p.name}|{p.sources}".encode()).hexdigest()[:26]
                )
                stub = CompanyRecord(
                    firmenname=p.name,
                    register_nr=reg,
                    rechtsform="",
                    sitz="",
                    registergericht="",
                    status="unbekannt",
                    letzte_eintragung_datum=None,
                    quelle_url=(p.sources[0] if p.sources else "https://placeholder.invalid/np"),
                    abfrage_timestamp=datetime.now(UTC),
                )
                pj = p.model_copy(update={"register_nr": reg})
                # Natuerliche Personen stammen aus Exit-/Foundation-Crawlern
                # (nie aus der HR-Keyword-Suche): stabile Marke statt Default.
                if (p.entity_subtype or "") == "HNWI/Stiftung":
                    stub_source = "foundation"
                elif p.exit_event:
                    stub_source = "exit"
                else:
                    stub_source = "sonstige_quellen"
                to_write.append((stub, 0.0, "{}", pj, 1, 0, "", "", None, None, False, stub_source))
        upsert_buyer_leads_v3(db_path, to_write, dry_run=False)
    if out_sh:
        gsh = get_settings().get("google_sheets") or {}
        sheet = str(
            (
                gsh.get("leads_worksheet")
                or (get_settings().get("sheets") or {}).get("leads_tab")
                or "Leads"
            )
        )
        if sheet:
            from export_to_sheets import run_export

            try:
                _ = run_export(
                    sheet,
                    float(cfg.min_score),
                    update_only=False,
                    configure_logging=False,
                )
            except Exception:
                logger.warning(
                    "Legacy-Export fehlgeschlagen (Sheet-Name statt ID?) — Chad-Export uebernimmt."
                )
        # Chad Backup: Alle finalen HNIs ins neue Sheet-Format schreiben.
        sid = get_spreadsheet_id()
        if sid and final and cfg.sheet_title:
            try:
                batch_upsert_hni_to_sheet(
                    final,
                    spreadsheet_id=str(sid),
                    sheet_title=cfg.sheet_title,
                    correlation_id=run_uuid,
                )
                logger.info(
                    "Chad Final-Export: %d HNIs nach Sheet '%s'.",
                    len(final),
                    cfg.sheet_title,
                )
            except Exception:
                logger.exception("Chad Final-Export fehlgeschlagen.")
    if out_olf:
        sid = get_spreadsheet_id()
        if sid:
            OLFExporter().export(tw, str(sid))
        else:
            logger.warning("OLF-Export: keine Spreadsheet-ID — OLF-Tab übersprungen.")
    if not cfg.dry_run and state_path is not None and state_path.is_file():
        dest = state_path.with_name(f"discovery_v3_state_{run_uuid}_done.json")
        if dest.exists():
            dest.unlink()
        state_path.rename(dest)
    return final


def _parse() -> DiscoveryV3Config:
    p = argparse.ArgumentParser(description="Discovery v3: HR+BA+Luxus+HNI → DB/Sheet")
    ddef = get_discovery_settings()
    p.add_argument("--schlagwort", required=True)
    p.add_argument(
        "--homeowner-file",
        type=Path,
        default=None,
        help="CSV/JSONL Homeowner-Scraper-Output",
    )
    p.add_argument("--min-score", type=float, default=float(ddef["default_min_score"]))
    p.add_argument(
        "--min-confidence",
        type=float,
        default=float(ddef["default_min_confidence"]),
        help="Untere Grenze für Confidence vor OLF (aus settings discovery.*)",
    )
    p.add_argument(
        "--debug-scores",
        action="store_true",
        help="Stderr: [SCORE]-Blöcke je Firma (Kalibrierung)",
    )
    p.add_argument("--max-results", type=int, default=50)
    p.add_argument("--skip-insolvenz", action="store_true")
    p.add_argument("--skip-impressum", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument(
        "--output",
        choices=("sqlite", "sheets", "both", "olf", "all"),
        default="both",
    )
    p.add_argument("--bundesland", default="Berlin")
    p.add_argument("--ba-page-limit", type=int, default=1)
    p.add_argument("--include-exits", action="store_true")
    p.add_argument("--include-foundations", action="store_true")
    p.add_argument("--include-northdata", action="store_true")
    p.add_argument(
        "--include-baukultur",
        action="store_true",
        help="Bundesstiftung Baukultur (1x/Tag)",
    )
    p.add_argument("--include-lobbyregister", action="store_true", help="Lobbyregister Bundestag")
    p.add_argument(
        "--include-startup-monitor",
        action="store_true",
        help="Deutscher Startup Monitor",
    )
    p.add_argument(
        "--include-negative-news",
        action="store_true",
        help="Negativ-News RSS-Scanner (Risiko-Indikator)",
    )
    p.add_argument(
        "--enable-graph",
        action="store_true",
        help="Kùzu Graph-DB mit Netzwerkanalyse aktivieren",
    )
    p.add_argument(
        "--graph-depth",
        type=int,
        default=DEFAULT_GRAPH_DEPTH,
        help="Graph-Traversal-Tiefe (Default: 2 Hops)",
    )
    p.add_argument(
        "--include-ubo",
        action="store_true",
        help="Transparenzregister UBO-Abfrage (wirtschaftlich Berechtigte)",
    )
    p.add_argument(
        "--harvest-emails",
        action="store_true",
        help="EmailHarvester: DDG-Suche nach alternativen Firmen-E-Mails",
    )
    p.add_argument(
        "--extract-metadata",
        action="store_true",
        help="Metagoofil: PDF-Metadaten (Autoren) von Firmenwebseite extrahieren",
    )
    p.add_argument(
        "--include-hr-bekanntmachungen",
        action="store_true",
        help="HR-Bekanntmachungen: Gesellschafterlisten aus Handelsregister-PDFs parsen",
    )
    p.add_argument(
        "--include-linkedin",
        action="store_true",
        help="LinkedIn Dork: GF-Profile via site:linkedin.com/in/ DDG-Suche",
    )
    p.add_argument("--skip-enrichment", action="store_true")
    p.add_argument(
        "--fast",
        action="store_true",
        help="Fast Mode: Ueberspringt BA, UBO, HR-BKM, LinkedIn, Emails, Metagoofil (nur HR+Impressum)",
    )
    p.add_argument(
        "--skip-ba",
        action="store_true",
        help="Bundesanzeiger ueberspringen (Playwright-Flaschenhals)",
    )
    p.add_argument(
        "--resume",
        action="store_true",
        help="State aus DISCOVERY_STATE_PATH / data/discovery_v3_state.json: bereits verarbeitete register_nr überspringen",
    )
    p.add_argument(
        "--real-time-sheet",
        action="store_true",
        help="Sofortiger Sheet-Upsert nach jedem HNI (nicht erst am Ende).",
    )
    p.add_argument(
        "--sheet-title",
        default=DEFAULT_SHEET_TITLE,
        help="Name des Worksheet-Tabs fuer Echtzeit-Upsert (default: HNI_Leads)",
    )
    a = p.parse_args()
    cfg = DiscoveryV3Config(
        schlagwort=a.schlagwort,
        homeowner_file=Path(a.homeowner_file) if a.homeowner_file else None,
        min_score=a.min_score,
        max_results=a.max_results,
        skip_insolvenz=bool(a.skip_insolvenz),
        dry_run=bool(a.dry_run),
        output=a.output,
        bundesland=a.bundesland,
        ba_page_limit=a.ba_page_limit,
        skip_impressum=bool(a.skip_impressum),
        include_exits=bool(a.include_exits),
        include_foundations=bool(a.include_foundations),
        include_northdata=bool(a.include_northdata),
        include_baukultur=bool(a.include_baukultur),
        include_lobbyregister=bool(a.include_lobbyregister),
        include_startup_monitor=bool(a.include_startup_monitor),
        include_negative_news=bool(a.include_negative_news),
        enable_graph=bool(a.enable_graph),
        graph_depth=int(a.graph_depth),
        include_ubo=bool(a.include_ubo),
        include_harvest_emails=bool(a.harvest_emails),
        include_extract_metadata=bool(a.extract_metadata),
        include_hr_bekanntmachungen=bool(a.include_hr_bekanntmachungen),
        include_linkedin=bool(a.include_linkedin),
        skip_enrichment=bool(a.skip_enrichment),
        min_confidence=float(a.min_confidence),
        debug_scores=bool(a.debug_scores),
        resume=bool(a.resume),
        real_time_sheet=bool(a.real_time_sheet),
        sheet_title=str(a.sheet_title).strip(),
        fast_mode=bool(a.fast),
        skip_ba=bool(a.skip_ba),
    )
    # Fast Mode: alle optionalen Enrichment-Quellen ausschalten
    if cfg.fast_mode:
        cfg = DiscoveryV3Config(
            schlagwort=cfg.schlagwort,
            homeowner_file=cfg.homeowner_file,
            min_score=cfg.min_score,
            max_results=cfg.max_results,
            skip_insolvenz=cfg.skip_insolvenz,
            dry_run=cfg.dry_run,
            output=cfg.output,
            bundesland=cfg.bundesland,
            ba_page_limit=cfg.ba_page_limit,
            skip_impressum=cfg.skip_impressum,
            include_exits=False,
            include_foundations=False,
            include_northdata=False,
            include_baukultur=False,
            include_lobbyregister=False,
            include_startup_monitor=False,
            include_negative_news=False,
            enable_graph=False,
            graph_depth=2,
            include_ubo=False,
            include_harvest_emails=False,
            include_extract_metadata=False,
            include_hr_bekanntmachungen=False,
            include_linkedin=False,
            skip_enrichment=True,
            min_confidence=cfg.min_confidence,
            debug_scores=cfg.debug_scores,
            resume=cfg.resume,
            real_time_sheet=cfg.real_time_sheet,
            sheet_title=cfg.sheet_title,
            fast_mode=True,
            skip_ba=True,
        )
    if cfg.dry_run and cfg.real_time_sheet:
        raise ValueError(
            "--dry-run und --real-time-sheet sind nicht kombinierbar. "
            "Dry-Run schreibt NICHTS ins Sheet."
        )
    return cfg


def main() -> int:
    from legal_osint_tracker.logging_setup import (
        ensure_project_file_logging,
        set_correlation_id,
    )

    cid = set_correlation_id()
    ensure_project_file_logging()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logger.info("[%s] Discovery v3: Starte Pipeline.", cid)
    c = _parse()
    r = run_pipeline(c)
    if c.dry_run:
        for p in r:
            print(p.model_dump_json(indent=2, exclude_none=True), flush=True)
    logger.info("[%s] Fertig: %d HNI-Profile (nach Filtern/OLF).", cid, len(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
