"""Keyword-Yield: welche Discovery-Strategie erzeugt wertvolle Leads?

Kleinster deterministischer Aggregator (pure function / SQL-Read, kein ML,
kein IO ausser dem optionalen DB-Reader). Misst **DISCOVERY YIELD** —
also: Welches Keyword fand wie viele Leads welcher Qualitaet — und NICHT
Business-Kausalitaet (ein gefundenes Keyword hat keinen Mandatsabschluss
"verursacht").

Semantik:
- Ein Lead mit Keywords [A, B] zaehlt in Zeile A UND Zeile B (je 1x),
  zusaetzlich als ``shared`` markiert (Multi-Touch, keine fraktionale
  Attribution — Kausalitaet waere unbelegt).
- Gleicher Lead doppelt im Input (z. B. Doppel-Export) zaehlt pro Keyword
  nur 1x (Entity-Dedupe ueber Register-Nr/Name).
- Leads ohne Keywords landen im ``UNKNOWN``-Bucket (Legacy, kein Crash,
  kein Halluzinieren).
- DISCARD zaehlt in ``discarded``/``discard_rate``, nie in den
  Erfolgs-Zaehlern (hot/warm/qualified).
- VOLUME (unique) vs QUALITY (hot/qualified/callable) vs EFFICIENCY
  (unique_yield, nur mit Run-Stats) werden getrennt ausgewiesen.
- ``unique_yield = unique / raw_results`` braucht Run-Level-Zahlen
  (Suchergebnis-Menge pro Keyword), die historische Runs nie geloggt haben:
  ohne ``run_stats`` ist sie ``None`` (ehrlich statt erfunden).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.discovery_provenance import merge_discovery_keywords

#: Bucket fuer Leads ohne Keyword-Provenance (Legacy/UNKNOWN, kein Halluzinieren).
UNKNOWN_KEYWORD = "UNKNOWN"


@dataclass(frozen=True)
class KeywordYieldRow:
    """Yield-Kennzahlen eines Discovery-Keywords (deterministisch, erklaerbar)."""

    keyword: str
    discovered: int  # Leads mit diesem Keyword (nach Entity-Dedupe)
    unique: int  # distincte Entitaeten (== discovered nach Dedupe)
    hot: int
    warm: int
    pool: int
    discarded: int
    unclassified: int  # Tier NULL/leer/unbekannt (weder Erfolg noch DISCARD)
    callable: int  # mit Telefon (anrufbar)
    with_email: int
    shared: int  # Multi-Touch: zusaetzlich ueber andere Keywords gefunden
    avg_evidence: float  # mittlere Belegdichte (len(evidence_ids))
    hot_rate: float  # HOT / unique
    qualified_rate: float  # (HOT + WARM) / unique
    callable_rate: float  # callable / unique
    discard_rate: float  # discarded / unique
    unique_yield: float | None  # unique / raw_results (None ohne run_stats)


def _entity_key(p: HNIProfile) -> str:
    reg = (p.register_nr or "").strip()
    if reg:
        return f"reg:{reg.casefold()}"
    return f"name:{(p.name or '').strip().casefold()}"


def _tier_of(p: HNIProfile) -> str:
    return (p.olf_tier or "").strip().upper()


def _rate(numer: int, denom: int) -> float:
    if denom <= 0:
        return 0.0
    return numer / denom


def compute_keyword_yield(
    profiles: Iterable[HNIProfile],
    run_stats: Mapping[str, int] | None = None,
) -> list[KeywordYieldRow]:
    """Aggregiert Discovery-Yield pro Keyword (pure, deterministisch).

    ``run_stats`` (optional): ``{keyword: raw_results}`` aus Run-Logs —
    nur dann ist ``unique_yield`` berechenbar, sonst ``None``.

    Bucket-Schluessel ist case-insensitiv (first-seen-Schreibweise gewinnt),
    damit ``"Immobilien"`` und ``"immobilien"`` nicht zwei Zeilen bilden.

    Hinweis zur Temporalitaet: Tier/Kontaktierbarkeit/Evidence entstehen
    NACH der Discovery (Impressum/BA/Klassifikation). Yield vergleicht daher
    nur fair bei gleicher Enrichment-Tiefe — es misst, welche Discovery-Pfade
    spaeter hochwertige Leads lieferten, nicht Kausalitaet.
    """
    stats = {str(k).casefold(): v for k, v in dict(run_stats or {}).items()}
    # Entity-Dedupe zuerst (doppelter Input darf nicht doppelt zaehlen).
    seen: dict[str, HNIProfile] = {}
    for p in profiles:
        key = _entity_key(p)
        if key not in seen:
            seen[key] = p
    deduped = list(seen.values())

    buckets: dict[str, list[HNIProfile]] = {}
    display: dict[str, str] = {}
    for p in deduped:
        kws = merge_discovery_keywords(p.discovery_keywords) or [UNKNOWN_KEYWORD]
        for kw in kws:
            bucket = UNKNOWN_KEYWORD if kw == UNKNOWN_KEYWORD else kw.casefold()
            display.setdefault(bucket, kw)
            buckets.setdefault(bucket, []).append(p)

    rows: list[KeywordYieldRow] = []
    for bucket, members in buckets.items():
        kw = display[bucket]
        # Eindeutige Entitaeten je Keyword (ein Lead steht pro Keyword max. 1x drin).
        uniq: dict[str, HNIProfile] = {}
        for p in members:
            uniq.setdefault(_entity_key(p), p)
        leads = list(uniq.values())
        n = len(leads)
        hot = sum(1 for p in leads if _tier_of(p) == "HOT")
        warm = sum(1 for p in leads if _tier_of(p) == "WARM")
        pool = sum(1 for p in leads if _tier_of(p) == "POOL")
        discarded = sum(1 for p in leads if _tier_of(p) == "DISCARD")
        unclassified = n - hot - warm - pool - discarded
        call_n = sum(1 for p in leads if (p.kontakt_telefon or "").strip())
        mail_n = sum(1 for p in leads if (p.kontakt_email or "").strip())
        shared = sum(1 for p in leads if len(merge_discovery_keywords(p.discovery_keywords)) > 1)
        ev_total = sum(len(p.evidence_ids or []) for p in leads)
        raw = stats.get(bucket)
        # Unbegrenzt (kein Clamp): >1.0 signalisiert ehrlich einen veralteten
        # Nenner (z. B. Run-Stats einer Teilpopulation) statt ihn zu verstecken.
        unique_yield = (n / raw) if raw else None
        rows.append(
            KeywordYieldRow(
                keyword=kw,
                discovered=n,
                unique=n,
                hot=hot,
                warm=warm,
                pool=pool,
                discarded=discarded,
                unclassified=unclassified,
                callable=call_n,
                with_email=mail_n,
                shared=shared,
                avg_evidence=(ev_total / n) if n else 0.0,
                hot_rate=_rate(hot, n),
                qualified_rate=_rate(hot + warm, n),
                callable_rate=_rate(call_n, n),
                discard_rate=_rate(discarded, n),
                unique_yield=unique_yield,
            )
        )
    # Deterministisch: alphabetisch (casefold), UNKNOWN zuletzt.
    rows.sort(key=lambda r: (r.keyword == UNKNOWN_KEYWORD, r.keyword.casefold()))
    return rows


def yield_from_db(
    db_path: Path | str,
    run_stats: Mapping[str, int] | None = None,
) -> list[KeywordYieldRow]:
    """Liest Lead-Provenance aus ``buyer_leads`` und aggregiert (kein Daten-Write).

    Ruft vorab die idempotente Schema-Ensure auf (DDL, keine Daten-Aenderung);
    fehlende Vertrags-Spalten (Legacy-DBs) werden als leer behandelt, nie als Fehler.
    """
    from legal_osint_tracker.sqlite_schema import ensure_buyer_leads_hni_profile_columns

    p = Path(db_path)
    ensure_buyer_leads_hni_profile_columns(p)
    with sqlite3.connect(p) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT firmenname, register_nr, olf_tier, telefon, email,
                   evidence_ids_json, discovery_keywords_json
            FROM buyer_leads
            """
        ).fetchall()

    profiles: list[HNIProfile] = []
    for r in rows:
        try:
            kws = json.loads(str(r["discovery_keywords_json"] or "[]"))
            kw_list = [str(x) for x in kws] if isinstance(kws, list) else []
        except (json.JSONDecodeError, TypeError, ValueError):
            kw_list = []
        try:
            ev = json.loads(str(r["evidence_ids_json"] or "[]"))
            ev_list = [str(x) for x in ev] if isinstance(ev, list) else []
        except (json.JSONDecodeError, TypeError, ValueError):
            ev_list = []
        profiles.append(
            HNIProfile(
                entity_type="juristische_person",
                name=str(r["firmenname"] or ""),
                register_nr=r["register_nr"],
                kontakt_telefon=r["telefon"],
                kontakt_email=r["email"],
                olf_tier=r["olf_tier"],
                evidence_ids=ev_list,
                discovery_keywords=kw_list,
            )
        )
    return compute_keyword_yield(profiles, run_stats)
