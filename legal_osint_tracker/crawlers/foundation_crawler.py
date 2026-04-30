"""
Öffentliche Gremien-/Vorstands-Listen (Stiftungen, Kultur) — nur lesbare HTTP-Seiten.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

import requests
from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict

from legal_osint_tracker.config.config_loader import get_settings
from legal_osint_tracker.models.nlp_singleton import get_nlp_model
from legal_osint_tracker.sources.http_retry import with_retry
from legal_osint_tracker.sources.impressum_scraper import extract_phone_robust

logger = logging.getLogger(__name__)

GREMIEN_SELECTORS: tuple[str, ...] = (
    "ul.team-list li",
    "div.person-card",
    "table.gremium td",
    ".mitglied",
    "article.team-member",
)


class FoundationContact(BaseModel):
    """Ein Kontakt aus einer öffentlichen Gremien-/Team-Liste."""

    model_config = ConfigDict(frozen=True)

    name: str
    role: str
    organization: str
    source_url: str
    entity_subtype: str = "HNWI/Stiftung"
    kontakt_telefon: Optional[str] = None
    scraped_at: datetime


class FoundationCrawler:
    """Lädt konfigurierte ``foundation_urls`` und extrahiert Namen/Rollen."""

    def __init__(self) -> None:
        self._session = requests.Session()
        self._session.headers.update(
            {"User-Agent": "LegalOSINT-FoundationCrawler/1.0 (research)"}
        )

    def fetch(self) -> list[FoundationContact]:
        """Alle konfigurierten Seiten nacheinander."""
        src = (get_settings().get("sources") or {}).get("foundation_urls") or []
        if not isinstance(src, list):
            return []
        out: list[FoundationContact] = []
        for item in src:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            org = str(item.get("org") or "Organisation").strip()
            if not url.startswith("http"):
                continue
            try:
                out.extend(self._scrape_page(url, org))
            except Exception as e:
                logger.warning("Foundation %s: %s", url, e)
        return out

    def _scrape_page(self, url: str, org_name: str) -> list[FoundationContact]:
        """HTML laden, Struktur-Selektoren probieren, sonst PER-NER-Fallback."""
        html = self._get_html(url)
        soup = BeautifulSoup(html, "html.parser")
        contacts: list[FoundationContact] = []
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        tel_page = extract_phone_robust(html)
        for sel in GREMIEN_SELECTORS:
            for node in soup.select(sel):
                chunk = node.get_text(" ", strip=True)
                if len(chunk) < 4:
                    continue
                role, name = self._split_role_name(chunk)
                if not name or len(name) < 3:
                    continue
                contacts.append(
                    FoundationContact(
                        name=name[:200],
                        role=role[:120],
                        organization=org_name,
                        source_url=url,
                        kontakt_telefon=tel_page,
                        scraped_at=now,
                    )
                )
        if not contacts:
            plain = soup.get_text("\n", strip=True)
            contacts.extend(self._fallback_per(plain, url, org_name, now, tel_page))
        return contacts

    def _split_role_name(self, chunk: str) -> tuple[str, str]:
        """Teilt „Vorsitzender Dr. Max Mustermann“ grob in Rolle und Name."""
        for sep in ("–", "-", ":", "|"):
            if sep in chunk:
                a, b = chunk.split(sep, 1)
                if len(b.strip()) >= 4:
                    return a.strip()[:120], b.strip()[:200]
        parts = chunk.split()
        if len(parts) >= 2:
            return " ".join(parts[:-2])[:120] if len(parts) > 2 else "Mitglied", " ".join(parts[-2:])[:200]
        return "Mitglied", chunk[:200]

    def _fallback_per(
        self,
        text: str,
        url: str,
        org_name: str,
        now: datetime,
        tel: Optional[str],
    ) -> list[FoundationContact]:
        """spaCy PER auf Rohtext, wenn keine Liste strukturiert parsbar."""
        nlp = get_nlp_model()
        doc = nlp(text[:12000])
        out: list[FoundationContact] = []
        seen: set[str] = set()
        for ent in doc.ents:
            if ent.label_ != "PER":
                continue
            n = ent.text.strip()
            if len(n) < 5:
                continue
            k = n.lower()
            if k in seen:
                continue
            seen.add(k)
            out.append(
                FoundationContact(
                    name=n[:200],
                    role="Mitglied",
                    organization=org_name,
                    source_url=url,
                    kontakt_telefon=tel,
                    scraped_at=now,
                )
            )
            if len(out) >= 25:
                break
        return out

    @with_retry(max_attempts=3, base_delay_s=0.8)
    def _get_html(self, url: str) -> str:
        """Lädt RoHTML einer öffentlichen Seite."""
        r = self._session.get(url, timeout=25)
        r.raise_for_status()
        return r.text
