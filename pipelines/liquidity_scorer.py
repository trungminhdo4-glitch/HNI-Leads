import math
import logging
from datetime import datetime, date, timedelta, UTC
from typing import List, Optional
import os
import sys

# Ensure relative imports work if needed
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from models.entities import CompanyRecord, AnnouncementRecord, LiquidityScore, ScoreKomponenten

logger = logging.getLogger(__name__)

class LiquidityScorer:
    # Score weightings
    WEIGHT_KAPITALERHOEHUNG = 0.50
    WEIGHT_GESELLSCHAFTERWECHSEL = 0.30
    WEIGHT_ANZAHL_MELDUNGEN = 0.20
    
    # Caps and normalizations
    MAX_MELDUNGEN_CAP = 5

    def score(self, company: CompanyRecord, announcements: List[AnnouncementRecord]) -> LiquidityScore:
        """
        Calculates a liquidity score (0.0 to 1.0) based on company announcements.
        Higher scores indicate potential HNI (High Net Worth Individual) liquidity events.
        """
        now = date.today()
        one_year_ago = now - timedelta(days=365)
        
        # Filter announcements from last 12 months
        recent_announcements = [a for a in announcements if a.publikationsdatum >= one_year_ago]
        
        # 1. Determine components
        kap_erhoehung = any("Kapitalerhöhung" in a.kategorie for a in recent_announcements)
        gesell_wechsel = any("Gesellschafterliste" in a.kategorie for a in recent_announcements)
        
        # Extract max sum for capital increase
        max_sum = 0.0
        for a in recent_announcements:
            if "Kapitalerhöhung" in a.kategorie and a.betrag_eur:
                max_sum = max(max_sum, a.betrag_eur)
        
        # 2. Calculate sub-scores
        # Capital increase: 1.0 if detected, 0.0 otherwise
        # (Optional: scale by sum, but for now binary requirement)
        v_kap = 1.0 if kap_erhoehung else 0.0
        
        # Shareholder change: 1.0 if detected
        v_gesell = 1.0 if gesell_wechsel else 0.0
        
        # Number of announcements: log-normalized cap at 5
        count = len(recent_announcements)
        if count == 0:
            v_count = 0.0
        else:
            # log-normalization example: log(1+count) / log(1+MAX_CAP)
            capped_count = min(count, self.MAX_MELDUNGEN_CAP)
            v_count = math.log1p(capped_count) / math.log1p(self.MAX_MELDUNGEN_CAP)

        # 3. Aggregate Final Score
        final_score = (
            (self.WEIGHT_KAPITALERHOEHUNG * v_kap) +
            (self.WEIGHT_GESELLSCHAFTERWECHSEL * v_gesell) +
            (self.WEIGHT_ANZAHL_MELDUNGEN * v_count)
        )
        
        # Ensure range [0, 1]
        final_score = max(0.0, min(1.0, final_score))
        
        # Last activity date
        last_date = None
        if announcements:
            last_date = max(a.publikationsdatum for a in announcements)

        komponenten = ScoreKomponenten(
            kapitalerhoehung_detected=kap_erhoehung,
            kapitalerhoehung_summe=max_sum if max_sum > 0 else None,
            gesellschafterwechsel_detected=gesell_wechsel,
            presse_exit_signal=False, # Placeholder for Iteration 3
            anzahl_meldungen_12m=count
        )
        
        return LiquidityScore(
            firmen_id=company.register_nr,
            score=round(final_score, 4),
            komponenten=komponenten,
            letzte_aktivitaet=last_date,
            berechnet_am=datetime.now(UTC)
        )
