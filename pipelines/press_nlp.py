import logging
import os
import sys
from typing import List, Set

# Ensure relative imports work
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from models.entities import PressArticle
from models.nlp_singleton import get_nlp_model
from pipelines.amount_extractor import AmountExtractor

logger = logging.getLogger(__name__)

class PressNLPPipeline:
    LEGAL_SUFFIXES = ("GMBH", "AG", "UG", "KG", "SE")

    def __init__(self):
        try:
            self.nlp = get_nlp_model()
        except Exception as e:
            logger.error(f"Failed to load spaCy model in PressNLPPipeline: {e}")
            self.nlp = None
        
        self.amount_extractor = AmountExtractor()

    def _is_legal_entity(self, name: str) -> bool:
        upper_name = name.upper()
        return any(suffix in upper_name for suffix in self.LEGAL_SUFFIXES)

    def _anonymize_text(self, text: str) -> str:
        if not self.nlp or not text:
            return text
        
        doc = self.nlp(text)
        anonymized = text
        # Process entities in reverse to not break character offsets
        for ent in sorted(doc.ents, key=lambda x: x.start_char, reverse=True):
            if ent.label_ == "PER":
                anonymized = anonymized[:ent.start_char] + "[PERSON]" + anonymized[ent.end_char:]
        
        return anonymized

    def enrich(self, article: PressArticle) -> PressArticle:
        """
        Enriches a PressArticle by extracting company names, amounts, 
        and anonymizing person names.
        """
        if not self.nlp:
            logger.warning("NLP model not available, returning unenriched article.")
            return article

        combined_text = f"{article.titel} {article.snippet}"
        doc = self.nlp(combined_text)

        # 1. Extract and Filter Company Names (ORG)
        companies: Set[str] = set()
        for ent in doc.ents:
            if ent.label_ == "ORG":
                name = ent.text.strip()
                if self._is_legal_entity(name):
                    companies.add(name)
        
        article.firmen_kandidaten = sorted(list(companies))[:10]

        # 2. Extract Amount
        article.betrag_eur = self.amount_extractor.extract(article.snippet)

        # 3. Anonymize Snippet
        article.snippet = self._anonymize_text(article.snippet)[:1000]

        return article
