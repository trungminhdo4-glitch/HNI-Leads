import re
import logging
from typing import Optional
import os
import sys

# Ensure relative imports work
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from models.nlp_singleton import get_nlp_model

logger = logging.getLogger(__name__)

class AmountExtractor:
    def __init__(self):
        try:
            self.nlp = get_nlp_model()
        except Exception as e:
            logger.warning(f"Failed to load spaCy model via singleton: {e}. Falling back to regex only.")
            self.nlp = None

    def _normalize_german_amount(self, amount_str: str) -> Optional[float]:
        """
        Converts German number format (1.234.567,89) to float.
        """
        try:
            # Remove thousand separators (.) and replace comma (,) with dot (.)
            cleaned = amount_str.replace(".", "").replace(",", ".")
            return float(cleaned)
        except ValueError:
            return None

    def extract(self, text: str) -> Optional[float]:
        if not text:
            return None

        # 1. Regex prioritized patterns
        
        # Pattern 1: EUR 1.234.567,89
        match1 = re.search(r"EUR\s*([\d\.]+,\d{2})", text, re.IGNORECASE)
        # Pattern 2: 1.234.567,89 Euro
        match2 = re.search(r"([\d\.]+,\d{2})\s*Euro", text, re.IGNORECASE)
        # Pattern 3: 1,5 Mio. EUR
        match3 = re.search(r"([\d,]+)\s*Mio\.?\s*EUR", text, re.IGNORECASE)
        # Pattern 4: auf EUR X erhöht
        match4 = re.search(r"auf\s*EUR\s*([\d\.,]+)", text, re.IGNORECASE)

        regex_result = None
        
        if match1:
            regex_result = self._normalize_german_amount(match1.group(1))
        elif match2:
            regex_result = self._normalize_german_amount(match2.group(1))
        elif match3:
            # Handle "1,5 Mio"
            val_str = match3.group(1).replace(",", ".")
            try:
                regex_result = float(val_str) * 1_000_000
            except ValueError:
                pass
        elif match4:
            regex_result = self._normalize_german_amount(match4.group(1))

        if regex_result is None:
            return None

        # 2. spaCy secondary validation
        if self.nlp:
            doc = self.nlp(text)
            spacy_amounts = []
            for ent in doc.ents:
                if ent.label_ == "MONEY":
                    # Simple extraction from spaCy text
                    # spaCy might not parse German formats perfectly as floats
                    # so we just check if it finds any money entity
                    spacy_amounts.append(ent.text)
            
            # If we want to be more precise with spaCy, we'd need another sub-parser
            # But the requirement is: if spaCy MONEY-Entity != regex-Ergebnis um >10%
            # we need to attempt to parse spaCy's text too.
            
            for sa in spacy_amounts:
                # Basic attempt to parse what spaCy found
                sa_match = re.search(r"([\d\.]+,?\d*)", sa)
                if sa_match:
                    sa_val = self._normalize_german_amount(sa_match.group(1))
                    if sa_val and regex_result > 0:
                        diff = abs(sa_val - regex_result) / regex_result
                        if diff > 0.1:
                            logger.warning(
                                f"Value mismatch: Regex found {regex_result}, "
                                f"spaCy MONEY entity '{sa}' parsed as {sa_val} (diff {diff:.1%}). "
                                "Sticking with regex result."
                            )

        return regex_result
