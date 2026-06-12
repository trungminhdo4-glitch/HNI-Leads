"""
Gewichteter Confidence-Score aus Liquidität, Luxus, BA-Intent und M&A-Flag.
"""

from __future__ import annotations

from legal_osint_tracker.config.config_loader import get_olf_settings
from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.ba_intent_nlp import BAIntentResult


class ConfidenceAggregator:
    """Berechnet ``confidence`` aus Eingangssignalen; Konfiguration nur über ``settings.olf``."""

    # Insolvenz dämpft die Confidence: ein Insolvenzverfahren ist das stärkste
    # Negativsignal für einen HNI-KÄUFER. Liquiditätssignale (Kapitalerhöhung,
    # Gesellschafterwechsel) während einer Insolvenz bedeuten Restrukturierung
    # bzw. Notverkauf — NICHT Kaufkraft. Default 0.0 = harte Aussortierung;
    # über settings.olf.insolvenz_penalty (0.0–1.0) abschwächbar.
    _DEFAULT_INSOLVENZ_PENALTY = 0.0

    def aggregate(self, profile: HNIProfile, ba_intent: BAIntentResult | None = None) -> HNIProfile:
        """Gewichtete Formel, Ergebnis 0.0–1.0; Eingabeprofil bleibt unverändert (Pydantic frozen)."""
        olf = get_olf_settings()
        s = olf["confidence_weights"]
        w_l = float(s["liquidity"])
        w_x = float(s["luxury"])
        w_b = float(s["ba_intent"])
        w_m = float(s["ma_listing"])
        ba_part = float(ba_intent.intent_score) if ba_intent is not None else 0.0
        raw = (
            w_l * float(profile.liquidity_score)
            + w_x * float(profile.luxury_score)
            + w_b * ba_part
            + w_m * float(profile.has_ma_listing)
        )
        c = min(1.0, max(0.0, raw))
        if profile.insolvenz_flag:
            penalty = float(olf.get("insolvenz_penalty", self._DEFAULT_INSOLVENZ_PENALTY))
            c *= min(1.0, max(0.0, penalty))
        return profile.model_copy(update={"confidence": c})
