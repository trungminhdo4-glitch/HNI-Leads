import spacy
from functools import lru_cache
import logging

logger = logging.getLogger(__name__)

@lru_cache(maxsize=1)
def get_nlp_model() -> spacy.Language:
    """
    Singleton provider for the spaCy NLP model to avoid redundant memory consumption.
    Loads the 'de_core_news_lg' model once and caches it.
    """
    model_name = "de_core_news_lg"
    logger.info(f"Loading spaCy model: {model_name}")
    try:
        return spacy.load(model_name)
    except Exception as e:
        logger.error(f"Failed to load spaCy model {model_name}: {e}")
        # Return a blank model or re-raise depending on criticality
        # For this system, we prefer a crash/re-raise to avoid silent failures in NLP pipelines
        raise
