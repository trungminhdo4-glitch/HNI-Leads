from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import phonenumbers
from rapidfuzz import fuzz
from sqlalchemy import create_engine, text


def _normalize_name(s: str) -> str:
    v = (s or "").strip()
    if "," in v:
        parts = [p.strip() for p in v.split(",", 1)]
        if len(parts) == 2:
            v = f"{parts[1]} {parts[0]}".strip()
    v = re.sub(r"\s+", " ", v)
    return v.lower()


def _extract_plz(s: str) -> str:
    m = re.search(r"\b\d{5}\b", s or "")
    return m.group(0) if m else ""


def _normalize_phone(s: str) -> str:
    raw = re.sub(r"[^\d+]", "", s or "")
    if not raw:
        return ""
    try:
        n = phonenumbers.parse(raw, "DE")
        if not phonenumbers.is_valid_number(n):
            return ""
        return phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)
    except Exception:
        return ""


def _detect_leads_table(db_path: str) -> str:
    with sqlite3.connect(db_path) as con:
        rows = con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    names = [r[0] for r in rows]
    for cand in ("leads", "scraped_leads", "seller_leads"):
        if cand in names:
            return cand
    for n in names:
        if "lead" in n.lower():
            return n
    raise RuntimeError("Keine Leads-Tabelle in Homeowner-DB gefunden.")


def _table_columns(db_path: str, table: str) -> set[str]:
    with sqlite3.connect(db_path) as con:
        rows = con.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(r[1]) for r in rows}


def _first_existing(cols: set[str], *cands: str) -> str:
    for c in cands:
        if c in cols:
            return c
    return ""


def load_homeowner_leads(db_path: str) -> list[dict]:
    """Liest Verkäufer-Leads aus der Homeowner-SQLite-DB (Schema wird dynamisch erkannt)."""
    if not db_path or not Path(db_path).exists():
        return []
    table = _detect_leads_table(db_path)
    cols = _table_columns(db_path, table)
    name_col = _first_existing(cols, "seller_name", "name", "owner_name", "contact_name")
    addr_col = _first_existing(cols, "address", "seller_address", "location")
    phone_col = _first_existing(cols, "phone", "seller_phone", "telefon")
    id_col = _first_existing(cols, "id", "lead_id", "uuid")
    if not name_col:
        return []

    select_cols = [c for c in [id_col, name_col, addr_col, phone_col] if c]
    sql = f"SELECT {', '.join(select_cols)} FROM {table}"
    engine = create_engine(f"sqlite:///{db_path}", echo=False)
    with engine.connect() as conn:
        rows = conn.execute(text(sql)).mappings().all()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        name = d.get(name_col) or ""
        addr = d.get(addr_col) or ""
        phone = d.get(phone_col) or ""
        out.append(
            {
                "id": str(d.get(id_col) or ""),
                "name": str(name),
                "name_norm": _normalize_name(str(name)),
                "address": str(addr),
                "plz": _extract_plz(str(addr)),
                "phone_e164": _normalize_phone(str(phone)),
            }
        )
    return out


@dataclass
class CrossReferenceConfig:
    homeowner_db_path: str = ""
    fuzzy_name_threshold: int = 85
    score_bonus: int = 30


class CrossReference:
    """Kombiniert Homeowner-Zeilen aus der SQLite-DB (Pfad) und optionale vorgeladene Zeilen."""

    @staticmethod
    def run(
        cfg: CrossReferenceConfig,
        listings: list[dict] | None = None,
    ) -> list[dict[str, str]]:
        """Gibt die effektive Homeowner-Liste (``load_homeowner_leads``-Shape) zurück."""
        from pathlib import Path

        path_ok = bool(cfg.homeowner_db_path) and Path(cfg.homeowner_db_path).exists()
        base = load_homeowner_leads(cfg.homeowner_db_path) if path_ok else []
        return base + (listings or [])


class CrossReferenceMatcher:
    def __init__(self, cfg: CrossReferenceConfig, listings: list[dict] | None = None):
        self.cfg = cfg
        merged = CrossReference.run(cfg, listings=listings)
        self.homeowners = merged
        self.enabled = bool(self.homeowners)

    def match_person(self, person_name: str, address_or_plz: str = "", phone: str = "") -> bool:
        if not self.enabled:
            return False
        n1 = _normalize_name(person_name)
        plz = _extract_plz(address_or_plz)
        p = _normalize_phone(phone)
        for h in self.homeowners:
            name_ok = fuzz.ratio(n1, h["name_norm"]) >= self.cfg.fuzzy_name_threshold
            if not name_ok:
                continue
            plz_ok = bool(plz and h["plz"] and plz == h["plz"])
            phone_ok = bool(p and h["phone_e164"] and p == h["phone_e164"])
            if plz_ok or phone_ok:
                return True
        return False

