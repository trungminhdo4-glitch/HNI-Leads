from typing import Literal, Optional, List
from datetime import date, datetime, timezone
from pydantic import BaseModel, ConfigDict, Field


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class InsolvenzLead(BaseModel):
    model_config = ConfigDict(frozen=True)

    firmenname: str
    register_nr: Optional[str] = None
    registergericht: Optional[str] = None
    insolvenzgericht: str
    verfahrensart: str
    datum: date
    insolvenzverwalter: Optional[str] = None
    insolvenzverwalter_kontakt: Optional[str] = None
    quelle_url: str
    entdeckt_am: datetime = Field(default_factory=_utcnow)


class ImpressumData(BaseModel):
    model_config = ConfigDict(frozen=True)

    firmenname: str
    website: Optional[str] = None
    impressum_url: Optional[str] = None
    telefon: Optional[str] = None
    email: Optional[str] = None
    ansprechpartner: Optional[str] = None
    ansprechpartner_hash: Optional[str] = None
    adresse: Optional[str] = None
    scrape_erfolgreich: bool = False
    fehler: Optional[str] = None


class CompanyRecord(BaseModel):
    """
    Represents a public record of a legal entity (e.g. GmbH, UG, AG) from public sources.
    In compliance with internal GDPR regulations, this record does not contain names of natural persons
    (such as CEOs) unless explicitly hashed/anonymized through separate downstream processors.
    """
    firmenname: str
    register_nr: str
    rechtsform: str
    sitz: str
    registergericht: str
    status: Literal["aktiv", "geloescht", "insolvent", "unbekannt"]
    letzte_eintragung_datum: Optional[date]
    quelle_url: str
    abfrage_timestamp: datetime
    # Hinzugefügt für Bundesanzeiger-Daten.
    bilanzsumme_eur: Optional[float] = None
    eigenkapital_eur: Optional[float] = None
    umsatz_eur: Optional[float] = None
    gewinn_verlust_eur: Optional[float] = None
    geschaeftsjahr: Optional[str] = None
    veroeffentlichungsdatum: Optional[date] = None
    # Aus öffentlichen Registern / HR-Volltext (z. B. Bundesanzeiger-GF-Vermerk, Handelsregister).
    geschaeftsfuehrer: Optional[str] = Field(
        default=None,
        description="Geschäftsführer-Beschreibung aus HR-Volltext oder öffentlichem Vermerk",
    )
    website: Optional[str] = None
    telefon: Optional[str] = None
    email: Optional[str] = None
    unternehmensgegenstand: Optional[str] = None
    stammkapital_eur: Optional[float] = None
    ansprechpartner: Optional[str] = None
    ansprechpartner_hash: Optional[str] = None


class MAListingRecord(BaseModel):
    """M&A-Listing (DUB/nexxt-change) als Kaufintent-Signal."""

    titel: str
    branche: str
    standort: str
    kaufpreis_min: Optional[float] = None
    kaufpreis_max: Optional[float] = None
    umsatz: Optional[float] = None
    mitarbeiter: Optional[int] = None
    listing_typ: Literal["Verkauf", "Nachfolge"]
    quelle_url: str
    erfasst_am: date

class AnnouncementRecord(BaseModel):
    """
    Represents a specific mandatory publication in the Bundesanzeiger.
    Compliance: No natural person names are stored here.
    """
    firmen_id: str                    # register_nr if available, else hash(firmenname)
    firmenname: str
    publikationsdatum: Optional[date] = None
    kategorie: str = "Sonstige"
    betrag_eur: Optional[float] = None       # None if not extractable
    betrag_roh: Optional[str] = None         # Original text e.g. "EUR 2.500.000,00"
    volltext_snippet: Optional[str] = None   # Max. 500 chars, no natural person names
    quelle_url: str
    abfrage_timestamp: datetime

class ScoreKomponenten(BaseModel):
    """
    Breakdown of factors contributing to the final liquidity score.
    """
    kapitalerhoehung_detected: bool
    kapitalerhoehung_summe: Optional[float]
    gesellschafterwechsel_detected: bool
    presse_exit_signal: bool          # Reserved for Iteration 3
    anzahl_meldungen_12m: int         # Count in last 365 days
    cross_reference_hit: bool = False

class LiquidityScore(BaseModel):
    """
    Summary score of a company's investment potential.
    """
    firmen_id: str
    score: float                      # 0.0 – 1.0
    komponenten: ScoreKomponenten
    letzte_aktivitaet: Optional[date]
    berechnet_am: datetime

class PressArticle(BaseModel):
    """
    Represents an article from financial or real estate press.
    """
    titel: str
    quelle: str                    # Feed-Domain
    publikationsdatum: date
    url: str
    snippet: str                   # Max 1000 characters, [PERSON]-anonymized
    firmen_kandidaten: List[str]   # Extracted GmbH/AG/UG company names
    betrag_eur: Optional[float]
    exit_signal_score: float       # 0.0–1.0, Keyword-based

class PropertyMatch(BaseModel):
    """
    Represents a link between a company and a building permit listed in Berlin.
    """
    firmenname: str
    firmenname_quelle: str         # The name as it appeared in the source
    match_score: float             # Fuzzy match score 0.0–1.0
    lage: str                      # District (Bezirk)
    adresse_geschaeftssitz: str    # Street + Postal Code only
    quelle: str
    quelle_url: str
    datum: date
