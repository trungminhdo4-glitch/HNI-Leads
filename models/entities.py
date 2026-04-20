from typing import Literal, Optional, List
from datetime import date, datetime
from pydantic import BaseModel, Field

class CompanyRecord(BaseModel):
    """
    Represents a public record of a legal entity (e.g. GmbH, UG, AG) retrieved from the Handelsregister.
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

class AnnouncementRecord(BaseModel):
    """
    Represents a specific mandatory publication in the Bundesanzeiger.
    Compliance: No natural person names are stored here.
    """
    firmen_id: str                    # register_nr if available, else hash(firmenname)
    firmenname: str
    publikationsdatum: date
    kategorie: str
    betrag_eur: Optional[float]       # None if not extractable
    betrag_roh: Optional[str]         # Original text e.g. "EUR 2.500.000,00"
    volltext_snippet: str             # Max. 500 chars, no natural person names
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
