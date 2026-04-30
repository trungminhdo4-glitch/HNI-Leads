"""
OLF-Stufe (HOT/WARM/POOL/DISCARD) anhand des Confidence-Werts.
"""

from __future__ import annotations

from enum import Enum

from legal_osint_tracker.config.config_loader import get_olf_settings
from legal_osint_tracker.models.hni_profile import HNIProfile


class OLFTier(str, Enum):
    """Kategorisierung der Opportunity-Lead-Qualität."""

    HOT = "HOT"
    WARM = "WARM"
    POOL = "POOL"
    DISCARD = "DISCARD"


class OLFClassifier:
    """Liest Schwellen aus ``settings.olf`` (keine festen Konstanten im Code)."""

    def _thresholds(self) -> tuple[float, float, float]:
        """Liefert (hot, warm, pool) in absteigender Härte."""
        o = get_olf_settings()
        return (float(o["hot_threshold"]), float(o["warm_threshold"]), float(o["pool_threshold"]))

    def classify(self, profile: HNIProfile) -> OLFTier:
        """Einstufige Zuordnung nach ``profile.confidence``; setzt Stufe nicht im Profil."""
        hot, warm, pool = self._thresholds()
        c = float(profile.confidence)
        if c >= hot:
            return OLFTier.HOT
        if c >= warm:
            return OLFTier.WARM
        if c >= pool:
            return OLFTier.POOL
        return OLFTier.DISCARD

    def classify_batch(
        self, profiles: list[HNIProfile]
    ) -> list[tuple[HNIProfile, OLFTier]]:
        """Reihenfolge der Eingabeliste bleibt erhalten; Profile erhalten je ``olf_tier``-Kopie."""
        out: list[tuple[HNIProfile, OLFTier]] = []
        for p in profiles:
            t = self.classify(p)
            out.append((p.model_copy(update={"olf_tier": t.value}), t))
        return out
