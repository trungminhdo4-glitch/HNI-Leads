"""Öffentliche Datenquellen ohne Playwright-Crawler (HR, BA API, …)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from legal_osint_tracker.sources.bundesanzeiger_client import (
    BundesanzeigerClient,
    extract_betrag,
)
from legal_osint_tracker.sources.handelsregister_client import HandelsregisterClient
from legal_osint_tracker.sources.impressum_scraper import ImpressumScraper

if TYPE_CHECKING:
    from legal_osint_tracker.sources.insolvenz_client import InsolvenzClient as InsolvenzClient

__all__ = [
    "BundesanzeigerClient",
    "extract_betrag",
    "HandelsregisterClient",
    "InsolvenzClient",
    "ImpressumScraper",
]


def __getattr__(name: str) -> Any:
    if name == "InsolvenzClient":
        from legal_osint_tracker.sources.insolvenz_client import InsolvenzClient as _InsolvenzClient

        return _InsolvenzClient
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
