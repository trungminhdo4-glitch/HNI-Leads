"""Dedupe-Schlüssel für Person-Knoten (Anzeigename → stabiler id-String)."""
from __future__ import annotations

import re


def person_node_id(display_name: str) -> str:
    """
    Normalisiert: Kleinbuchstaben, Komma-Namen zu „Vorname Nachname“, nur alphanumerisch + Unterstriche.
    „Max Müller“ und „Müller, Max“ → identischer Schlüssel.
    """
    v = (display_name or "").strip()
    if "," in v:
        parts = [p.strip() for p in v.split(",", 1)]
        if len(parts) == 2:
            v = f"{parts[1]} {parts[0]}".strip()
    v = re.sub(r"\s+", " ", v).lower()
    return re.sub(r"[^a-z0-9]+", "_", v).strip("_") or "unknown"
