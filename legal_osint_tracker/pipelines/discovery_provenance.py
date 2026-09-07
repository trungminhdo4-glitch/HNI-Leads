"""Discovery-Provenance: welches Keyword / welcher Suchpfad erzeugte einen Lead.

Rein deterministisch, kein IO, kein Netzwerk. Schliesst die Luecke zwischen
``SEARCH / KEYWORD`` und ``LEAD``: ``run_discovery_v3`` sucht per
``cfg.schlagwort`` im Handelsregister, hielt das Keyword aber an keiner Stufe
fest (weder Modell noch DB noch Export).

Semantik (bewusst minimal, additiv, rueckwaertskompatibel):
- Pro Lead eine *Liste* (kein Single-String): ein Lead kann ueber mehrere
  Keywords/Suchpfade gefunden werden; Merge bildet die Vereinigung (A+B),
  kein Overwrite.
- Leere Liste = keine Provenance (Legacy/UNKNOWN wird erst in der
  Yield-Schicht dargestellt, nie rueckwirkend erfunden).
- Dedupe case-insensitiv (first-seen gewinnt), leere Eintraege entfallen.
"""

from __future__ import annotations

#: Harte Längenbegrenzung pro Keyword (DB-Spalte bleibt TEXT/JSON, kein Schema-Risiko).
MAX_DISCOVERY_KEYWORD_LEN = 200


def normalize_discovery_keyword(raw: object) -> str:
    """Normalisiert ein Discovery-Keyword (strip + Whitespace kollabieren).

    Gibt ``""`` fuer leere/fehlende/ueberlange-gekuerzte Eingaben zurueck
    (``""`` bedeutet: keine Provenance, wird nie persistiert).
    """
    if raw is None:
        return ""
    text = " ".join(str(raw).split())
    if not text:
        return ""
    return text[:MAX_DISCOVERY_KEYWORD_LEN]


def merge_discovery_keywords(*seqs: object) -> list[str]:
    """Vereinigt Discovery-Keyword-Listen (Reihenfolge-erhaltend, ohne Duplikate).

    Vergleich case-insensitiv (``"Immobilien"`` == ``"immobilien"``),
    first-seen-Schreibweise gewinnt; leere Eintraege entfallen.
    Akzeptiert auch einzelne Strings (defensiv, z. B. aus Alt-JSON).
    """
    seen: set[str] = set()
    out: list[str] = []
    for seq in seqs:
        if seq is None:
            continue
        items = [seq] if isinstance(seq, str) else list(seq)  # type: ignore[arg-type]
        for item in items:
            norm = normalize_discovery_keyword(item)
            if not norm:
                continue
            key = norm.casefold()
            if key in seen:
                continue
            seen.add(key)
            out.append(norm)
    return out
