"""
Einheitliches Pydantic-Modell für HNI-Recherche: Liquidität, Luxus-Signale,
Kontakt und Herkunft der Quellen.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


def _utcnow() -> datetime:
    """Liefert den aktuellen Zeitstempel in UTC (naiv, für ISO-Serialisierung)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class HNIProfile(BaseModel):
    """Aggregiert Signale zu einer natürlichen oder juristischen Person für HNI-Research."""

    model_config = ConfigDict(frozen=True)

    entity_type: Literal["juristische_person", "natuerliche_person"]
    name: str
    register_nr: Optional[str] = None

    liquidity_score: float = 0.0
    insolvenz_flag: bool = False
    liquidity_source: Optional[str] = None

    has_ma_listing: bool = False
    ma_listing_url: Optional[str] = None
    property_matches: list[str] = Field(default_factory=list)
    luxury_score: float = 0.0
    luxury_signals: list[str] = Field(default_factory=list)

    kontakt_name: Optional[str] = None
    kontakt_email: Optional[str] = None
    kontakt_telefon: Optional[str] = None
    impressum_url: Optional[str] = None
    linkedin_url: Optional[str] = None

    exit_value_eur: Optional[float] = None
    exit_event: Optional[str] = None
    company_affiliation: Optional[str] = None
    role: Optional[str] = None
    hinweis: Optional[str] = None
    entity_subtype: Optional[str] = None

    sources: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    # Discovery-Provenance: ueber welche Keywords/Suchpfade wurde dieser Lead
    # gefunden (Mehrfach-Provenance moeglich; [] = unbekannt/Legacy, wird nie
    # rueckwirkend erfunden). Union-Semantik in ``merge_profiles``.
    discovery_keywords: list[str] = Field(default_factory=list)
    # Traceability-Vertrag: Score-Komponenten (gewichtete Beiträge, Summe =
    # confidence vor Insolvenz-Penalty), Beleg-IDs (-> source records),
    # Negativ-Evidenz (Falsifier) und offene Beleg-Lücken. Optional mit
    # Defaults -> rückwärtskompatibel (keine DB-Migration nötig, rein in-memory).
    score_components: dict[str, float] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    # BA-Intent 0–1; OLF-Tier-String (HOT/WARM/POOL/DISCARD) nach Klassifikation
    ba_intent_score: float = 0.0
    olf_tier: Optional[str] = None
    risk_score: float = 0.0
    created_at: datetime = Field(default_factory=_utcnow)


def _better_olf_tier(x: Optional[str], y: Optional[str]) -> Optional[str]:
    """HOT > WARM > POOL > DISCARD; None zählt am schwächsten."""
    order = ("DISCARD", "POOL", "WARM", "HOT")
    if not x and not y:
        return None
    if not x:
        return y
    if not y:
        return x
    return x if order.index(x) >= order.index(y) else y


def merge_profiles(a: HNIProfile, b: HNIProfile) -> HNIProfile:
    """Vereinigt zwei Profile derselben Entität: Vereinigung der Listen, Maximum der Scores."""

    def _longer_text(x: Optional[str], y: Optional[str]) -> Optional[str]:
        sx = (x or "").strip()
        sy = (y or "").strip()
        if len(sx) >= len(sy):
            return sx if sx else (sy if sy else None)
        return sy if sy else (sx if sx else None)

    def _dedupe_preserve(seq: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for x in seq:
            if x not in seen:
                seen.add(x)
                out.append(x)
        return out

    def _merge_components(x: dict[str, float], y: dict[str, float]) -> dict[str, float]:
        keys = set(x) | set(y)
        return {k: max(float(x.get(k, 0.0)), float(y.get(k, 0.0))) for k in keys}

    merged = HNIProfile(
        entity_type=a.entity_type,
        name=a.name or b.name,
        register_nr=a.register_nr or b.register_nr,
        liquidity_score=max(a.liquidity_score, b.liquidity_score),
        insolvenz_flag=a.insolvenz_flag or b.insolvenz_flag,
        liquidity_source=a.liquidity_source or b.liquidity_source,
        has_ma_listing=a.has_ma_listing or b.has_ma_listing,
        ma_listing_url=a.ma_listing_url or b.ma_listing_url,
        property_matches=_dedupe_preserve([*a.property_matches, *b.property_matches]),
        luxury_score=max(a.luxury_score, b.luxury_score),
        luxury_signals=_dedupe_preserve([*a.luxury_signals, *b.luxury_signals]),
        kontakt_name=a.kontakt_name or b.kontakt_name,
        kontakt_email=a.kontakt_email or b.kontakt_email,
        kontakt_telefon=a.kontakt_telefon or b.kontakt_telefon,
        impressum_url=a.impressum_url or b.impressum_url,
        linkedin_url=a.linkedin_url or b.linkedin_url,
        exit_value_eur=(
            None
            if a.exit_value_eur is None and b.exit_value_eur is None
            else max(a.exit_value_eur or 0.0, b.exit_value_eur or 0.0)
        ),
        exit_event=_longer_text(a.exit_event, b.exit_event),
        company_affiliation=a.company_affiliation or b.company_affiliation,
        role=a.role or b.role,
        hinweis=_longer_text(a.hinweis, b.hinweis),
        entity_subtype=a.entity_subtype or b.entity_subtype,
        sources=_dedupe_preserve([*a.sources, *b.sources]),
        confidence=max(a.confidence, b.confidence),
        score_components=_merge_components(a.score_components, b.score_components),
        evidence_ids=_dedupe_preserve([*a.evidence_ids, *b.evidence_ids]),
        contradicting_evidence=_dedupe_preserve(
            [*a.contradicting_evidence, *b.contradicting_evidence]
        ),
        missing_evidence=[],
        ba_intent_score=max(a.ba_intent_score, b.ba_intent_score),
        olf_tier=_better_olf_tier(a.olf_tier, b.olf_tier),
        risk_score=max(a.risk_score, b.risk_score),
        created_at=min(a.created_at, b.created_at),
    )
    # Lücken aus dem VEREINTEN Kontakt-/Quellenstand neu ableiten (kein Union:
    # eine von beiden Seiten geschlossene Lücke bleibt geschlossen). Import
    # hier (statt Modulspitze), damit models <-> pipelines zyklenfrei bleibt.
    from legal_osint_tracker.pipelines.evidence_trace import derive_missing_evidence
    from legal_osint_tracker.pipelines.discovery_provenance import merge_discovery_keywords

    merged_kw = merged.model_copy(
        update={
            "discovery_keywords": merge_discovery_keywords(
                a.discovery_keywords, b.discovery_keywords
            )
        }
    )
    return merged_kw.model_copy(update={"missing_evidence": derive_missing_evidence(merged_kw)})
