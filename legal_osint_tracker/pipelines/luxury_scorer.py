"""
Bewertet Luxus-Immobilien-Signale (Bezirke, Preis, Keywords, Liquidität, M&A).
"""

from __future__ import annotations

from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.amount_extractor import AmountExtractor

LUXURY_DISTRICTS: tuple[str, ...] = (
    "Charlottenburg",
    "Grunewald",
    "Dahlem",
    "Mitte",
    "Prenzlauer Berg",
    "Zehlendorf",
    "Wannsee",
    "Tiergarten",
    "Wilmersdorf",
)

LUXURY_KEYWORDS: tuple[str, ...] = (
    "Villa",
    "Penthouse",
    "Loft",
    "Anwesen",
    "Residenz",
    "Exklusiv",
    "Repräsentativ",
    "Denkmalschutz",
    "Erstbezug",
)

LABEL_DISTRICT = "luxury_district"
LABEL_PRICE_1M = "price_over_1m_eur"
LABEL_KEYWORD = "luxury_keyword"
LABEL_LIQUIDITY = "liquidity_score_gt_0.65"
LABEL_MA = "ma_listing"


def extract_bezirk(text: str) -> str | None:
    """Ermittelt den ersten passenden Berlin-Luxus-Bezirk im Fließtext (case-insensitive)."""
    if not (text or "").strip():
        return None
    low = text.lower()
    for d in LUXURY_DISTRICTS:
        if d.lower() in low:
            return d
    return None


__all__ = [
    "LUXURY_DISTRICTS",
    "LUXURY_KEYWORDS",
    "LuxuryScorer",
    "extract_bezirk",
    "LABEL_DISTRICT",
    "LABEL_PRICE_1M",
    "LABEL_KEYWORD",
    "LABEL_LIQUIDITY",
    "LABEL_MA",
]


class LuxuryScorer:
    """Additives Luxus-Scoring (0.0–1.0) mit erklärbaren Regel-Labels."""

    def __init__(self) -> None:
        self._amounts = AmountExtractor()

    def score(
        self,
        profile: HNIProfile,
        listing_text: str = "",
        *,
        company_address: str = "",
    ) -> HNIProfile:
        """Berechnet ``luxury_score`` und ``luxury_signals``; Skala wird auf [0,1] begrenzt."""
        haystack = f"{listing_text or ''} {company_address or ''} {profile.name or ''}".strip()
        signals: list[str] = []
        total = 0.0

        if extract_bezirk(haystack):
            total += 0.30
            signals.append(LABEL_DISTRICT)

        extracted = self._amounts.extract(haystack)
        if extracted is not None and extracted > 1_000_000:
            total += 0.25
            signals.append(LABEL_PRICE_1M)

        text_for_kw = haystack.lower()
        for kw in LUXURY_KEYWORDS:
            if kw.lower() in text_for_kw:
                total += 0.20
                signals.append(f"{LABEL_KEYWORD}:{kw}")
                break

        if profile.liquidity_score > 0.65:
            total += 0.15
            signals.append(LABEL_LIQUIDITY)

        if profile.has_ma_listing:
            total += 0.10
            signals.append(LABEL_MA)

        final = min(1.0, max(0.0, total))
        return profile.model_copy(
            update={"luxury_score": final, "luxury_signals": signals}
        )
