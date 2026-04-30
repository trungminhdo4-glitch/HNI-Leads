"""
Diagnose-Skript: Testet Crawler einzeln mit detailliertem Logging.
Aufruf: python -m scripts.diagnose_crawlers
"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import contextmanager

from legal_osint_tracker.config.config_loader import get_settings
from legal_osint_tracker.config.proxy import load_proxy_config
from legal_osint_tracker.crawlers.bundesanzeiger import BundesanzeigerCrawler
from legal_osint_tracker.crawlers.dub_crawler import DUBCrawler
from legal_osint_tracker.crawlers.nexxt_change_crawler import NexxtChangeCrawler

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
log = logging.getLogger("diagnose")


@contextmanager
def _temporary_proxy_enabled(enabled: bool):
    prev = os.environ.get("PROXY_ENABLED")
    os.environ["PROXY_ENABLED"] = "true" if enabled else "false"
    try:
        yield
    finally:
        if prev is None:
            os.environ.pop("PROXY_ENABLED", None)
        else:
            os.environ["PROXY_ENABLED"] = prev


def test_bundesanzeiger(use_proxy: bool = False, headless: bool = False) -> int:
    log.info("=== BUNDESANZEIGER (proxy=%s, headless=%s) ===", use_proxy, headless)
    try:
        s = get_settings()
        ba = (s.get("sources") or {}).get("bundesanzeiger") or {}
        sc = s.get("scraping") or {}
        delay = float(ba.get("request_delay_seconds", sc.get("default_delay_seconds", 3.0)))
        retries = int(ba.get("max_retries", sc.get("max_retries", 3)))
        with _temporary_proxy_enabled(use_proxy):
            crawler = BundesanzeigerCrawler(
                delay_seconds=delay,
                max_retries=retries,
                headless=headless,
                debug=not headless,
            )
            results = crawler.crawl_berlin_financial_reports(max_pages=1)
        log.info("Treffer: %d", len(results))
        for i, r in enumerate(results[:3]):
            log.info(
                "  [%d] %s | Sitz: %s | EK: %s | Umsatz: %s",
                i,
                r.firmenname,
                r.sitz,
                getattr(r, "eigenkapital_eur", "n/a"),
                getattr(r, "umsatz_eur", "n/a"),
            )
        return len(results)
    except Exception:
        log.exception("Bundesanzeiger-Crawler FEHLER")
        return 0


def test_dub(use_proxy: bool = False, headless: bool = False) -> int:
    log.info("=== DUB.de (proxy=%s, headless=%s) ===", use_proxy, headless)
    try:
        s = get_settings()
        src = (s.get("sources") or {}).get("dub") or {}
        sc = s.get("scraping") or {}
        delay = float(src.get("request_delay_seconds", sc.get("default_delay_seconds", 3.0)))
        retries = int(src.get("max_retries", sc.get("max_retries", 3)))
        with _temporary_proxy_enabled(use_proxy):
            crawler = DUBCrawler(delay_seconds=delay, max_retries=retries, headless=headless)
            results = crawler.crawl()
        log.info("Treffer: %d", len(results))
        for i, r in enumerate(results[:3]):
            log.info(
                "  [%d] %s | Standort: %s | Preis: %s-%s",
                i,
                r.titel,
                r.standort,
                r.kaufpreis_min,
                r.kaufpreis_max,
            )
        return len(results)
    except Exception:
        log.exception("DUB-Crawler FEHLER")
        return 0


def test_nexxt_change(use_proxy: bool = False) -> int:
    log.info("=== nexxt-change (proxy=%s) ===", use_proxy)
    try:
        s = get_settings()
        src = (s.get("sources") or {}).get("dub") or {}
        sc = s.get("scraping") or {}
        delay = float(src.get("request_delay_seconds", sc.get("default_delay_seconds", 3.0)))
        retries = int(src.get("max_retries", sc.get("max_retries", 3)))
        with _temporary_proxy_enabled(use_proxy):
            crawler = NexxtChangeCrawler(delay_seconds=delay, max_retries=retries)
            results = crawler.crawl()
        log.info("Treffer: %d", len(results))
        for i, r in enumerate(results[:3]):
            log.info(
                "  [%d] %s | Standort: %s | Preis: %s-%s",
                i,
                r.titel,
                r.standort,
                r.kaufpreis_min,
                r.kaufpreis_max,
            )
        return len(results)
    except Exception:
        log.exception("nexxt-change Crawler FEHLER")
        return 0


if __name__ == "__main__":
    log.info("Starte Crawler-Diagnose...")
    log.info("Proxy-Konfiguration: enabled=%s configured=%s", load_proxy_config().enabled, load_proxy_config().is_configured)

    ba_count = test_bundesanzeiger(use_proxy=False, headless=False)
    dub_count = test_dub(use_proxy=False, headless=False)
    nx_count = test_nexxt_change(use_proxy=False)

    if ba_count == 0 and dub_count == 0 and nx_count == 0:
        log.warning("ALLE Crawler liefern 0 Treffer ohne Proxy. Wiederhole mit Proxy...")
        ba_count = test_bundesanzeiger(use_proxy=True, headless=False)
        dub_count = test_dub(use_proxy=True, headless=False)
        nx_count = test_nexxt_change(use_proxy=True)

    log.info("=" * 50)
    log.info("ERGEBNIS: Bundesanzeiger=%d, DUB=%d, nexxt-change=%d", ba_count, dub_count, nx_count)

    if ba_count == 0 and dub_count == 0 and nx_count == 0:
        log.warning("ALLE Crawler liefern 0 Treffer.")
        sys.exit(1)
    sys.exit(0)
