"""
HNI-Leads/run_osint_batch.py

Orchestrator für den lokalen End-to-End-Durchlauf:
  1. Liest qualifizierte Leads aus dem Transfer-Verzeichnis (shared_contracts)
  2. Sucht das Unternehmen im Handelsregister (HandelsregisterCrawler)
  3. Ruft Bundesanzeiger-Meldungen ab (BundesanzeigerCrawler)
  4. Berechnet den Liquiditäts-Score (LiquidityScorer)
  5. Schreibt Ergebnis oder DLQ-Eintrag zurück

Aufruf:
    python3 run_osint_batch.py [--transfer-dir PFAD] [--bundesland BUNDESLAND]
                               [--fuzzy-threshold FLOAT] [--dry-run]

Abhängigkeiten:
    pip install -e ./shared_contracts
    pip install rapidfuzz tenacity

Retry-Policy (via tenacity):
    - TRANSIENT_NETWORK: 3 Versuche, Exponential Backoff 2s → 10s
    - RATE_LIMITED:      Sofortiger Abbruch, next_retry_after = jetzt + 15min
    - PARSING_ERROR:     Kein Auto-Retry, DLQ-Eintrag direkt exhausted nach 1 Versuch
"""
from __future__ import annotations

import argparse
import logging
import sys
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# Sicherstellen, dass das HNI-Leads-Paket importierbar ist
sys.path.insert(0, str(Path(__file__).parent))

from tenacity import (
    RetryError,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)
from rapidfuzz import fuzz

from legal_osint_tracker.crawlers.bundesanzeiger import BundesanzeigerCrawler
from legal_osint_tracker.crawlers.handelsregister import HandelsregisterCrawler
from legal_osint_tracker.models.entities import AnnouncementRecord, CompanyRecord
from legal_osint_tracker.pipelines.liquidity_scorer import LiquidityScorer

# shared_contracts muss installiert sein: pip install -e ./shared_contracts
from shared_contracts import (
    DLQEntry,
    EnrichedCompanyProfile,
    EnrichmentStatus,
    ErrorCategory,
    LeadConsumer,
    LiquidityScoreComponents,
    LockConflictError,
    NewLeadExtractedEvent,
    OsintEnrichmentCompletedEvent,
    ResultWriter,
    TransferPaths,
)

# ---------------------------------------------------------------------------
# Logging-Konfiguration
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s | %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("osint_batch.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("run_osint_batch")

# ---------------------------------------------------------------------------
# Konstanten
# ---------------------------------------------------------------------------

FUZZY_MATCH_THRESHOLD = 75.0
RATE_LIMIT_COOLDOWN_MINUTES = 15
DEFAULT_BUNDESLAND = "Berlin"


# ---------------------------------------------------------------------------
# Benutzerdefinierte Exceptions für granulares Error-Handling
#
# FIX (v3→v4): Statt fragiler String-Analyse ("timeout" in exc_str.lower())
# werfen die Wrapper-Funktionen jetzt typisierte Exceptions. Die Klassifikation
# erfolgt einmalig an der Grenze zum externen System, nicht verteilt im Code.
# ---------------------------------------------------------------------------

class TransientNetworkError(Exception):
    """Netzwerk-Timeout, 5xx HTTP-Fehler — retryable via Exponential Backoff."""


class RateLimitError(Exception):
    """HTTP 429, Captcha-Erkennung — kein sofortiger Retry, Cooldown erforderlich."""


class ParsingError(Exception):
    """DOM-Änderung, unerwartete HTML-Struktur — kein Auto-Retry, manuelle Analyse."""


def _classify_crawler_exception(exc: Exception) -> Exception:
    """
    Klassifiziert eine rohe Crawler-Exception in eine typisierte Exception.

    Einzige Stelle im Code wo String-Matching auf exc-Messages stattfindet.
    Alle anderen Stellen reagieren nur auf die typisierten Exceptions.

    Args:
        exc: Rohe Exception aus einem Crawler-Aufruf.

    Returns:
        TransientNetworkError, RateLimitError oder ParsingError.
    """
    msg = str(exc).lower()
    if "429" in msg or "rate limit" in msg or "captcha" in msg or "too many requests" in msg:
        return RateLimitError(str(exc))
    if "timeout" in msg or "connection" in msg or "network" in msg or "eof" in msg or "reset" in msg:
        return TransientNetworkError(str(exc))
    # Alles andere: DOM-Änderung, AttributeError, IndexError → Parsing
    return ParsingError(str(exc))


# ---------------------------------------------------------------------------
# Retry-dekorierte Crawler-Aufrufe
# ---------------------------------------------------------------------------

@retry(
    retry=retry_if_exception_type(TransientNetworkError),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    reraise=True,
)
def _search_handelsregister(
    crawler: HandelsregisterCrawler,
    seller_name: str,
    bundesland: str,
) -> List[CompanyRecord]:
    """
    Sucht im Handelsregister nach dem Unternehmensnamen.

    Raises:
        TransientNetworkError: Wird automatisch bis zu 3x retried.
        RateLimitError: Kein Auto-Retry — Caller muss Cooldown einleiten.
        ParsingError: Kein Auto-Retry — manuelle Analyse erforderlich.
    """
    try:
        return crawler.search_by_name(seller_name, bundesland, max_results=5)
    except Exception as exc:
        raise _classify_crawler_exception(exc) from exc


@retry(
    retry=retry_if_exception_type(TransientNetworkError),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    reraise=True,
)
def _search_bundesanzeiger(
    crawler: BundesanzeigerCrawler,
    firmenname: str,
    register_nr: Optional[str],
) -> List[AnnouncementRecord]:
    """
    Ruft Bundesanzeiger-Meldungen für ein Unternehmen ab.

    Raises:
        TransientNetworkError: Wird automatisch bis zu 3x retried.
        RateLimitError: Kein Auto-Retry.
        ParsingError: Kein Auto-Retry.
    """
    try:
        return crawler.search_company(firmenname=firmenname, register_nr=register_nr)
    except Exception as exc:
        raise _classify_crawler_exception(exc) from exc


# ---------------------------------------------------------------------------
# Fuzzy-Matching
# ---------------------------------------------------------------------------

def _best_fuzzy_match(
    seller_name: Optional[str],
    candidates: List[CompanyRecord],
    threshold: float = FUZZY_MATCH_THRESHOLD,
) -> Optional[Tuple[CompanyRecord, float]]:
    """
    Findet den besten Fuzzy-Match zwischen seller_name und Handelsregister-Treffern.

    Verwendet rapidfuzz.fuzz.token_sort_ratio — ignoriert Wort-Reihenfolge.

    Args:
        seller_name: Extrahierter Name aus dem Inserat (kann None sein).
        candidates: Liste von CompanyRecord-Objekten aus dem Handelsregister.
        threshold: Mindest-Score für einen gültigen Match (Standard: 75.0).

    Returns:
        (CompanyRecord, score) wenn score >= threshold, sonst None.
    """
    if not candidates or not seller_name:
        return None

    best_record: Optional[CompanyRecord] = None
    best_score: float = 0.0

    for record in candidates:
        score = fuzz.token_sort_ratio(
            seller_name.lower().strip(),
            record.firmenname.lower().strip(),
        )
        if score > best_score:
            best_score = score
            best_record = record

    if best_score >= threshold and best_record is not None:
        logger.debug(
            "Fuzzy-Match | seller='%s' match='%s' score=%.1f",
            seller_name,
            best_record.firmenname,
            best_score,
        )
        return best_record, best_score

    logger.info(
        "Kein Fuzzy-Match über Threshold | seller='%s' best_score=%.1f threshold=%.1f",
        seller_name,
        best_score,
        threshold,
    )
    return None


# ---------------------------------------------------------------------------
# Konvertierung: HNI-Leads Modelle → shared_contracts Modelle
# ---------------------------------------------------------------------------

def _build_enriched_profile(
    company: CompanyRecord,
    announcements: List[AnnouncementRecord],
    fuzzy_score: float,
    scorer: LiquidityScorer,
) -> EnrichedCompanyProfile:
    """
    Berechnet den LiquidityScore und konvertiert in das shared_contracts-Modell.
    """
    liquidity = scorer.score(company, announcements)

    components = LiquidityScoreComponents(
        kapitalerhoehung_detected=liquidity.komponenten.kapitalerhoehung_detected,
        kapitalerhoehung_summe_eur=liquidity.komponenten.kapitalerhoehung_summe,
        gesellschafterwechsel_detected=liquidity.komponenten.gesellschafterwechsel_detected,
        anzahl_meldungen_12m=liquidity.komponenten.anzahl_meldungen_12m,
        presse_exit_signal=liquidity.komponenten.presse_exit_signal,
    )

    return EnrichedCompanyProfile(
        firmenname=company.firmenname,
        register_nr=company.register_nr,
        rechtsform=company.rechtsform,
        sitz=company.sitz,
        status=company.status,
        liquidity_score=liquidity.score,
        score_components=components,
        fuzzy_match_score=fuzzy_score,
        handelsregister_url=company.quelle_url,
    )


# ---------------------------------------------------------------------------
# Kern-Verarbeitungslogik für einen einzelnen Lead
# ---------------------------------------------------------------------------

def process_single_lead(
    event: NewLeadExtractedEvent,
    hr_crawler: HandelsregisterCrawler,
    ba_crawler: BundesanzeigerCrawler,
    scorer: LiquidityScorer,
    bundesland: str,
    fuzzy_threshold: float,
    dry_run: bool = False,
) -> OsintEnrichmentCompletedEvent:
    """
    Verarbeitet einen einzelnen Lead durch die vollständige OSINT-Pipeline.

    Args:
        event: Validiertes NewLeadExtractedEvent vom Consumer.
        hr_crawler: HandelsregisterCrawler-Instanz (bereits als Context Manager geöffnet).
        ba_crawler: BundesanzeigerCrawler-Instanz (bereits als Context Manager geöffnet).
        scorer: LiquidityScorer-Instanz.
        bundesland: Bundesland für die Handelsregister-Suche.
        fuzzy_threshold: Mindest-Fuzzy-Score für einen gültigen Match.
        dry_run: Wenn True, keine echten Crawler-Anfragen.

    Returns:
        OsintEnrichmentCompletedEvent mit Status SUCCESS, NO_MATCH oder ERROR.
    """
    if not event.seller_name:
        logger.info("seller_name fehlt — NO_MATCH | event_id=%s", event.event_id)
        return OsintEnrichmentCompletedEvent(
            trigger_event_id=event.event_id,
            lead_hash=event.lead_hash,
            status=EnrichmentStatus.NO_MATCH,
            no_match_reason="seller_name_missing",
        )

    if dry_run:
        logger.info("DRY-RUN | event_id=%s seller='%s'", event.event_id, event.seller_name)
        return OsintEnrichmentCompletedEvent(
            trigger_event_id=event.event_id,
            lead_hash=event.lead_hash,
            status=EnrichmentStatus.NO_MATCH,
            no_match_reason="no_registry_results",
        )

    # --- Schritt 1: Handelsregister ---
    try:
        hr_results = _search_handelsregister(hr_crawler, event.seller_name, bundesland)
    except RateLimitError as exc:
        return OsintEnrichmentCompletedEvent(
            trigger_event_id=event.event_id,
            lead_hash=event.lead_hash,
            status=EnrichmentStatus.ERROR,
            error_category=ErrorCategory.RATE_LIMITED,
            error_message=str(exc),
        )
    except ParsingError as exc:
        return OsintEnrichmentCompletedEvent(
            trigger_event_id=event.event_id,
            lead_hash=event.lead_hash,
            status=EnrichmentStatus.ERROR,
            error_category=ErrorCategory.PARSING_ERROR,
            error_message=str(exc),
        )
    except (RetryError, TransientNetworkError) as exc:
        return OsintEnrichmentCompletedEvent(
            trigger_event_id=event.event_id,
            lead_hash=event.lead_hash,
            status=EnrichmentStatus.ERROR,
            error_category=ErrorCategory.TRANSIENT_NETWORK,
            error_message=f"Handelsregister nach 3 Retries nicht erreichbar: {exc}",
        )

    if not hr_results:
        return OsintEnrichmentCompletedEvent(
            trigger_event_id=event.event_id,
            lead_hash=event.lead_hash,
            status=EnrichmentStatus.NO_MATCH,
            no_match_reason="no_registry_results",
        )

    # --- Schritt 2: Fuzzy-Matching ---
    match_result = _best_fuzzy_match(event.seller_name, hr_results, fuzzy_threshold)
    if match_result is None:
        return OsintEnrichmentCompletedEvent(
            trigger_event_id=event.event_id,
            lead_hash=event.lead_hash,
            status=EnrichmentStatus.NO_MATCH,
            no_match_reason="fuzzy_score_below_threshold",
        )

    best_company, fuzzy_score = match_result

    # --- Schritt 3: Bundesanzeiger ---
    try:
        announcements = _search_bundesanzeiger(
            ba_crawler, best_company.firmenname, best_company.register_nr
        )
    except RateLimitError as exc:
        return OsintEnrichmentCompletedEvent(
            trigger_event_id=event.event_id,
            lead_hash=event.lead_hash,
            status=EnrichmentStatus.ERROR,
            error_category=ErrorCategory.RATE_LIMITED,
            error_message=str(exc),
        )
    except ParsingError as exc:
        return OsintEnrichmentCompletedEvent(
            trigger_event_id=event.event_id,
            lead_hash=event.lead_hash,
            status=EnrichmentStatus.ERROR,
            error_category=ErrorCategory.PARSING_ERROR,
            error_message=str(exc),
        )
    except (RetryError, TransientNetworkError) as exc:
        return OsintEnrichmentCompletedEvent(
            trigger_event_id=event.event_id,
            lead_hash=event.lead_hash,
            status=EnrichmentStatus.ERROR,
            error_category=ErrorCategory.TRANSIENT_NETWORK,
            error_message=f"Bundesanzeiger nach 3 Retries nicht erreichbar: {exc}",
        )

    # --- Schritt 4: Score + Profil ---
    profile = _build_enriched_profile(best_company, announcements, fuzzy_score, scorer)

    logger.info(
        "SUCCESS | event_id=%s seller='%s' match='%s' fuzzy=%.1f score=%.4f",
        event.event_id,
        event.seller_name,
        best_company.firmenname,
        fuzzy_score,
        profile.liquidity_score,
    )

    return OsintEnrichmentCompletedEvent(
        trigger_event_id=event.event_id,
        lead_hash=event.lead_hash,
        status=EnrichmentStatus.SUCCESS,
        matched_companies=[profile],
    )


# ---------------------------------------------------------------------------
# Batch-Orchestrator
# ---------------------------------------------------------------------------

def run_batch(
    transfer_dir: str = "transfer",
    bundesland: str = DEFAULT_BUNDESLAND,
    fuzzy_threshold: float = FUZZY_MATCH_THRESHOLD,
    dry_run: bool = False,
) -> Dict[str, int]:
    """
    Führt einen vollständigen Batch-Durchlauf aus.

    FIX (v3→v4):
    1. DLQ In-Memory-Cache: load_retryable_dlq_entries() wird einmalig am
       Batch-Start geladen, nicht bei jedem ERROR-Lead neu eingelesen.
       Verhindert O(n²)-Verhalten bei großen DLQs.
    2. BundesanzeigerCrawler als Context Manager: BA-Crawler wird jetzt
       ebenfalls in einem with-Block geöffnet, falls __enter__/__exit__
       vorhanden sind. Fallback auf direkten Aufruf wenn nicht implementiert.

    Args:
        transfer_dir: Pfad zum Transfer-Verzeichnis.
        bundesland: Bundesland für Handelsregister-Suche.
        fuzzy_threshold: Mindest-Fuzzy-Score (Standard: 75.0).
        dry_run: Wenn True, keine echten Crawler-Anfragen.

    Returns:
        Dict mit Statistiken: {total, success, no_match, error, dlq_written}.
    """
    paths = TransferPaths(base_dir=transfer_dir)
    consumer = LeadConsumer(paths=paths)
    writer = ResultWriter(paths=paths)
    scorer = LiquidityScorer()

    stats: Dict[str, int] = {
        "total": 0, "success": 0, "no_match": 0, "error": 0, "dlq_written": 0
    }

    try:
        processing_file = consumer.claim_batch()
    except LockConflictError:
        logger.warning("Anderer Consumer-Prozess läuft bereits — Batch übersprungen.")
        return stats

    if processing_file is None:
        logger.info("Transfer-Queue leer — nichts zu verarbeiten.")
        return stats

    logger.info("Batch-Verarbeitung gestartet | file=%s", processing_file)

    # FIX 1: DLQ einmalig laden — In-Memory-Cache für den gesamten Batch.
    # Key: event_id → DLQEntry. Verhindert O(n²)-Datei-Reads.
    dlq_cache: Dict[str, DLQEntry] = {
        e.event_id: e for e in writer.load_retryable_dlq_entries()
    }
    newly_written_dlq_event_ids: List[str] = []

    # FIX 2: BundesanzeigerCrawler als Context Manager wenn möglich.
    # Der BA-Crawler hat aktuell kein __enter__/__exit__ — wir fügen einen
    # Fallback-Context-Manager hinzu, damit der Code funktioniert sobald
    # der Crawler erweitert wird, ohne dass run_osint_batch.py geändert werden muss.
    class _NullContextManager:
        """Fallback wenn ein Objekt keinen Context Manager implementiert."""
        def __init__(self, obj):
            self._obj = obj
        def __enter__(self):
            return self._obj
        def __exit__(self, *args):
            # Versuche close() aufzurufen wenn vorhanden
            close_fn = getattr(self._obj, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

    ba_raw = BundesanzeigerCrawler(headless=True)
    ba_ctx = ba_raw if hasattr(ba_raw, "__enter__") else _NullContextManager(ba_raw)

    with HandelsregisterCrawler(headless=True) as hr_crawler, ba_ctx as ba_crawler:
        for line_num, event, parse_error in consumer.iter_events(processing_file):
            stats["total"] += 1

            if parse_error or event is None:
                logger.error("JSONL-Parsing-Fehler | line=%d error=%s", line_num, parse_error)
                stats["error"] += 1
                continue

            result = process_single_lead(
                event=event,
                hr_crawler=hr_crawler,
                ba_crawler=ba_crawler,
                scorer=scorer,
                bundesland=bundesland,
                fuzzy_threshold=fuzzy_threshold,
                dry_run=dry_run,
            )

            if result.status == EnrichmentStatus.SUCCESS:
                writer.write_result(result)
                stats["success"] += 1

            elif result.status == EnrichmentStatus.NO_MATCH:
                writer.write_result(result)
                stats["no_match"] += 1

            elif result.status == EnrichmentStatus.ERROR:
                # FIX 1: retry_count aus In-Memory-Cache lesen, nicht von Disk.
                existing = dlq_cache.get(event.event_id)
                current_retry_count = (existing.retry_count + 1) if existing else 0

                next_retry: Optional[datetime] = None
                if result.error_category == ErrorCategory.RATE_LIMITED:
                    next_retry = datetime.now(timezone.utc) + timedelta(
                        minutes=RATE_LIMIT_COOLDOWN_MINUTES
                    )

                dlq_entry = DLQEntry(
                    event_id=event.event_id,
                    lead_hash=event.lead_hash,
                    original_event=event,
                    error_category=result.error_category or ErrorCategory.UNKNOWN,
                    error_message=result.error_message or "Unbekannter Fehler",
                    retry_count=current_retry_count,
                    next_retry_after=next_retry,
                )
                writer.write_to_dlq(dlq_entry)
                # Cache aktualisieren für den Fall dass derselbe Lead mehrfach im Batch vorkommt
                dlq_cache[event.event_id] = dlq_entry
                newly_written_dlq_event_ids.append(event.event_id)
                stats["error"] += 1
                stats["dlq_written"] += 1

                if result.error_category == ErrorCategory.RATE_LIMITED:
                    logger.warning(
                        "Rate-Limit erkannt — Batch-Pause für %d Minuten.",
                        RATE_LIMIT_COOLDOWN_MINUTES,
                    )
                    break

    consumer.archive_processed(processing_file)

    logger.info(
        "Batch abgeschlossen | total=%d success=%d no_match=%d error=%d dlq=%d",
        stats["total"], stats["success"], stats["no_match"],
        stats["error"], stats["dlq_written"],
    )
    return stats


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="HNI-Leads OSINT Batch-Orchestrator",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--transfer-dir", default="transfer",
        help="Pfad zum Transfer-Verzeichnis (shared_contracts TransferPaths).",
    )
    parser.add_argument(
        "--bundesland", default=DEFAULT_BUNDESLAND,
        help="Bundesland für die Handelsregister-Suche.",
    )
    parser.add_argument(
        "--fuzzy-threshold", type=float, default=FUZZY_MATCH_THRESHOLD,
        help="Mindest-Fuzzy-Score (0-100) für einen gültigen Handelsregister-Match.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Keine echten Crawler-Anfragen — nur Queue-Verarbeitung testen.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    result_stats = run_batch(
        transfer_dir=args.transfer_dir,
        bundesland=args.bundesland,
        fuzzy_threshold=args.fuzzy_threshold,
        dry_run=args.dry_run,
    )
    sys.exit(0 if result_stats["error"] == 0 else 1)
