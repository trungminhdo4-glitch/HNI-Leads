from functools import lru_cache
import yaml
import pathlib
import os

@lru_cache(maxsize=1)
def get_settings() -> dict:
    """
    Singleton for loading configuration from settings.yaml.
    """
    config_path = pathlib.Path(__file__).parent / "settings.yaml"
    if not config_path.exists():
        # Fallback for CI or when file is missing
        return {
            "neo4j": {"uri": "bolt://localhost:7687", "user": "neo4j", "password": "osint_password"},
            "scraping": {"default_delay_seconds": 3.0, "max_retries": 3, "user_agent": "LegalOSINT-Research/1.0"},
            "compliance": {"data_retention_months": 24, "log_requests": True}
        }
        
    with open(config_path, "r") as f:
        return yaml.safe_load(f)
