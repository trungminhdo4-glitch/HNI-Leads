"""
Regelbasierte Freitext-Hinweise und ``Typ``-Spalte für OLF-Sheets (ohne LLM).
"""

from __future__ import annotations

from legal_osint_tracker.models.hni_profile import HNIProfile


def primary_source_url(p: HNIProfile) -> str:
    """Erste Quelle-URL: ``http``-Eintrag in ``sources``, sonst Impressum-URL."""
    for s in p.sources or []:
        if s and s.startswith("http"):
            return s
    return p.impressum_url or ""


class HinweisGenerator:
    """Generiert Spalte „Hinweis“ und liefert den Anzeige-``Typ``-String."""

    def generate(self, profile: HNIProfile) -> str:
        """Regelbasierter Freitext für Sheet-Spalte 'Hinweis'. Kein LLM."""
        p = profile
        if p.exit_value_eur and p.exit_event:
            mio = p.exit_value_eur / 1_000_000.0
            if mio >= 1000:
                val = mio / 1000.0
                label = "Mrd."
            else:
                val = mio
                label = "Mio."
            role = p.role or "Gründer"
            aff = p.company_affiliation or p.name
            return f"{role} {aff} ({val:.0f} {label} € Exit)"
        if p.role and p.company_affiliation:
            suffix = "/Liquidität" if p.liquidity_score > 0.5 else ""
            return f"{p.role} {p.company_affiliation}{suffix}"
        if p.entity_type == "juristische_person":
            parts: list[str] = [f"Liquiditäts-Score: {int(p.liquidity_score * 100)}%"]
            if p.has_ma_listing:
                parts.append("Aktives Kaufgesuch")
            if p.insolvenz_flag:
                parts.append("⚠️ Insolvenzverfahren")
            return " · ".join(parts)
        if p.entity_subtype == "HNWI/Stiftung":
            r = p.role or "Mitglied"
            aff = p.company_affiliation or ""
            return f"{r} {aff}".strip()
        return p.company_affiliation or p.name

    @staticmethod
    def get_typ(profile: HNIProfile) -> str:
        """Wertemenge passend zur Ziel-Sheet-Spalte „Typ``."""
        if profile.entity_subtype:
            return profile.entity_subtype
        if profile.exit_value_eur is not None:
            return "HNWI"
        if profile.entity_type == "natuerliche_person":
            return "HNWI"
        return "Juristische Person"
