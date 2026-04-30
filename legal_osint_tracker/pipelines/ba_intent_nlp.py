"""
Intent-Erkennung in Bundesanzeiger-/Jahresabschluss-Texten (Kauf, Invest, Immobilien).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

ACQUISITION_KEYWORDS: tuple[str, ...] = (
    "Akquisition",
    "Erwerb",
    "Übernahme",
    "Beteiligung erwerben",
    "Zukauf",
    "strategische Investition",
    "M&A",
)
INVESTMENT_KEYWORDS: tuple[str, ...] = (
    "Kapitalanlage",
    "Portfolioerweiterung",
    "Investitionsvorhaben",
    "Rendite",
    "Fondsanlage",
    "Beteiligungsgesellschaft",
)
REAL_ESTATE_KEYWORDS: tuple[str, ...] = (
    "Immobilienerwerb",
    "Grundstückskauf",
    "Bestandsimmobilie",
    "Wohnportfolio",
    "Gewerbeimmobilie",
    "Immobilienbestand",
)


def _low(text: str) -> str:
    return (text or "").lower()


def _matches_in_text(keywords: tuple[str, ...], text: str) -> list[str]:
    """Gibt alle (Original-)Keywords zurück, deren Nieder-/Großform im Text vorkommt."""
    t = _low(text)
    found: list[str] = []
    for kw in keywords:
        if _low(kw) in t or kw in text:
            if kw not in found:
                found.append(kw)
    return found


class BAIntentResult(BaseModel):
    """Heuristische Zukunfts- / Investitions-Intents aus BA-Text."""

    model_config = ConfigDict(frozen=True)

    company_name: str
    acquisition_intent: bool
    investment_intent: bool
    real_estate_intent: bool
    matched_keywords: list[str] = Field(default_factory=list)
    intent_score: float = 0.0


class BAIntentAnalyzer:
    """Einfache regelbasierte Intent-Erkennung (0.0–1.0, additiv, gedeckelt)."""

    def analyze(self, text: str, company_name: str) -> BAIntentResult:
        """Bewertet Volltext/Lageausschnitte; Score additiv, Maximum 1.0."""
        acq = _matches_in_text(ACQUISITION_KEYWORDS, text)
        inv = _matches_in_text(INVESTMENT_KEYWORDS, text)
        re_ = _matches_in_text(REAL_ESTATE_KEYWORDS, text)
        raw = 0.4 * len(acq) + 0.3 * len(inv) + 0.3 * len(re_)
        sk = min(1.0, max(0.0, raw))
        mk = acq + inv + re_
        return BAIntentResult(
            company_name=company_name,
            acquisition_intent=bool(acq),
            investment_intent=bool(inv),
            real_estate_intent=bool(re_),
            matched_keywords=mk,
            intent_score=sk,
        )
