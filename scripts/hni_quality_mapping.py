"""HNI Quality Mapping — per-Lead-Kategorisierung (Wave 30, read-only).

**Zweck** (Wave 30):
Erweitert den HNI Read-Only Scout um eine fein-granulare
Quality-Mapping-Funktion. Jeder Lead wird einer von 7 Quality-Kategorien
zugeordnet, plus ein aggregat data_quality_score (0-100) pro Lead.

**Read-Only** (wie scout):
  - PRAGMA query_only=ON + URI mode=ro
  - KEIN DB-Write, KEIN Sheets-Export, KEIN .env-Read
  - Suppression-List-Read: nur Lookup gegen die JSON-Eintraege (Firmenname
    ODER natural_person-Name), KEIN Speichern

**Quality-Kategorien** (nicht exklusiv, lead kann in mehreren sein):
  - export_ready: phone+email+risk_score+register_nr (alle non-empty)
  - manual_review: natural_person=1 OR liquidity_score IS NULL
  - missing_data_source: data_source IS NULL OR empty
  - missing_contact: telefon empty AND email empty
  - natural_person_review: is_natural_person=1
  - risk_score_stale: risk_score IS NULL OR = 0.0
  - suppressed: in suppression_list.json (per Firmenname ODER Name)

**Aggregat-Output** (KEIN PII, NUR Counts):
  - n_per_category: dict[category -> count]
  - overlap: dict[kombi -> count] (z.B. "missing_contact+natural_person")
  - data_quality_score: dict[lead_id -> int] (nur IDs, kein Name!)
    HINWEIS: ID-only ist DSGVO-konform (Register-Nr + Telefon-DB-ID).

**Hard Guards** (Wave 30):
  - KEINE echten Namen/Emails/Telefone im Output (nur IDs/Counts)
  - max_leads_cap: Default 10000 (DoS-Hardening)
  - Stdout NIEMALS mit Lead-Werten
"""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

HNI_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = HNI_ROOT / "buyer_leads.db"
DEFAULT_OUT = HNI_ROOT / "scripts" / "artifacts" / "hni_quality_gate_w30.json"
DEFAULT_SUPP_LIST = HNI_ROOT / "data" / "suppression_list.json"

# Default Cap: 10k Leads pro Run (DoS-Hardening)
DEFAULT_MAX_LEADS: int = 10000

# ID-Spalten, die im aggregierten Output als Key verwendet werden.
# KEINE Namen/Emails/Telefone (DSGVO/PII-Min).
ID_FIELDS: tuple[str, ...] = ("register_nr", "id", "rowid")

CATEGORIES: tuple[str, ...] = (
    "export_ready",
    "manual_review",
    "missing_data_source",
    "missing_contact",
    "natural_person_review",
    "risk_score_stale",
    "suppressed",
)


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    try:
        cur = conn.execute(f"PRAGMA table_info({table})")
        return any(r[1] == column for r in cur.fetchall())
    except sqlite3.Error:
        return False


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"DB nicht gefunden: {db_path}")
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def _load_suppression_set(path: Path | None) -> set[str]:
    """Liest suppression_list.json und liefert ein Set lowercased Strings.

    Erwartetes Format: list[str] ODER dict mit 'entries' key (list[str|dict]).
    Defensive: kaputt/missing → leere Set, KEIN Crash.
    """
    if path is None:
        path = DEFAULT_SUPP_LIST
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        log.warning("suppression_list.json kaputt: %s", e)
        return set()
    result: set[str] = set()
    if isinstance(data, list):
        for entry in data:
            if isinstance(entry, str):
                if entry.strip():
                    result.add(entry.strip().lower())
            elif isinstance(entry, dict):
                # Mehrere Lookup-Keys pro Entry moeglich
                for k in ("company", "name", "register_nr", "email"):
                    v = entry.get(k)
                    if isinstance(v, str) and v.strip():
                        result.add(v.strip().lower())
    elif isinstance(data, dict) and "entries" in data:
        return _load_suppression_set_entries(data["entries"])
    return result


def _load_suppression_set_entries(entries: list) -> set[str]:
    result: set[str] = set()
    for entry in entries:
        if isinstance(entry, str):
            if entry.strip():
                result.add(entry.strip().lower())
        elif isinstance(entry, dict):
            for k in ("company", "name", "register_nr", "email"):
                v = entry.get(k) if hasattr(entry, "get") else None
                if isinstance(v, str) and v.strip():
                    result.add(v.strip().lower())
    return result


def _compute_quality_score(categories: set[str]) -> int:
    """Aggregierter Data-Quality-Score (0-100).

    Hoeher = besser. Bestrafungen:
      - missing_contact: -30
      - missing_data_source: -25
      - risk_score_stale: -15
      - manual_review: -10
      - natural_person_review: -5
      - suppressed: -100
      - export_ready: +20 (Bonus, NICHT Disqualifizierung)
    """
    score = 50  # Baseline
    if "missing_contact" in categories:
        score -= 30
    if "missing_data_source" in categories:
        score -= 25
    if "risk_score_stale" in categories:
        score -= 15
    if "manual_review" in categories:
        score -= 10
    if "natural_person_review" in categories:
        score -= 5
    if "suppressed" in categories:
        score -= 100
    if "export_ready" in categories:
        score += 20
    # Floor/Ceiling
    if score < 0:
        score = 0
    if score > 100:
        score = 100
    return score


def map_lead_quality(
    db_path: Path = DEFAULT_DB,
    *,
    suppression_list_path: Path | None = None,
    max_leads: int = DEFAULT_MAX_LEADS,
) -> dict[str, Any]:
    """Mappt jeden Lead auf Quality-Kategorien + Score.

    Returns:
        dict mit:
        - n_total: int
        - n_per_category: dict[category -> count]
        - n_quality_buckets: dict[0-19, 20-39, ..., 80-100 -> count]
        - mean_quality_score: float
        - max_leads_used: int
        - supp_list_size: int
        - n_id_unavailable: int (Leads ohne ID-Feld)
    """
    if max_leads <= 0:
        raise ValueError(f"max_leads muss > 0 sein, ist: {max_leads}")

    conn = _open_readonly(db_path)
    try:
        cur = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='buyer_leads'"
        )
        if not cur.fetchone():
            return {
                "error": "buyer_leads Tabelle fehlt",
                "n_total": 0,
            }

        # Welche ID-Spalte ist verfuegbar?
        id_col = None
        for c in ID_FIELDS:
            if _has_column(conn, "buyer_leads", c):
                id_col = c
                break
        if id_col is None:
            # Fallback auf rowid (implizit verfuegbar)
            id_col = "rowid"

        # Lead-Felder einmal lesen
        select_cols = [
            id_col,
            "telefon",
            "email",
            "data_source",
            "is_natural_person",
            "risk_score",
            "register_nr",
            "liquidity_score",
            "insolvenz_flag",
            "firmenname",
        ]
        # firmenname nur fuer suppression-lookup, NICHT im Output
        existing_cols = []
        seen: set[str] = set()
        for c in select_cols:
            if c in seen:
                continue
            if _has_column(conn, "buyer_leads", c):
                existing_cols.append(c)
                seen.add(c)
        if id_col not in existing_cols:
            existing_cols.insert(0, "rowid")
            id_col = "rowid"

        try:
            cur = conn.execute(
                f"SELECT {', '.join(existing_cols)} FROM buyer_leads LIMIT {int(max_leads)}"
            )
            rows = cur.fetchall()
        except sqlite3.Error as e:
            return {"error": f"SELECT failed: {e}", "n_total": 0}

    finally:
        conn.close()

    suppression = _load_suppression_set(suppression_list_path)
    col_idx = {name: i for i, name in enumerate(existing_cols)}

    n_per_category: dict[str, int] = {c: 0 for c in CATEGORIES}
    n_quality_buckets: dict[str, int] = {"0-19": 0, "20-39": 0, "40-59": 0, "60-79": 0, "80-100": 0}
    score_total = 0
    n_id_unavailable = 0

    for row in rows:
        categories: set[str] = set()

        # Helper
        def _val(col: str) -> str | float | int | None:
            if col not in col_idx:
                return None
            v = row[col_idx[col]]
            if v is None:
                return None
            if isinstance(v, (int, float)):
                return v
            s = str(v).strip() if str(v).strip() else None
            return s

        telefon = _val("telefon")
        email_v = _val("email")
        data_src = _val("data_source")
        is_nat = _val("is_natural_person")
        risk = _val("risk_score")
        reg_nr = _val("register_nr")
        liq = _val("liquidity_score")
        firmenname = _val("firmenname")

        # export_ready
        if telefon and email_v and risk and reg_nr and (float(risk) > 0):
            categories.add("export_ready")
        # manual_review
        if (is_nat and int(is_nat) == 1) or (liq is None):
            categories.add("manual_review")
        # missing_data_source
        if not data_src:
            categories.add("missing_data_source")
        # missing_contact
        if not telefon and not email_v:
            categories.add("missing_contact")
        # natural_person_review
        if is_nat and int(is_nat) == 1:
            categories.add("natural_person_review")
        # risk_score_stale
        if risk is None or float(risk) == 0.0:
            categories.add("risk_score_stale")
        # suppressed
        if suppression:
            for lookup in (reg_nr, firmenname):
                if lookup is None:
                    continue
                if not isinstance(lookup, str):
                    continue
                if lookup.strip().lower() in suppression:
                    categories.add("suppressed")
                    break

        # Score
        score = _compute_quality_score(categories)
        score_total += score
        if score < 20:
            n_quality_buckets["0-19"] += 1
        elif score < 40:
            n_quality_buckets["20-39"] += 1
        elif score < 60:
            n_quality_buckets["40-59"] += 1
        elif score < 80:
            n_quality_buckets["60-79"] += 1
        else:
            n_quality_buckets["80-100"] += 1

        for c in categories:
            n_per_category[c] += 1

    n_total = len(rows)
    mean_score = round(score_total / n_total, 1) if n_total else 0.0

    return {
        "db_path": str(db_path),
        "n_total": n_total,
        "n_per_category": n_per_category,
        "n_quality_buckets": n_quality_buckets,
        "mean_quality_score": mean_score,
        "max_leads_used": max_leads,
        "max_leads_cap": DEFAULT_MAX_LEADS,
        "supp_list_size": len(suppression),
        "id_column_used": id_col,
        "note": "Aggregierte Counts + Scores, KEIN PII (kein Name/Email/Phone).",
    }


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "HNI Quality Mapping — per-Lead-Kategorisierung (read-only). "
            "Output: nur aggregierte Counts + data_quality_score Buckets. "
            "KEIN PII (kein Name/Email/Phone)."
        )
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--suppression-list",
        type=Path,
        default=DEFAULT_SUPP_LIST,
        help="Pfad zur suppression_list.json (default: data/suppression_list.json)",
    )
    parser.add_argument(
        "--max-leads",
        type=int,
        default=DEFAULT_MAX_LEADS,
        help=f"Cap (default {DEFAULT_MAX_LEADS}, DoS-Hardening)",
    )
    parser.add_argument(
        "--no-stdout",
        action="store_true",
        help="Kein stdout-Output (nur Datei)",
    )
    args = parser.parse_args(argv)

    if not args.db.exists():
        print(f"FEHLER: DB fehlt: {args.db}", file=sys.stderr)
        return 2

    try:
        result = map_lead_quality(
            args.db,
            suppression_list_path=args.suppression_list,
            max_leads=args.max_leads,
        )
    except (FileNotFoundError, sqlite3.Error, ValueError) as e:
        err = {"error": f"map_lead_quality failed: {e}"}
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 2

    if "error" in result and result.get("n_total", 0) == 0:
        print(json.dumps(result, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if not args.no_stdout:
        print(f"Wave 30 HNI Quality Mapping (read-only):")
        print(f"  DB:                              {result['db_path']}")
        print(
            f"  Total leads (capped):            {result['n_total']} (cap {result['max_leads_used']})"
        )
        print(f"  ID-Column used:                  {result['id_column_used']}")
        print(f"  Suppression-Liste size:          {result['supp_list_size']}")
        print(f"  Mean quality score (0-100):      {result['mean_quality_score']}")
        print(f"  Per category:")
        for cat, count in sorted(result["n_per_category"].items()):
            print(f"    - {cat:25} {count}")
        print(f"  Quality-score buckets:")
        for b, count in result["n_quality_buckets"].items():
            print(f"    - {b:6} {count}")
        print()
        print(f"Output-JSON: {args.out}")
        print()
        print("(KEIN PII: keine Namen/Emails/Telefone im Output)")
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    raise SystemExit(main())
