"""
Bundesanzeiger über PyPI-Paket ``deutschland`` (bundesAPI): keine Playwright-/CAPTCHA-Pflege hier.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, date, datetime
from typing import Any, Optional
from urllib.parse import quote_plus

from legal_osint_tracker.models.entities import AnnouncementRecord

logger = logging.getLogger(__name__)


def extract_betrag(volltext: str) -> Optional[float]:
    """
    Extrahiert den höchsten gefundenen EUR-Betrag aus Fließtext (deutsche Schreibweise).
    Muster u. a. „2.500.000,00 EUR“, „EUR 2.500.000“.
    """
    if not volltext:
        return None
    pattern = re.compile(
        r"(?P<a>\d{1,3}(?:\.\d{3})*(?:,\d{2})?)\s*EUR"
        r"|EUR\s*(?P<b>\d{1,3}(?:\.\d{3})*(?:,\d{2})?|\d{1,3}(?:\.\d{3})*)",
        re.IGNORECASE,
    )
    amounts: list[float] = []
    for m in pattern.finditer(volltext):
        raw = (m.group("a") or m.group("b") or "").strip()
        val = _parse_de_amount(raw)
        if val is not None:
            amounts.append(val)
    return max(amounts) if amounts else None


def _parse_de_amount(raw: str) -> Optional[float]:
    s = (raw or "").strip().replace("\xa0", " ")
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def _snippet(text: Optional[str], limit: int = 500) -> Optional[str]:
    if not text:
        return None
    t = text.strip()
    if len(t) <= limit:
        return t
    return t[:limit]


class BundesanzeigerClient:
    """
    Wrapper um ``deutschland.bundesanzeiger.Bundesanzeiger``:
    Dict-Ergebnisse → ``AnnouncementRecord`` mit Keyword-Klassifikation.
    """

    def __init__(self, *, page_limit: int = 1) -> None:
        self._page_limit = page_limit

    def get_reports(self, firmenname: str) -> list[AnnouncementRecord]:
        try:
            from deutschland.bundesanzeiger import Bundesanzeiger

            ba = Bundesanzeiger()
            raw: dict[str, Any] = ba.get_reports(firmenname, page_limit=self._page_limit)
            base_url = (
                "https://www.bundesanzeiger.de/pub/de/suche?"
                f"fulltext={quote_plus(firmenname)}"
            )
            now = datetime.now(UTC)
            out: list[AnnouncementRecord] = []

            for report_id, payload in raw.items():
                if not isinstance(payload, dict):
                    continue
                report_text = payload.get("report") or ""
                title = str(payload.get("name") or "")
                company = str(payload.get("company") or firmenname)
                blob = f"{title}\n{report_text}"

                kat = self._classify_by_keywords(blob)
                betrag = extract_betrag(report_text)
                betrag_roh = None  # optional: erste Treffer-Zeichenkette — hier nur numerischer Output

                dt_raw = payload.get("date")
                pub: Optional[date] = None
                if hasattr(dt_raw, "date"):
                    pub = dt_raw.date()  # type: ignore[union-attr]
                elif isinstance(dt_raw, date):
                    pub = dt_raw

                snip = _snippet(report_text, 500)

                out.append(
                    AnnouncementRecord(
                        firmen_id=report_id,
                        firmenname=company,
                        publikationsdatum=pub,
                        kategorie=kat,
                        betrag_eur=betrag,
                        betrag_roh=betrag_roh,
                        volltext_snippet=snip,
                        quelle_url=base_url,
                        abfrage_timestamp=now,
                    )
                )

            return out
        except (AttributeError, ImportError, KeyError, TypeError) as exc:
            logger.warning(
                "BundesanzeigerClient: deutschland-Package fehlgeschlagen "
                "für '%s' (wahrscheinlich DOM-Änderung): %s",
                firmenname,
                exc,
            )
            return []
        except Exception as exc:
            logger.error(
                "BundesanzeigerClient: unerwarteter Fehler für '%s': %s",
                firmenname,
                exc,
            )
            return []

    def _classify_by_keywords(self, volltext: str) -> str:
        """
        Gibt zurück: Kapitalerhöhung, Gesellschafterwechsel, Liquidation,
        Jahresabschluss, oder Sonstige.
        """
        t = (volltext or "").lower()
        kap = ("kapitalerhöhung", "stammkapital erhöht", "kapitalerhöhun")
        if any(k in t for k in kap):
            return "Kapitalerhöhung"
        gew = ("gesellschafterwechsel", "geschäftsanteile", "abtretung")
        if any(k in t for k in gew):
            return "Gesellschafterwechsel"
        liq = ("liquidation", "auflösung", "abwicklung")
        if any(k in t for k in liq):
            return "Liquidation"
        ja = ("jahresabschluss", "konzernabschluss", "lagebericht")
        if any(k in t for k in ja):
            return "Jahresabschluss"
        return "Sonstige"
