"""
Zentrale Orchestrierung: Crawler → Kùzu → Scoring → Google Sheets.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from legal_osint_tracker.config.config_loader import (
    get_buyer_leads_db_path,
    get_kuzu_reset_graph,
    merge_settings_for_pipeline,
)
from legal_osint_tracker.crawlers.bundesanzeiger import run as bundesanzeiger_run
from legal_osint_tracker.crawlers.dub_crawler import DUBCrawler
from legal_osint_tracker.crawlers.exit_crawler import ExitCrawler
from legal_osint_tracker.crawlers.foundation_crawler import FoundationCrawler
from legal_osint_tracker.crawlers.nexxt_change_crawler import NexxtChangeCrawler
from legal_osint_tracker.logging_setup import ensure_project_file_logging
from legal_osint_tracker.models.entities import CompanyRecord, PressArticle
from legal_osint_tracker.models.kuzu_connector import KuzuConnector
from legal_osint_tracker.pipelines.cross_reference import CrossReferenceConfig, CrossReferenceMatcher
from legal_osint_tracker.pipelines.graph_builder import GraphBuilder
from legal_osint_tracker.pipelines.ma_listing_filter import nexxt_listing_passes_filter, nexxt_listing_sort_key
from legal_osint_tracker.pipelines.lead_sheet import (
    _company_record_from_kuzu,
    dashboard_sheet_sync,
    enrich_leads_recommendations,
    export_person_leads,
)
from legal_osint_tracker.pipelines.liquidity_scorer import LiquidityScorer
from legal_osint_tracker.sources.northdata_client import NorthDataClient

logger = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    bundesanzeiger_companies: int = 0
    dub_listings: int = 0
    nexxt_listings: int = 0
    companies_upserted: int = 0
    listings_upserted: int = 0
    liquidity_scored: int = 0
    sheet_leads_synced: bool = False
    neu_leads_marked: int = 0
    sheet_companies_synced: int = 0
    sheet_ma_listings_synced: int = 0
    demo_rows_tagged: int = 0
    person_leads_exported: int = 0
    enrich_rows_updated: int = 0
    errors: List[str] = field(default_factory=list)


def run_full_pipeline(config: Optional[Dict[str, Any]] = None) -> PipelineResult:
    """
    Orchestriert die gesamte Pipeline:
    1. Bundesanzeiger-Crawl → CompanyRecords
    2. DUB-Crawl → MAListingRecords
    3. Graph-Build (Firmen, Listings → KùzuDB)
    4. Liquidity-Scoring (Firmen-Level)
    5. Cross-Reference mit Homeowner-DB (im Scoring berücksichtigt)
    6. Personen-Aggregation (Sheet „Personen-Leads“)
    7. Property-Matching (Sheet-Spalten)
    8. Sheet-Export (Batch: Kùzu → Leads inkl. Dashboard-Felder)
    """
    ensure_project_file_logging()
    cfg = merge_settings_for_pipeline(config)
    res = PipelineResult()
    src = cfg.get("sources") or {}
    ba_en = (src.get("bundesanzeiger") or {}).get("enabled", True)
    dub_en = (src.get("dub") or {}).get("enabled", True)
    dub_cfg = src.get("dub") or {}
    min_kauf = float(dub_cfg.get("min_kaufpreis", 500_000))
    sc = cfg.get("scraping") or {}
    dub_delay = float(dub_cfg.get("request_delay_seconds", sc.get("default_delay_seconds", 3.0)))
    dub_retries = int(dub_cfg.get("max_retries", sc.get("max_retries", 3)))

    companies: List[CompanyRecord] = []
    if ba_en:
        try:
            companies = bundesanzeiger_run(max_pages=2)
            res.bundesanzeiger_companies = len(companies)
            for ex in companies[:3]:
                logger.info(
                    "Pipeline BA-Stichprobe Finanzen: %r umsatz_eur=%s eigenkapital_eur=%s",
                    ex.firmenname,
                    ex.umsatz_eur,
                    ex.eigenkapital_eur,
                )
        except Exception as e:
            msg = f"Bundesanzeiger: {e}"
            logger.exception(msg)
            res.errors.append(msg)

    listings = []
    if dub_en:
        try:
            dub_crawler = DUBCrawler(delay_seconds=dub_delay, max_retries=dub_retries)
            nexxt_crawler = NexxtChangeCrawler(delay_seconds=dub_delay, max_retries=dub_retries)
            dub_raw = dub_crawler.crawl()
            nexxt_raw = nexxt_crawler.crawl()
            nexxt_filtered = [x for x in nexxt_raw if nexxt_listing_passes_filter(x)]
            nexxt_filtered.sort(key=nexxt_listing_sort_key)
            logger.info(
                "Nexxt-change: %d gecrawlt, %d nach Luxus-/Preis-Filter, Sortierung Investor/Preis",
                len(nexxt_raw),
                len(nexxt_filtered),
            )
            res.dub_listings = len(dub_raw)
            res.nexxt_listings = len(nexxt_filtered)
            listings = dub_raw + nexxt_filtered

            def _listing_passes_price(lst) -> bool:
                q = (lst.quelle_url or "").lower()
                if "nexxt-change" in q:
                    return True
                if lst.listing_typ == "Nachfolge":
                    return True
                return (lst.kaufpreis_max or lst.kaufpreis_min or 0) >= min_kauf

            listings = [x for x in listings if _listing_passes_price(x)]
        except Exception as e:
            msg = f"DUB: {e}"
            logger.exception(msg)
            res.errors.append(msg)

    db_path = (cfg.get("kuzu") or {}).get("db_path", "./data/kuzu")
    gs = cfg.get("google_sheets") or {}
    leads_tab = gs.get("leads_worksheet") or "Leads"
    person_tab = gs.get("personen_leads_worksheet") or "Personen-Leads"

    try:
        reset_g = get_kuzu_reset_graph(cfg)
        with KuzuConnector(db_path, reset_graph=reset_g) as db:
            gb = GraphBuilder(db)
            for c in companies:
                gb.upsert_company(c)
            res.companies_upserted = len(companies)
            for lst in listings:
                gb.upsert_ma_listing(lst)
            res.listings_upserted = len(listings)

            if src.get("include_exits"):
                try:
                    for event in ExitCrawler().fetch(max_items=100):
                        dom = urlparse(event.article_url).netloc or "exit-rss"
                        pub = event.published_at.date() if event.published_at else date.today()
                        art = PressArticle(
                            titel=(event.company_name or "Exit")[:500],
                            quelle=dom,
                            publikationsdatum=pub,
                            url=event.article_url,
                            snippet=(event.raw_text or "")[:1000],
                            firmen_kandidaten=[event.company_name] if event.company_name else [],
                            betrag_eur=event.exit_value_eur,
                            exit_signal_score=0.5,
                        )
                        gb.upsert_press_signal(art)
                except Exception as e:
                    msg = f"ExitCrawler: {e}"
                    logger.exception(msg)
                    res.errors.append(msg)

            if src.get("include_foundations"):
                try:
                    fc_list = FoundationCrawler().fetch()
                    logger.info(
                        "FoundationCrawler: %d Kontakte geladen (analog v3; kein zusätzlicher Kùzu-Write).",
                        len(fc_list),
                    )
                except Exception as e:
                    msg = f"FoundationCrawler: {e}"
                    logger.exception(msg)
                    res.errors.append(msg)

            if src.get("include_northdata"):
                nd_key = (
                    str(src.get("northdata_api_key") or "").strip()
                    or os.environ.get("NORTHDATA_API_KEY", "").strip()
                )
                if not nd_key:
                    logger.warning(
                        "North Data: kein API-Key (sources.northdata_api_key / NORTHDATA_API_KEY) — überspringe."
                    )
                else:
                    nd = NorthDataClient(api_key=nd_key)
                    for c in companies:
                        _ = nd.search(c.firmenname)

            try:
                n_sync = db.sync_company_lead_columns_from_buyer_leads_sqlite(
                    get_buyer_leads_db_path()
                )
                if n_sync:
                    logger.info(
                        "Kùzu: %d buyer_leads-Zeilen für Company-Felder (olf_tier, liquidity_score, ba_intent_score) verarbeitet.",
                        n_sync,
                    )
            except Exception:
                logger.exception("SQLite→Kùzu Company-Felder-Sync fehlgeschlagen")

            neo_rows = db.run(
                """
                MATCH (c:Company)
                RETURN c.firmenname AS firmenname,
                       c.register_nr AS register_nr,
                       c.sitz AS sitz,
                       c.liquiditaet_score AS liquiditaet_score,
                       c.status AS status,
                       c.rechtsform AS rechtsform,
                       c.registergericht AS registergericht,
                       c.bilanzsumme_eur AS bilanzsumme_eur,
                       c.eigenkapital_eur AS eigenkapital_eur,
                       c.umsatz_eur AS umsatz_eur,
                       c.gewinn_verlust_eur AS gewinn_verlust_eur,
                       c.quelle_url AS quelle_url,
                       c.geschaeftsfuehrer AS geschaeftsfuehrer
                LIMIT 5000
                """,
                {},
            )
            cr_cfg = cfg.get("cross_reference") or {}
            cr_matcher = CrossReferenceMatcher(
                CrossReferenceConfig(
                    homeowner_db_path=str(cr_cfg.get("homeowner_db_path", "") or ""),
                    fuzzy_name_threshold=int(cr_cfg.get("fuzzy_name_threshold", 85)),
                    score_bonus=int(cr_cfg.get("score_bonus", 30)),
                )
            )
            scorer = LiquidityScorer(cfg.get("liquidity_scoring"))
            for d in neo_rows:
                company = _company_record_from_kuzu(d)
                cr_hit = cr_matcher.match_person(company.firmenname, company.sitz, "")
                score = scorer.score(company, [], cross_reference_hit=cr_hit)
                gb.upsert_liquidity_score(score)
                res.liquidity_scored += 1
    except Exception as e:
        msg = f"Kùzu/Graph/Scoring: {e}"
        logger.exception(msg)
        res.errors.append(msg)
        return res

    try:
        sync_res = dashboard_sheet_sync(leads_tab, kuzu_db_path=db_path)
        res.neu_leads_marked = sync_res.neu_marked
        res.sheet_companies_synced = sync_res.companies_synced
        res.sheet_ma_listings_synced = sync_res.ma_listings_synced
        res.demo_rows_tagged = sync_res.demo_rows_tagged
        res.sheet_leads_synced = True
    except Exception as e:
        msg = f"dashboard_sheet_sync: {e}"
        logger.exception(msg)
        res.errors.append(msg)

    try:
        res.person_leads_exported = export_person_leads(
            person_sheet_title=person_tab,
            kuzu_db_path=db_path,
        )
    except Exception as e:
        msg = f"export_person_leads: {e}"
        logger.exception(msg)
        res.errors.append(msg)

    try:
        res.enrich_rows_updated = enrich_leads_recommendations(leads_tab)
    except Exception as e:
        msg = f"enrich_leads_recommendations: {e}"
        logger.exception(msg)
        res.errors.append(msg)

    return res
