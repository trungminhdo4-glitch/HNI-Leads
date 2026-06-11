"""
Liest Homeowner-Scraper-Ausgaben (CSV, JSONL) und mappt auf das Cross-Reference-Format.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from pydantic import BaseModel, ConfigDict, field_validator

from legal_osint_tracker.pipelines.cross_reference import _extract_plz, _normalize_name, _normalize_phone

logger = logging.getLogger(__name__)

_DEFAULT_DT = datetime(1970, 1, 1, tzinfo=timezone.utc)


class HomeownerListing(BaseModel):
    """Eine Homeowner-Immobilienzeile (Scraper-Output, normalisiert)."""

    model_config = ConfigDict(frozen=True)

    url: str
    title: str
    price_eur: float | None
    bezirk: str | None
    address_raw: str | None
    kontakt_name: str | None
    kontakt_email: str | None
    kontakt_telefon: str | None
    raw_text: str
    scraped_at: datetime

    @field_validator("scraped_at", mode="before")
    @classmethod
    def _parse_dt(cls, v: object) -> datetime:
        if isinstance(v, datetime):
            return v if v.tzinfo is None else v.replace(tzinfo=None)
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return _DEFAULT_DT.replace(tzinfo=None)
        s = str(v).strip()
        if not s:
            return _DEFAULT_DT.replace(tzinfo=None)
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(s[:19], fmt).replace(tzinfo=None)
            except ValueError:
                continue
        try:
            return pd.Timestamp(s).to_pydatetime().replace(tzinfo=None)
        except Exception:
            return _DEFAULT_DT.replace(tzinfo=None)


def _row_to_listing(row: dict[str, Any], url_fallback: str) -> HomeownerListing:
    """Baut ``HomeownerListing`` aus flexiblen Spaltennamen (ohne harte KeyError)."""
    u = (row.get("url") or row.get("link") or url_fallback or "").strip()
    title = str(row.get("title") or row.get("titel") or row.get("headline") or "")
    price = row.get("price_eur")
    if price is None and row.get("price") is not None:
        try:
            price = float(str(row.get("price")).replace(".", "").replace(",", "."))
        except (TypeError, ValueError):
            price = None
    if price is not None and not isinstance(price, (int, float)):
        try:
            price = float(price)
        except (TypeError, ValueError):
            price = None
    raw = str(row.get("raw_text") or row.get("text") or row.get("description") or "")
    st = row.get("scraped_at")
    if st is None:
        st = row.get("entdeckt_am")
    if st is None:
        st = row.get("created_at")
    if not raw and title:
        raw = title
    return HomeownerListing(
        url=u or url_fallback,
        title=title,
        price_eur=price,
        bezirk=(str(row.get("bezirk") or row.get("district") or "").strip() or None),
        address_raw=(str(row.get("address_raw") or row.get("address") or "").strip() or None),
        kontakt_name=(str(row.get("kontakt_name") or row.get("seller_name") or row.get("name") or "").strip() or None),
        kontakt_email=(str(row.get("kontakt_email") or row.get("email") or "").strip() or None),
        kontakt_telefon=(str(row.get("kontakt_telefon") or row.get("phone") or row.get("telefon") or "").strip() or None),
        raw_text=raw,
        scraped_at=st,  # type: ignore[arg-type]
    )


class HomeownerAdapter:
    """CSV/JSONL-Import und Konvertierung für die Cross-Reference-Homeowner-Liste."""

    def load(self, path: Path) -> list[HomeownerListing]:
        """Lädt Anzeigen aus CSV oder JSONL; fehlende Spalten führen zu leeren Defaults (kein Abbruch)."""
        p = path.expanduser().resolve()
        if not p.is_file():
            logger.warning("Homeowner-Datei fehlt: %s", p)
            return []
        suf = p.suffix.lower()
        if suf == ".jsonl" or p.name.endswith(".jsonl"):
            return self._load_jsonl(p)
        if suf in (".csv", ".tsv", ".txt"):
            return self._load_csv(p)
        logger.warning("Unbekannte Dateiendung, versuche CSV: %s", p)
        return self._load_csv(p)

    def _load_jsonl(self, path: Path) -> list[HomeownerListing]:
        out: list[HomeownerListing] = []
        with path.open(encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                s = line.strip()
                if not s:
                    continue
                try:
                    row = json.loads(s)
                except json.JSONDecodeError as e:
                    logger.warning("JSONL Zeile %s übersprungen: %s", i + 1, e)
                    continue
                if not isinstance(row, dict):
                    continue
                u = str(row.get("url") or f"jsonl-line-{i}")
                out.append(_row_to_listing(row, u))
        return out

    def _load_csv(self, path: Path) -> list[HomeownerListing]:
        def _read_csv(enc: str) -> pd.DataFrame:
            try:
                return pd.read_csv(path, encoding=enc, on_bad_lines="skip")
            except TypeError:
                return pd.read_csv(path, encoding=enc, error_bad_lines=False, warn_bad_lines=False)  # type: ignore[call-arg]

        try:
            df = _read_csv("utf-8")
        except Exception as e1:
            logger.warning("UTF-8 CSV fehlgeschlagen (%s), versuche latin-1: %s", e1, path)
            try:
                df = _read_csv("latin-1")
            except Exception as e2:
                logger.exception("CSV-Lesen fehlgeschlagen: %s", e2)
                return []
        out: list[HomeownerListing] = []
        for idx, r in df.iterrows():
            row = {str(k): (v if not (isinstance(v, float) and pd.isna(v)) else None) for k, v in r.items()}
            fb = f"csv-row-{idx}"
            out.append(_row_to_listing(row, str(row.get("url") or fb)))
        return out

    def to_property_match_input(self, listings: list[HomeownerListing]) -> list[dict[str, str]]:
        """Gleiches Shape wie ``load_homeowner_leads`` für ``CrossReferenceMatcher``."""
        rows: list[dict[str, str]] = []
        for h in listings:
            name_src = h.kontakt_name or h.title or ""
            addr = h.address_raw or h.bezirk or ""
            name = str(name_src)
            rows.append(
                {
                    "id": h.url,
                    "name": name,
                    "name_norm": _normalize_name(name),
                    "address": str(addr),
                    "plz": _extract_plz(str(addr)),
                    "phone_e164": _normalize_phone(str(h.kontakt_telefon or "")),
                }
            )
        return rows
