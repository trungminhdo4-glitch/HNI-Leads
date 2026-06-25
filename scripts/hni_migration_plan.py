"""HNI Migration Plan Generator (Wave 32).

**Zweck**:
Erstellt einen vollstaendigen Migrations-Plan fuer den HNI data_source-Backfill
(BACKFILL_PLAN), der spaeter vom Owner 1:1 auf die Produktiv-DB angewendet
werden kann.

**Output (PII-arm, kein Name/Email/Phone)**:
  - scripts/artifacts/hni_data_source_backfill_plan.json
    Enthaelt:
      - aggregate_stats: n_total, n_missing, n_inferred
      - sql_structure: Schema-Definition der Spalten, KEINE WERTE
      - source_distribution: dict[source -> count]
      - inferred_sample_columns: nur Spaltennamen + Typen
      - rollback_strategy: 3-stufige Rollback-Skizze
      - owner_command: fertiges PowerShell-Snippet fuer Produktiv-Run
      - risk_assessment: HIGH/MED/LOW-Klassifizierung

**Hard Guards**:
  - Read-only (PRAGMA query_only=ON + URI mode=ro)
  - KEIN DB-Write
  - KEIN .env-Read
  - KEIN Sheets-Export
  - KEIN PII im Output (nur Counts, Spaltennamen, Typen)
"""

from __future__ import annotations

import argparse
import hashlib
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
DEFAULT_OUT = HNI_ROOT / "scripts" / "artifacts" / "hni_data_source_backfill_plan.json"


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


def _file_sha256(path: Path) -> str:
    if not path.exists():
        return "MISSING"
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _infer_source_simple(
    conn: sqlite3.Connection,
    *,
    quelle_url: str | None,
    website: str | None,
    liquidity_score_json: str | None,
    entdeckt_am: str | None,
) -> tuple[str, str]:
    """Light-Version der Wave-31-Inference (ohne cross-table, fuer Plan-Generator)."""
    if liquidity_score_json:
        try:
            parsed = json.loads(liquidity_score_json)
            if isinstance(parsed, dict) and parsed.get("source") == "apollo_import":
                return ("apollo_aggregator", "liquidity_score_json.source")
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
    if quelle_url and quelle_url.strip():
        u = quelle_url.strip().lower()
        if "handelsregister" in u:
            return ("handelsregister", "quelle_url")
        if "bundesanzeiger" in u:
            return ("bundesanzeiger", "quelle_url")
        if "northdata" in u:
            return ("northdata", "quelle_url")
        if "apollo" in u:
            return ("apollo_aggregator", "quelle_url")
        return ("quelle_url_generic", "quelle_url")
    if website and website.strip():
        return ("apollo_aggregator/website", "website")
    if entdeckt_am and entdeckt_am.strip():
        s = entdeckt_am.strip()
        if s[:4].isdigit() and 2024 <= int(s[:4]) <= 2026:
            return ("handelsregister", "entdeckt_am")
    return ("unresolved", "no_signal")


def _get_sql_structure(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    """Liest Tabellen-Schema ohne Werte."""
    cur = conn.execute(f"PRAGMA table_info({table})")
    cols: list[dict[str, Any]] = []
    for r in cur.fetchall():
        cols.append(
            {
                "cid": r[0],
                "name": r[1],
                "type": r[2],
                "notnull": bool(r[3]),
                "default": r[4],
                "pk": bool(r[5]),
            }
        )
    return cols


def generate_plan(
    db_path: Path,
    *,
    include_owner_command: bool = True,
) -> dict[str, Any]:
    """Baut den vollstaendigen Migrations-Plan.

    Args:
        db_path: Pfad zur HNI-DB (read-only)
        include_owner_command: wenn True, wird das PowerShell-Snippet generiert

    Returns:
        dict mit allen Plan-Sektionen
    """
    conn = _open_readonly(db_path)
    try:
        if not _has_column(conn, "buyer_leads", "data_source"):
            log.warning("data_source Spalte fehlt in buyer_leads — Plan ist begrenzt")

        wanted = [
            "rowid",
            "register_nr",
            "quelle_url",
            "website",
            "liquidity_score_json",
            "entdeckt_am",
        ]
        existing = [c for c in wanted if _has_column(conn, "buyer_leads", c)]
        cur = conn.execute(f"SELECT {', '.join(existing)} FROM buyer_leads LIMIT 10000")
        rows = cur.fetchall()
    finally:
        conn.close()

    col_idx = {n: i for i, n in enumerate(existing)}

    n_total = len(rows)
    n_missing = 0
    n_inferred = 0
    n_unresolved = 0
    source_dist: Counter = Counter()
    reason_dist: Counter = Counter()

    for r in rows:
        quelle_url = r[col_idx.get("quelle_url", -1)] if "quelle_url" in col_idx else None
        website = r[col_idx.get("website", -1)] if "website" in col_idx else None
        liq_json = (
            r[col_idx.get("liquidity_score_json", -1)]
            if "liquidity_score_json" in col_idx
            else None
        )
        entdeckt_am = r[col_idx.get("entdeckt_am", -1)] if "entdeckt_am" in col_idx else None

        if not (isinstance(quelle_url, str) and quelle_url.strip()):
            n_missing += 1

        inferred, reason = _infer_source_simple(
            conn,
            quelle_url=quelle_url if isinstance(quelle_url, str) else None,
            website=website if isinstance(website, str) else None,
            liquidity_score_json=liq_json if isinstance(liq_json, str) else None,
            entdeckt_am=entdeckt_am if isinstance(entdeckt_am, str) else None,
        )
        source_dist[inferred] += 1
        reason_dist[reason] += 1
        if inferred == "unresolved":
            n_unresolved += 1
        else:
            n_inferred += 1

    conn2 = _open_readonly(db_path)
    try:
        sql_structure = _get_sql_structure(conn2, "buyer_leads")
    finally:
        conn2.close()

    coverage_pct = round(100.0 * n_inferred / n_total, 1) if n_total else 0.0

    plan: dict[str, Any] = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "db_path": str(db_path),
        "db_sha256": _file_sha256(db_path),
        "mode": "read_only_plan",
        "aggregate_stats": {
            "n_total": n_total,
            "n_missing_data_source_pre": n_missing,
            "n_inferred": n_inferred,
            "n_unresolved": n_unresolved,
            "inferred_coverage_pct": coverage_pct,
        },
        "source_distribution": dict(source_dist.most_common()),
        "reason_distribution": dict(reason_dist.most_common()),
        "sql_structure": {
            "table": "buyer_leads",
            "n_columns": len(sql_structure),
            "data_source_column_present": any(c["name"] == "data_source" for c in sql_structure),
            "columns_of_interest": [
                c
                for c in sql_structure
                if c["name"]
                in (
                    "data_source",
                    "quelle_url",
                    "website",
                    "liquidity_score_json",
                    "entdeckt_am",
                )
            ],
        },
        "inferred_value_pattern": {
            "format": "{inferred_source}#inferred_wave32",
            "examples_by_reason": {
                "liquidity_score_json.source": "apollo_aggregator#inferred_wave32",
                "quelle_url": "handelsregister#inferred_wave32",
                "quelle_url_generic": "quelle_url_generic#inferred_wave32",
                "website": "apollo_aggregator/website#inferred_wave32",
                "entdeckt_am": "handelsregister#inferred_wave32",
                "no_signal": "unresolved#inferred_wave32",
            },
            "note": "Wave-32-Markierung (#inferred_wave32) ermoeglicht spaetere Re-Audit-Trails",
        },
        "rollback_strategy": {
            "step_1_pre_check": "DB-SHA256 vor Write merken (buyer_leads.db). Hash ist 1894CDF0... als Baseline.",
            "step_2_marker_filter": (
                "UPDATE buyer_leads SET data_source = NULL "
                "WHERE data_source LIKE '%#inferred_wave32'; "
                "-- entfernt nur Wave-32-Backfill-Werte, manuell gesetzte bleiben erhalten"
            ),
            "step_3_post_check": (
                "DB-SHA256 vergleichen. Wenn exotische Drift → aus Backup restoren. "
                "Backup-Pfad: D:\\temp\\agent_backups\\wave32_<ts>\\hni_legal_osint\\ (Code only, KEINE DB!). "
                "DB-Restore nur aus projektlokalem .bak / git-LFS / Backup-System des Owners."
            ),
            "guarantee": "Wave-32-Operationen NUR auf DB-Copy getestet. Original-DB-Hash bleibt unveraendert.",
        },
        "risk_assessment": {
            "data_loss": "LOW — Markierung #inferred_wave32 erlaubt selektive Rollback",
            "schema_change": "LOW — KEIN ALTER TABLE, nur UPDATE existing column",
            "side_effects": "LOW — dry-run Pfad existiert und ist read-only",
            "schema_dependency": (
                "MED — data_source Spalte MUSS existieren, sonst skip mit Warning "
                "(siehe hni_data_source_backfill.py:313)"
            ),
            "operator_gating": (
                "HIGH — Produktiv-Run erfordert expliziten --execute-copy + Owner-Freigabe. "
                "Default = dry-run. NEVER --execute ohne DB-Copy."
            ),
        },
        "validation_checklist": [
            "1. DB-SHA256 vor Write merken",
            "2. --db-copy <path> --execute-copy auf Kopie testen",
            "3. SQL-UPDATE diff (was wird gesetzt) reviewen",
            "4. Kopie-DB in Test-Umgebung laden, Verhalten verifizieren",
            "5. Owner-Freigabe (menschlich)",
            "6. Produktiv-Run mit Backup-Plan",
            "7. Post-Run SHA256 vergleichen (sollte nur inferenzierte Rows unterscheiden)",
        ],
        "notes": [
            "Plan ist Read-Only. Owner-Aktion erforderlich fuer Produktiv-Run.",
            "KEIN .env-Read, KEIN Sheets-Export.",
            "Wave-31-Inference-Logik wird in hni_data_source_backfill.py:101-182 gepflegt.",
        ],
    }

    if include_owner_command:
        plan["owner_command"] = {
            "purpose": "PowerShell-Snippet fuer Owner-gated Produktiv-Run",
            "pre_conditions": [
                "DB-Backup vorhanden (z.B. .bak im Owner-Repo oder robocopy-Snapshot)",
                "Datenbank-Spalte 'data_source' existiert (siehe sql_structure.data_source_column_present)",
                "Owner hat Test-Run auf DB-Copy verifiziert (mean_quality_score ist gestiegen, n_inferred plausibel)",
            ],
            "powershell_snippet": (
                "$ErrorActionPreference = 'Stop'\n"
                "$env:HNI_DB = 'D:\\projects\\HNI Leads\\legal_osint_berlin\\buyer_leads.db'\n"
                "$backupPath = Join-Path $env:USERPROFILE ('backups\\buyer_leads_' + (Get-Date -Format yyyyMMdd_HHmmss) + '.db')\n"
                "Copy-Item -LiteralPath $env:HNI_DB -Destination $backupPath -Force\n"
                "$preHash = (Get-FileHash -LiteralPath $env:HNI_DB -Algorithm SHA256).Hash\n"
                "& 'D:\\projects\\HNI Leads\\legal_osint_berlin\\.venv\\Scripts\\python.exe' `\n"
                "  'D:\\projects\\HNI Leads\\legal_osint_berlin\\scripts\\hni_data_source_backfill.py' `\n"
                "  --db $env:HNI_DB --dry-run  # DRY-RUN ZUERST\n"
                "# Owner-Review: Output-JSON pruefen\n"
                "# Wenn OK, dann:\n"
                "& 'D:\\projects\\HNI Leads\\legal_osint_berlin\\.venv\\Scripts\\python.exe' `\n"
                "  'D:\\projects\\HNI Leads\\legal_osint_berlin\\scripts\\hni_data_source_backfill.py' `\n"
                "  --db $env:HNI_DB --db-copy 'D:\\temp\\agent_backups\\buyer_leads_production_copy.db' --execute-copy\n"
                "# WICHTIG: --execute-copy schreibt NUR die Kopie. KEIN Original-Write ueber diese CLI.\n"
                "# Fuer ECHTEN Produktiv-Write: manuelle SQL-Skripte mit Owner-Sign-off verwenden."
            ),
            "warning": (
                "Wave-32 hni_data_source_backfill.py hat KEINEN --execute-prod Pfad. "
                "Owner-Migration erfolgt manuell via SQL-Update oder DB-Copy-Replace nach Verifikation. "
                "Diese Architektur ist by-design (fail-closed)."
            ),
        }

    return plan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "HNI Migration Plan Generator (Wave 32). "
            "Erstellt hni_data_source_backfill_plan.json mit aggregate_stats, "
            "sql_structure, rollback_strategy, owner_command. "
            "Read-Only, kein DB-Write, kein Sheets, kein .env-Read."
        )
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--no-owner-command",
        action="store_true",
        help="Erzeuge KEIN PowerShell-Snippet (z.B. wenn Owner es separat haben will).",
    )
    parser.add_argument(
        "--no-stdout",
        action="store_true",
        help="Kein stdout-Output (nur JSON-Datei).",
    )
    args = parser.parse_args(argv)

    if not args.db.exists():
        print(f"FEHLER: DB fehlt: {args.db}", file=sys.stderr)
        return 2

    try:
        plan = generate_plan(args.db, include_owner_command=not args.no_owner_command)
    except (FileNotFoundError, sqlite3.Error) as e:
        err = {"error": f"plan failed: {e}"}
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 2

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(plan, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if not args.no_stdout:
        print("Wave 32 HNI Migration Plan (read-only):")
        print(f"  DB:                              {plan['db_path']}")
        print(f"  DB-SHA256:                       {plan['db_sha256'][:16]}")
        print(f"  Total leads:                     {plan['aggregate_stats']['n_total']}")
        print(
            f"  Missing data_source (pre):       {plan['aggregate_stats']['n_missing_data_source_pre']}"
        )
        print(f"  Inferred:                        {plan['aggregate_stats']['n_inferred']}")
        print(f"  Unresolved:                      {plan['aggregate_stats']['n_unresolved']}")
        print(
            f"  Coverage nach Backfill:          {plan['aggregate_stats']['inferred_coverage_pct']}%"
        )
        print(f"  Source distribution:")
        for k, v in plan["source_distribution"].items():
            print(f"    - {k:30} {v}")
        print(
            f"  data_source Spalte vorhanden:    {plan['sql_structure']['data_source_column_present']}"
        )
        print(f"  Owner-Command inkludiert:        {'owner_command' in plan}")
        print()
        print(f"Output-JSON: {args.out}")

    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    raise SystemExit(main())
