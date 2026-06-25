r"""HNI Safe Export — Wave 31, read-only safe-export fuer buyer_leads.db.

**Zweck** (Wave 31):
HNI hat seit Wave 28+30 Quality-Mapping, aber `n_export_ready=0` und
keinen sichtbaren, sicheren lokalen Export, der zeigt, was fehlt und
was als naechstes zu reparieren ist.

Dieses Modul baut einen kleinen, read-only Export, der:
  - KEIN DB-Write, KEIN Sheets-Write, KEIN .env-Read
  - Summary-JSON (immer, PII-arm) in `scripts/artifacts/hni_safe_export_summary.json`
  - Optional ID-only-CSV (register_nr + Flags, ohne Namen/Phones/Emails)
    in `scripts/artifacts/hni_safe_export_ids.csv` (nur mit `--write-ids-csv`)
  - Stdout NUR aggregierte Counts + Reason-Verteilung (KEIN PII)

**Standard-Use**:
```powershell
.\.venv\Scripts\python.exe scripts\hni_safe_export.py --no-stdout
.\.venv\Scripts\python.exe scripts\hni_safe_export.py --write-ids-csv --no-stdout
```

**Hard Guards (G-Style)**:
  - G2 Read-only DB (PRAGMA query_only=ON + URI mode=ro)
  - G6 Konstanten statt Magic Numbers
  - G12 Stdout + Summary-JSON ohne PII (kein name/email/phone/ansprechpartner)
  - G8 Path-Sandbox: Output NUR unter `scripts/artifacts/`

**Defensive Defaults**:
  - max_leads cap 10k
  - missing data_source bleibt unveraendert (kein blindes "unknown")
  - schema-survival: jede pruefung ist optional, fehlende Spalte = leeres Signal
  - bad schema -> exit 2 (von main), kein silent fail
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sqlite3
import sys
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

HNI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = HNI_ROOT / "buyer_leads.db"
DEFAULT_OUT_SUMMARY = HNI_ROOT / "scripts" / "artifacts" / "hni_safe_export_summary.json"
DEFAULT_OUT_IDS = HNI_ROOT / "scripts" / "artifacts" / "hni_safe_export_ids.csv"

# Read-only cap (DoS-Hardening)
DEFAULT_MAX_LEADS: int = 10000

# Top-Blocker-Liste (sortiert nach Haeufigkeit)
BLOCKER_CATEGORIES: tuple[str, ...] = (
    "missing_data_source",
    "missing_contact",
    "risk_score_stale",
    "natural_person_review",
    "manual_review",
    "export_ready",
    "suppressed",
)

# Quality-Score-Bucket-Labels
QUALITY_BUCKETS: tuple[str, ...] = (
    "0-19",
    "20-39",
    "40-59",
    "60-79",
    "80-100",
)

# ID-Spalten (Output-Spalten des ID-CSV; nie PII)
ID_OUTPUT_COLUMNS: tuple[str, ...] = (
    "register_nr",
    "rowid",
    "has_phone",
    "has_email",
    "has_data_source",
    "risk_score_stale",
    "is_natural_person",
    "liquidity_missing",
    "is_export_ready",
    "is_suppressed",
    "blocker_count",
    "data_quality_score",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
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


def _val(row: tuple, col_idx: dict[str, int], col: str):
    if col not in col_idx:
        return None
    v = row[col_idx[col]]
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return v
    s = str(v).strip()
    return s if s else None


def _load_suppression_lookup(path: Path | None) -> set[str]:
    """Defensive: kaputt/missing -> leere Set."""
    if path is None:
        path = HNI_ROOT / "data" / "suppression_list.json"
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        log.warning("suppression_list.json kaputt: %s", e)
        return set()
    out: set[str] = set()
    entries: list[Any] = []
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict) and isinstance(data.get("entries"), list):
        entries = data["entries"]
    for entry in entries:
        if isinstance(entry, str):
            if entry.strip():
                out.add(entry.strip().lower())
        elif isinstance(entry, dict):
            for k in ("company", "name", "register_nr", "email"):
                v = entry.get(k)
                if isinstance(v, str) and v.strip():
                    out.add(v.strip().lower())
    return out


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def build_safe_export(
    db_path: Path = DEFAULT_DB,
    *,
    suppression_path: Path | None = None,
    max_leads: int = DEFAULT_MAX_LEADS,
) -> dict[str, Any]:
    """Berechnet den HNI Safe-Export (read-only).

    Returns:
        dict mit:
        - n_total
        - n_export_ready, n_manual_review
        - n_missing_data_source, n_missing_contact
        - n_natural_person_review
        - n_risk_score_stale
        - n_suppressed
        - blocker_top: list[{blocker, count}] (sortiert DESC)
        - data_quality_buckets: dict[bucket -> count]
        - mean_quality_score
        - next_recommended_fix: str (konkrete naechste Aktion)
        - suppression_list_size
    """
    if max_leads <= 0:
        raise ValueError(f"max_leads muss > 0 sein, ist: {max_leads}")

    conn = _open_readonly(db_path)
    try:
        cur = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='buyer_leads'"
        )
        if not cur.fetchone():
            return {"error": "buyer_leads Tabelle fehlt", "n_total": 0}

        wanted_cols = [
            "register_nr",
            "telefon",
            "email",
            "data_source",
            "is_natural_person",
            "risk_score",
            "liquidity_score",
            "firmenname",
        ]
        existing_cols = [c for c in wanted_cols if _has_column(conn, "buyer_leads", c)]
        if "rowid" not in existing_cols:
            existing_cols.insert(0, "rowid")
        if not existing_cols:
            return {"error": "buyer_leads hat keine lesbaren Spalten", "n_total": 0}

        try:
            cur = conn.execute(
                f"SELECT {', '.join(existing_cols)} FROM buyer_leads LIMIT {int(max_leads)}"
            )
            rows = cur.fetchall()
        except sqlite3.Error as e:
            return {"error": f"SELECT failed: {e}", "n_total": 0}
    finally:
        conn.close()

    suppression = _load_suppression_lookup(suppression_path)
    col_idx = {name: i for i, name in enumerate(existing_cols)}

    n_total = len(rows)
    n_export_ready = 0
    n_manual_review = 0
    n_missing_data_source = 0
    n_missing_contact = 0
    n_natural_person_review = 0
    n_risk_score_stale = 0
    n_suppressed = 0
    buckets: dict[str, int] = {b: 0 for b in QUALITY_BUCKETS}
    blockers: dict[str, int] = {b: 0 for b in BLOCKER_CATEGORIES}
    score_total = 0

    for row in rows:
        telefon = _val(row, col_idx, "telefon")
        email_v = _val(row, col_idx, "email")
        data_src = _val(row, col_idx, "data_source")
        is_nat = _val(row, col_idx, "is_natural_person")
        risk = _val(row, col_idx, "risk_score")
        liq = _val(row, col_idx, "liquidity_score")
        reg_nr = _val(row, col_idx, "register_nr")
        firmenname = _val(row, col_idx, "firmenname")

        is_nat_int = 0
        if is_nat is not None:
            try:
                is_nat_int = int(is_nat)
            except (ValueError, TypeError):
                is_nat_int = 0

        risk_f = 0.0
        if risk is not None:
            try:
                risk_f = float(risk)
            except (ValueError, TypeError):
                risk_f = 0.0

        # Categories
        is_missing_data_source = not data_src
        is_missing_contact = not telefon and not email_v
        is_risk_stale = risk is None or risk_f == 0.0
        is_natural_review = is_nat_int == 1
        liq_missing = liq is None
        is_manual = is_natural_review or liq_missing
        is_export = bool(telefon and email_v and risk is not None and reg_nr and risk_f > 0)

        is_suppressed = False
        for lookup in (reg_nr, firmenname):
            if not isinstance(lookup, str):
                continue
            if lookup.strip().lower() in suppression:
                is_suppressed = True
                break

        if is_missing_data_source:
            blockers["missing_data_source"] += 1
            n_missing_data_source += 1
        if is_missing_contact:
            blockers["missing_contact"] += 1
            n_missing_contact += 1
        if is_risk_stale:
            blockers["risk_score_stale"] += 1
            n_risk_score_stale += 1
        if is_natural_review:
            blockers["natural_person_review"] += 1
            n_natural_person_review += 1
        if is_manual:
            blockers["manual_review"] += 1
            n_manual_review += 1
        if is_export:
            blockers["export_ready"] += 1
            n_export_ready += 1
        if is_suppressed:
            blockers["suppressed"] += 1
            n_suppressed += 1

        # Quality score (gleiche Logik wie hni_quality_mapping)
        score = 50
        if is_missing_contact:
            score -= 30
        if is_missing_data_source:
            score -= 25
        if is_risk_stale:
            score -= 15
        if is_manual:
            score -= 10
        if is_natural_review:
            score -= 5
        if is_suppressed:
            score -= 100
        if is_export:
            score += 20
        if score < 0:
            score = 0
        if score > 100:
            score = 100
        score_total += score

        if score < 20:
            buckets["0-19"] += 1
        elif score < 40:
            buckets["20-39"] += 1
        elif score < 60:
            buckets["40-59"] += 1
        elif score < 80:
            buckets["60-79"] += 1
        else:
            buckets["80-100"] += 1

    mean_score = round(score_total / n_total, 1) if n_total else 0.0

    # Top-Blocker (sortiert DESC, ohne export_ready wenn n>0 als "positiv" markiert)
    blocker_top = sorted(
        ({"blocker": b, "count": c} for b, c in blockers.items() if c > 0),
        key=lambda x: -int(x["count"]),
    )

    # Naechste empfohlene Aktion (deterministisch, Block-Hoehe absteigend)
    next_fix = _next_recommended_fix(
        n_total=n_total,
        n_missing_data_source=n_missing_data_source,
        n_missing_contact=n_missing_contact,
        n_risk_score_stale=n_risk_score_stale,
        n_suppressed=n_suppressed,
        n_export_ready=n_export_ready,
        suppression_list_size=len(suppression),
    )

    return {
        "db_path": str(db_path),
        "n_total": n_total,
        "max_leads_used": max_leads,
        "max_leads_cap": DEFAULT_MAX_LEADS,
        "n_export_ready": n_export_ready,
        "n_manual_review": n_manual_review,
        "n_missing_data_source": n_missing_data_source,
        "n_missing_contact": n_missing_contact,
        "n_natural_person_review": n_natural_person_review,
        "n_risk_score_stale": n_risk_score_stale,
        "n_suppressed": n_suppressed,
        "blocker_top": blocker_top,
        "data_quality_buckets": buckets,
        "mean_quality_score": mean_score,
        "suppression_list_size": len(suppression),
        "next_recommended_fix": next_fix,
        "note": (
            "Aggregierte Counts + Score. KEIN PII (kein name/email/phone/ansprechpartner). "
            "Fuer ID-only Arbeitsliste: --write-ids-csv."
        ),
    }


def _next_recommended_fix(
    *,
    n_total: int,
    n_missing_data_source: int,
    n_missing_contact: int,
    n_risk_score_stale: int,
    n_suppressed: int,
    n_export_ready: int,
    suppression_list_size: int,
) -> str:
    """Deterministischer Empfehlungs-String (1 Zeile)."""
    if n_total == 0:
        return "buyer_leads ist leer — keine Empfehlung."
    if n_export_ready == 0 and n_missing_data_source == n_total:
        return (
            f"{n_missing_data_source}/{n_total} Leads ohne data_source — "
            "Apollo-Import via scripts/import_apollo_leads.py --execute befuellt das."
        )
    if n_suppressed == 0 and suppression_list_size == 0:
        return (
            "data/suppression_list.json fehlt — "
            "hni_readonly_scout.py --init-suppression-list initialisiert ohne PII."
        )
    if n_missing_data_source > 0:
        return (
            f"{n_missing_data_source} Leads ohne data_source — "
            "hni_data_source_backfill.py --db-copy <path> --execute-copy fuer Backfill-Test."
        )
    if n_missing_contact > 0:
        return (
            f"{n_missing_contact} Leads ohne Telefon/Email — "
            "Impressum-Backfill via run_impressum_backfill.py."
        )
    if n_risk_score_stale > 0:
        return (
            f"{n_risk_score_stale} Leads mit stale risk_score — "
            "Negativ-News Refresh via run_discovery_v3.py --include-negative-news."
        )
    return "Datenlage OK — keine offenen Blocker im Top-N."


# ---------------------------------------------------------------------------
# ID-only CSV
# ---------------------------------------------------------------------------
def write_id_only_csv(
    db_path: Path,
    out_path: Path,
    *,
    suppression_path: Path | None = None,
    max_leads: int = DEFAULT_MAX_LEADS,
) -> int:
    """Schreibt ID-only Arbeitsliste (KEIN name/email/phone/ansprechpartner).

    Returns:
        Anzahl geschriebener Zeilen
    """
    conn = _open_readonly(db_path)
    try:
        wanted_cols = [
            "register_nr",
            "telefon",
            "email",
            "data_source",
            "is_natural_person",
            "risk_score",
            "liquidity_score",
        ]
        existing_cols = [c for c in wanted_cols if _has_column(conn, "buyer_leads", c)]
        if "rowid" not in existing_cols:
            existing_cols.insert(0, "rowid")
        if not existing_cols:
            return 0
        try:
            cur = conn.execute(
                f"SELECT {', '.join(existing_cols)} FROM buyer_leads LIMIT {int(max_leads)}"
            )
            rows = cur.fetchall()
        except sqlite3.Error:
            return 0
    finally:
        conn.close()

    suppression = _load_suppression_lookup(suppression_path)
    col_idx = {name: i for i, name in enumerate(existing_cols)}

    out: list[dict[str, Any]] = []
    for row in rows:
        telefon = _val(row, col_idx, "telefon")
        email_v = _val(row, col_idx, "email")
        data_src = _val(row, col_idx, "data_source")
        is_nat = _val(row, col_idx, "is_natural_person")
        risk = _val(row, col_idx, "risk_score")
        liq = _val(row, col_idx, "liquidity_score")
        reg_nr = _val(row, col_idx, "register_nr")

        is_nat_int = 0
        if is_nat is not None:
            try:
                is_nat_int = int(is_nat)
            except (ValueError, TypeError):
                is_nat_int = 0
        risk_f = 0.0
        if risk is not None:
            try:
                risk_f = float(risk)
            except (ValueError, TypeError):
                risk_f = 0.0

        is_missing_data_source = not data_src
        is_missing_contact = not telefon and not email_v
        is_risk_stale = risk is None or risk_f == 0.0
        is_natural_review = is_nat_int == 1
        liq_missing = liq is None
        is_manual = is_natural_review or liq_missing
        is_export = bool(telefon and email_v and risk is not None and reg_nr and risk_f > 0)
        is_suppressed = False
        if isinstance(reg_nr, str) and reg_nr.strip().lower() in suppression:
            is_suppressed = True

        # Quality score
        score = 50
        if is_missing_contact:
            score -= 30
        if is_missing_data_source:
            score -= 25
        if is_risk_stale:
            score -= 15
        if is_manual:
            score -= 10
        if is_natural_review:
            score -= 5
        if is_suppressed:
            score -= 100
        if is_export:
            score += 20
        if score < 0:
            score = 0
        if score > 100:
            score = 100

        blocker_count = sum(
            (
                is_missing_data_source,
                is_missing_contact,
                is_risk_stale,
                is_natural_review,
                liq_missing,
                is_suppressed,
            )
        )

        # ID-only: KEIN firmenname, KEIN telefon, KEIN email
        # register_nr: 'unknown' wenn None (sonst ist es eine oeffentliche HR-Nr)
        reg_id = (reg_nr or "").strip() if isinstance(reg_nr, str) else ""
        if not reg_id:
            reg_id = f"rowid:{row[col_idx['rowid']] if 'rowid' in col_idx else 'n/a'}"

        out.append(
            {
                "register_nr": reg_id,
                "rowid": str(row[col_idx["rowid"]] if "rowid" in col_idx else ""),
                "has_phone": "true" if telefon else "false",
                "has_email": "true" if email_v else "false",
                "has_data_source": "false" if is_missing_data_source else "true",
                "risk_score_stale": "true" if is_risk_stale else "false",
                "is_natural_person": "true" if is_nat_int == 1 else "false",
                "liquidity_missing": "true" if liq_missing else "false",
                "is_export_ready": "true" if is_export else "false",
                "is_suppressed": "true" if is_suppressed else "false",
                "blocker_count": str(blocker_count),
                "data_quality_score": str(score),
            }
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(ID_OUTPUT_COLUMNS))
        w.writeheader()
        w.writerows(out)
    return len(out)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _resolve_safe_output_path(
    out_path: Path, *, allowed_dir: Path = HNI_ROOT / "scripts" / "artifacts"
) -> Path:
    """G8: Pfad-Sandbox. Output NUR unter `scripts/artifacts/`."""
    try:
        resolved_out = out_path.resolve()
        resolved_allowed = allowed_dir.resolve()
        resolved_out.relative_to(resolved_allowed)
    except ValueError:
        raise ValueError(f"Output-Pfad nicht unter {allowed_dir}: {out_path}") from None
    return resolved_out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "HNI Safe Export — read-only, PII-arm. "
            "Summary-JSON (immer), optional ID-only CSV (nur mit --write-ids-csv). "
            "KEIN DB-Write, KEIN Sheets, KEIN .env-Read."
        )
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_SUMMARY)
    parser.add_argument(
        "--ids-out",
        type=Path,
        default=DEFAULT_OUT_IDS,
        help="Zielpfad fuer ID-only CSV (nur mit --write-ids-csv)",
    )
    parser.add_argument(
        "--suppression-list",
        type=Path,
        default=HNI_ROOT / "data" / "suppression_list.json",
    )
    parser.add_argument(
        "--max-leads",
        type=int,
        default=DEFAULT_MAX_LEADS,
        help=f"Cap (default {DEFAULT_MAX_LEADS}, DoS-Hardening)",
    )
    parser.add_argument(
        "--write-ids-csv",
        action="store_true",
        help="Schreibe ID-only Arbeitsliste (KEIN name/email/phone). Default: aus.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Warnings werden zu Hard-Failures (nur fuer CI/Cron).",
    )
    parser.add_argument(
        "--no-stdout",
        action="store_true",
        help="Kein stdout-Output (nur Datei).",
    )
    args = parser.parse_args(argv)

    if not args.db.exists():
        print(f"FEHLER: DB fehlt: {args.db}", file=sys.stderr)
        return 2

    try:
        summary = build_safe_export(
            args.db,
            suppression_path=args.suppression_list,
            max_leads=args.max_leads,
        )
    except (FileNotFoundError, sqlite3.Error, ValueError) as e:
        err = {"error": f"build_safe_export failed: {e}"}
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 2

    if "error" in summary and summary.get("n_total", 0) == 0:
        print(json.dumps(summary, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

    # G8 Path-Sandbox
    try:
        _resolve_safe_output_path(args.out)
    except ValueError as e:
        print(f"FEHLER: {e}", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    n_ids = 0
    if args.write_ids_csv:
        try:
            _resolve_safe_output_path(args.ids_out)
        except ValueError as e:
            print(f"FEHLER: {e}", file=sys.stderr)
            return 1
        n_ids = write_id_only_csv(
            args.db,
            args.ids_out,
            suppression_path=args.suppression_list,
            max_leads=args.max_leads,
        )

    if not args.no_stdout:
        print("Wave 31 HNI Safe Export:")
        print(f"  DB (read-only):                 {summary['db_path']}")
        print(
            f"  Total (capped):                 {summary['n_total']} (cap {summary['max_leads_used']})"
        )
        print(f"  Export-ready:                   {summary['n_export_ready']}")
        print(f"  Manual-review:                  {summary['n_manual_review']}")
        print(f"  Missing data_source:            {summary['n_missing_data_source']}")
        print(f"  Missing contact:                {summary['n_missing_contact']}")
        print(f"  Natural-person review:          {summary['n_natural_person_review']}")
        print(f"  Risk-score stale:               {summary['n_risk_score_stale']}")
        print(f"  Suppressed:                     {summary['n_suppressed']}")
        print(f"  Suppression-List size:          {summary['suppression_list_size']}")
        print(f"  Mean quality score (0-100):     {summary['mean_quality_score']}")
        print("  Data-quality buckets:")
        for b in QUALITY_BUCKETS:
            print(f"    - {b:6} {summary['data_quality_buckets'][b]}")
        if summary["blocker_top"]:
            print("  Top blockers:")
            for b in summary["blocker_top"][:5]:
                print(f"    - {b['blocker']:25} {b['count']}")
        print()
        print(f"  Next recommended fix: {summary['next_recommended_fix']}")
        print()
        print(f"Summary-JSON:  {args.out}")
        if args.write_ids_csv:
            print(f"ID-CSV:        {args.ids_out} ({n_ids} Zeilen, PII-arm)")
        else:
            print("ID-CSV:        nicht geschrieben (default; --write-ids-csv fuer ID-only Liste)")
        print()
        print("(KEIN PII im Summary-JSON: keine Namen, Emails, Phones, Ansprechpartner)")

    if args.strict:
        warnings: list[str] = []
        if summary["n_export_ready"] == 0:
            warnings.append("n_export_ready=0 (Datenlage: alle Leads brauchen Backfill)")
        if summary["suppression_list_size"] == 0:
            warnings.append("data/suppression_list.json fehlt (fail-closed, aber leer)")
        if warnings:
            print()
            print(f"STRICT-MODE: {len(warnings)} Warning(s) als Hard-Failures behandelt")
            for w in warnings:
                print(f"  - {w}")
            return 1

    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    raise SystemExit(main())
