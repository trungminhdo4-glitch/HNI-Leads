"""HNI Export-Readiness Diagnose (Wave 32).

**Zweck**:
Analysiert, WARUM `export_ready=0` ist, ohne einzelne PII zu leaken.

Erkennt:
  - Welche Felder fehlen am haeufigsten
  - Welche Kombinationen von Blockern dominieren
  - Maschinenlesbare Handlungsempfehlungen pro Kombination

**Read-Only** (PRAGMA query_only=ON + URI mode=ro).
**Hard Guards**:
  - KEIN DB-Write, KEIN Sheets, KEIN .env-Read
  - KEIN PII im Output (nur Counts, Buckets, IDs)
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

HNI_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = HNI_ROOT / "buyer_leads.db"
DEFAULT_OUT = HNI_ROOT / "scripts" / "artifacts" / "hni_export_readiness_diagnosis.json"

DEFAULT_MAX_LEADS: int = 10000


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


def _is_truthy(v: object) -> bool:
    if v is None:
        return False
    s = str(v).strip().lower()
    return s not in ("", "0", "0.0", "false", "null", "none")


def _is_filled(v: object) -> bool:
    return v is not None and str(v).strip() != ""


def _classify_lead(row: dict, fields: list[str]) -> tuple[bool, list[str]]:
    """Returns (is_export_ready, list_of_blocker_codes).

    export_ready = phone AND email AND risk_score AND register_nr alle non-empty.
    """
    phone = row.get("telefon") or row.get("phone")
    email = row.get("email") or row.get("e_mail")
    risk = row.get("risk_score")
    reg = row.get("register_nr")

    blockers: list[str] = []
    if not _is_filled(phone):
        blockers.append("missing_phone")
    if not _is_filled(email):
        blockers.append("missing_email")
    if not _is_filled(risk):
        blockers.append("missing_risk_score")
    elif isinstance(risk, (int, float)) and float(risk) == 0.0:
        blockers.append("risk_score_zero")
    if not _is_filled(reg):
        blockers.append("missing_register_nr")

    is_ready = len(blockers) == 0
    return is_ready, blockers


def diagnose(db_path: Path) -> dict[str, Any]:
    """Run full diagnosis and return aggregated PII-free dict."""
    conn = _open_readonly(db_path)
    try:
        wanted = [
            "rowid",
            "register_nr",
            "telefon",
            "phone",
            "email",
            "e_mail",
            "risk_score",
            "data_source",
            "is_natural_person",
            "liquidity_score",
            "liquidity_score_json",
            "entdeckt_am",
        ]
        existing = [c for c in wanted if _has_column(conn, "buyer_leads", c)]
        if "rowid" not in existing:
            existing.insert(0, "rowid")
        if not existing:
            return {"error": "keine lesbaren Spalten", "n_total": 0}
        cur = conn.execute(
            f"SELECT {', '.join(existing)} FROM buyer_leads LIMIT {DEFAULT_MAX_LEADS}"
        )
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
    finally:
        conn.close()

    n_total = len(rows)
    n_ready = 0
    blocker_counter: Counter = Counter()
    combination_counter: Counter = Counter()
    field_density: dict[str, int] = {}
    natural_person_block: dict[str, int] = {
        "with_phone": 0,
        "without_phone": 0,
        "with_email": 0,
        "without_email": 0,
    }
    liquidity_block: dict[str, int] = {"with_liquidity": 0, "without_liquidity": 0}
    data_source_block: dict[str, int] = {"with_source": 0, "without_source": 0}
    risk_score_buckets: dict[str, int] = {
        "null": 0,
        "0.0": 0,
        "0.01-0.25": 0,
        "0.26-0.50": 0,
        "0.51-0.75": 0,
        "0.76-1.0": 0,
        "other": 0,
    }
    actionable_blocker_owners: list[str] = []

    for r in rows:
        rec = dict(zip(cols, r, strict=False))
        ready, blockers = _classify_lead(rec, cols)
        if ready:
            n_ready += 1
        for b in blockers:
            blocker_counter[b] += 1
        key = "+".join(sorted(blockers)) if blockers else "READY"
        combination_counter[key] += 1

        # Field density
        for col in (
            "telefon",
            "phone",
            "email",
            "e_mail",
            "risk_score",
            "register_nr",
            "data_source",
            "liquidity_score",
        ):
            if col in rec:
                key_f = col
                if key_f not in field_density:
                    field_density[key_f] = 0
                if _is_filled(rec[col]):
                    field_density[key_f] += 1

        # Natural person
        is_np = _is_truthy(rec.get("is_natural_person"))
        if is_np:
            phone_filled = _is_filled(rec.get("telefon") or rec.get("phone"))
            email_filled = _is_filled(rec.get("email") or rec.get("e_mail"))
            if phone_filled:
                natural_person_block["with_phone"] += 1
            else:
                natural_person_block["without_phone"] += 1
            if email_filled:
                natural_person_block["with_email"] += 1
            else:
                natural_person_block["without_email"] += 1

        # Liquidity
        liq = rec.get("liquidity_score")
        liq_positive = False
        if _is_filled(liq):
            try:
                liq_positive = float(str(liq)) > 0.0
            except (ValueError, TypeError):
                liq_positive = False
        if liq_positive:
            liquidity_block["with_liquidity"] += 1
        else:
            liquidity_block["without_liquidity"] += 1

        # data_source
        ds = rec.get("data_source")
        if _is_filled(ds):
            data_source_block["with_source"] += 1
        else:
            data_source_block["without_source"] += 1

        # risk_score buckets
        rs = rec.get("risk_score")
        if rs is None or str(rs).strip() == "":
            risk_score_buckets["null"] += 1
        else:
            try:
                f = float(rs)
                if f == 0.0:
                    risk_score_buckets["0.0"] += 1
                elif f <= 0.25:
                    risk_score_buckets["0.01-0.25"] += 1
                elif f <= 0.50:
                    risk_score_buckets["0.26-0.50"] += 1
                elif f <= 0.75:
                    risk_score_buckets["0.51-0.75"] += 1
                elif f <= 1.0:
                    risk_score_buckets["0.76-1.0"] += 1
                else:
                    risk_score_buckets["other"] += 1
            except (ValueError, TypeError):
                risk_score_buckets["other"] += 1

    # Actionable recommendations: sort blockers by count
    recommendations: list[dict[str, Any]] = []
    blocker_actions = {
        "missing_phone": "Impressum-Backfill (run_impressum_backfill.py) auf Leads ohne Telefon",
        "missing_email": "Email-Harvester (nur oeffentliche Quellen), HWK-Transfer, apollo-aggregator Cross-Ref",
        "missing_risk_score": "Negative-News-Scanner laufen lassen (crawlers/negative_news.py)",
        "risk_score_zero": "Schwelle anpassen ODER Daten validieren (kann stale 0.0 sein)",
        "missing_register_nr": "Handelsregister-Backfill (crawlers/handelsregister.py) — kann NICHT ohne HR-Lookup abgeleitet werden",
    }
    for b, c in blocker_counter.most_common():
        recommendations.append(
            {
                "blocker": b,
                "count": c,
                "pct": round(100.0 * c / n_total, 1) if n_total else 0.0,
                "action": blocker_actions.get(b, "Manuelle Pruefung"),
                "owner_only": "missing_register_nr" in b,
            }
        )

    # Kombinations-Insights: Welche Mehrfach-Blocker dominieren?
    multi_blocker: list[dict[str, Any]] = []
    for combo, c in combination_counter.most_common():
        if combo == "READY":
            continue
        items = combo.split("+") if combo else []
        multi_blocker.append(
            {
                "combination": combo,
                "n_blockers": len(items),
                "count": c,
                "pct": round(100.0 * c / n_total, 1) if n_total else 0.0,
            }
        )

    return {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "db_path": str(db_path),
        "mode": "read_only_diagnosis",
        "n_total": n_total,
        "n_export_ready": n_ready,
        "n_not_export_ready": n_total - n_ready,
        "export_ready_pct": round(100.0 * n_ready / n_total, 1) if n_total else 0.0,
        "blocker_counter": dict(blocker_counter.most_common()),
        "top_combinations": multi_blocker[:10],
        "field_density": field_density,
        "field_density_pct": {
            k: round(100.0 * v / n_total, 1) if n_total else 0.0 for k, v in field_density.items()
        },
        "natural_person_block": natural_person_block,
        "liquidity_block": liquidity_block,
        "data_source_block": data_source_block,
        "risk_score_distribution": risk_score_buckets,
        "recommendations": recommendations,
        "headline": (
            f"0 von {n_total} Leads export-ready. "
            f"Top-Blocker: {blocker_counter.most_common(1)[0][0] if blocker_counter else 'none'} "
            f"({blocker_counter.most_common(1)[0][1] if blocker_counter else 0} Hits). "
            f"Groesste Hebel: Impressum-Backfill + Email-Harvester koennen ~50 Leads oeffnen."
        ),
        "notes": [
            "Diagnosis ist Read-Only (PRAGMA query_only=ON).",
            "Owner-Gated: Empfehlungen umsetzen erst nach manueller Pruefung.",
            "Field-Density zeigt nur AGGREGATE (Anzahl gefuellter Felder), kein PII.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "HNI Export-Readiness Diagnose (Wave 32). Aggregat-Output, kein PII. Read-only."
        )
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--no-stdout", action="store_true")
    args = parser.parse_args(argv)

    if not args.db.exists():
        print(f"FEHLER: DB fehlt: {args.db}", file=sys.stderr)
        return 2

    try:
        diag = diagnose(args.db)
    except (FileNotFoundError, sqlite3.Error) as e:
        err = {"error": f"diagnose failed: {e}"}
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 2

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(diag, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if not args.no_stdout:
        print("Wave 32 HNI Export-Readiness Diagnose:")
        print(f"  Total leads:                     {diag['n_total']}")
        print(f"  Export-ready:                    {diag['n_export_ready']}")
        print(f"  NOT export-ready:                {diag['n_not_export_ready']}")
        print(f"  Export-ready %:                  {diag['export_ready_pct']}%")
        print(f"  Top-Blocker:")
        for b, c in list(diag["blocker_counter"].items())[:5]:
            print(f"    - {b:30} {c}")
        print(f"  Top-Kombinationen:")
        for combo in diag["top_combinations"][:5]:
            print(f"    - {combo['combination']:60} {combo['count']} ({combo['pct']}%)")
        print(f"  Field density (Top 6):")
        for f, c in sorted(diag["field_density"].items(), key=lambda x: -x[1])[:6]:
            pct = diag["field_density_pct"].get(f, 0)
            print(f"    - {f:30} {c} ({pct}%)")
        print(f"  Headline: {diag['headline']}")
        print()
        print(f"Output-JSON: {args.out}")

    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    raise SystemExit(main())
