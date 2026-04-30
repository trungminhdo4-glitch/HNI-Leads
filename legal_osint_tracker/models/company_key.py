"""Einheitlicher Primärschlüssel für Company-Knoten (register_nr oder synthetischer Hash)."""
from __future__ import annotations

import hashlib
from typing import Optional


def company_register_key(register_nr: Optional[str], firmenname: str, sitz: str = "") -> str:
    """
    Primär: trim register_nr, falls gesetzt.
    Fallback: SHA256(firmenname|sitz) → SYN-<hex> (24 Zeichen), primary-key-tauglich.
    """
    if register_nr and str(register_nr).strip():
        return str(register_nr).strip()
    n = (firmenname or "").strip()
    s = (sitz or "").strip()
    digest = hashlib.sha256(f"{n}|{s}".encode("utf-8")).hexdigest()[:24]
    return f"SYN-{digest}"
