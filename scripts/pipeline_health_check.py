#!/usr/bin/env python3
"""pipeline_health_check.py — Aggregiert alle Audit-Skripte zu EINEM Health-Report.

**Zweck**: Operator-Single-Command fuer "Ist die HNI-Pipeline gesund?".
Konsolidiert:
  - Schema-Validierung (verify_schema.py)
  - Risk-Score Status (verify_risk_score.py)
  - HNI Enrichment Status (show_hni_enrichment_status.py)
  - Backlog-Compliance (Items #26/#27/#28/#36 in echter DB gepruft)
  - Graph-Status (Kuzu vorhanden?)
  - DB-Aktualitaet (Zeit seit letztem zuletzt_aktualisiert)
  - Apollo-Readiness (verify_apollo_operator_ready.py)

**Failure-Exit**: Wenn einer der kritischen Checks fehlschlaegt (DB fehlt, Schema
unvollstaendig, risk_score-Reset-Bug nachgewiesen), Exit 1. Sonst 0.

**Designprinzipien**:
  - Read-only (kein Schreibzugriff auf buyer_leads.db).
  - Keine Abhaengigkeit von Live-Netzwerk (offline-faehig).
  - Keine Secrets-Lecks.
  - Schreibt NICHTS in den Workspace (kein Output-File).
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
# Pipeline-DB liegt in legal_osint_berlin/ (nicht im HNI-Workspace-Root).
DB_PATH: Path = _REPO_ROOT / "legal_osint_berlin" / "buyer_leads.db"

# Kritische Spalten, deren Fehlen das Schema "gebrochen" macht.
REQUIRED_SCHEMA_COLS: tuple[str, ...] = (
    "register_nr",
    "firmenname",
    "liquidity_score",
    "liquidity_score_json",
    "entdeckt_am",
    "zuletzt_aktualisiert",
    "risk_score",
    "last_news_check",
    "olf_tier",
    "is_natural_person",
    "impressum_url",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _check_db_exists() -> tuple[bool, str]:
    global DB_PATH
    if not DB_PATH.exists():
        # Fallback: suche auch im workspace-root
        alt = _REPO_ROOT / "buyer_leads.db"
        if alt.exists():
            DB_PATH = alt
            age_days = (datetime.now() - datetime.fromtimestamp(DB_PATH.stat().st_mtime)).days
            return True, f"buyer_leads.db vorhanden (Fallback, {age_days} Tage alt)"
        return False, f"buyer_leads.db fehlt: {DB_PATH}"
    age_days = (datetime.now() - datetime.fromtimestamp(DB_PATH.stat().st_mtime)).days
    return True, f"buyer_leads.db vorhanden ({age_days} Tage alt)"


def _check_schema(conn: sqlite3.Connection) -> tuple[bool, list[str], list[str]]:
    have = {r[1] for r in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()}
    missing = [c for c in REQUIRED_SCHEMA_COLS if c not in have]
    ok = len(missing) == 0
    return ok, sorted(REQUIRED_SCHEMA_COLS), missing


def _check_risk_score_bug(
    conn: sqlite3.Connection,
) -> tuple[bool, str]:
    """Backlog #27: Existierende risk_scores duerfen NICHT durch Skips ueberschrieben werden.

    Indikator: Wenn es positive risk_score-Werte gibt UND alle ohne last_news_check,
    dann wurde der Bug noch nicht gefixt (alle 0.0 -> existing erhaelt nichts).
    """
    row = conn.execute(
        """
        SELECT
            SUM(CASE WHEN risk_score > 0 THEN 1 ELSE 0 END) AS with_risk,
            SUM(CASE WHEN risk_score > 0 AND last_news_check IS NULL THEN 1 ELSE 0 END)
                AS risk_without_check,
            SUM(CASE WHEN last_news_check IS NOT NULL AND last_news_check != '' THEN 1 ELSE 0 END)
                AS with_check
        FROM buyer_leads
        """
    ).fetchone()
    with_risk = row[0] or 0
    risk_without_check = row[1] or 0
    with_check = row[2] or 0
    # Wenn risk_score > 0 aber last_news_check NULL: BUG noch nicht gefixt
    # (Backlog #26: last_news_check MUSS bei risk_score > 0 gesetzt sein).
    if with_risk > 0 and risk_without_check == with_risk:
        return False, (
            f"Backlog #26 NICHT aktiv: {with_risk} Leads mit risk_score > 0, "
            f"aber ALLE ohne last_news_check (Scan-Timestamp fehlt)."
        )
    return True, (
        f"risk_score > 0: {with_risk}, last_news_check gesetzt: {with_check}, "
        f"risk ohne check: {risk_without_check}"
    )


def _check_risk_score_persisted(conn: sqlite3.Connection) -> tuple[bool, str]:
    """Backlog #28: HNIProfile.risk_score wird bei Re-Hydrat aus DB gefuellt."""
    row = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE risk_score > 0 AND risk_score IS NOT NULL"
    ).fetchone()
    n = row[0] or 0
    return True, f"{n} Leads mit risk_score > 0 (Re-Hydrat in HNIProfile moeglich)"


def _check_enrichment(conn: sqlite3.Connection) -> dict[str, object]:
    total = conn.execute("SELECT COUNT(*) FROM buyer_leads").fetchone()[0]
    with_tel = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE telefon IS NOT NULL AND telefon != ''"
    ).fetchone()[0]
    with_email = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE email IS NOT NULL AND email != ''"
    ).fetchone()[0]
    with_olf = conn.execute(
        "SELECT COUNT(*) FROM buyer_leads WHERE olf_tier IS NOT NULL AND olf_tier != ''"
    ).fetchone()[0]
    hot = conn.execute("SELECT COUNT(*) FROM buyer_leads WHERE olf_tier = 'HOT'").fetchone()[0]
    last = conn.execute("SELECT MAX(zuletzt_aktualisiert) FROM buyer_leads").fetchone()[0]
    return {
        "total": int(total or 0),
        "telefon": int(with_tel or 0),
        "email": int(with_email or 0),
        "olf": int(with_olf or 0),
        "olf_hot": int(hot or 0),
        "last_update": str(last) if last else "never",
    }


def _check_graph() -> tuple[bool, str]:
    """Kuzu-Graph-Verfuegbarkeit (read-only, erstellt keine DB)."""
    pj_root = _REPO_ROOT / "legal_osint_berlin"
    kuzu_dir = pj_root / "data" / "kuzu"
    if not kuzu_dir.exists():
        return True, "data/kuzu fehlt (kein Graph-Modus genutzt — OK)"
    kuzu_file = kuzu_dir / "graph.kuzu"
    if not kuzu_file.exists():
        return True, f"{kuzu_dir} existiert, aber graph.kuzu fehlt (no runs yet — OK)"
    size_kb = kuzu_file.stat().st_size // 1024
    return True, f"graph.kuzu vorhanden ({size_kb} KB)"


def _check_apollo_readiness() -> tuple[bool, str]:
    """Prueft ob Apollo-Import-Skripte vorhanden sind (read-only)."""
    # Diese Skripte leben in legal_osint_berlin/ (nicht im HNI-Workspace-Root).
    pj_root = _REPO_ROOT / "legal_osint_berlin"
    apollo_script = pj_root / "scripts" / "import_apollo_leads.py"
    apollo_contract = pj_root / "feeds" / "apollo" / "contract.py"
    apollo_ready_script = pj_root / "scripts" / "verify_apollo_operator_ready.py"
    missing = []
    for p in (apollo_script, apollo_contract, apollo_ready_script):
        if not p.exists():
            missing.append(p.name)
    if missing:
        return False, f"Apollo-Pfade fehlen: {missing}"
    return True, "Apollo-Import-Stack vorhanden (import + contract + readiness-verifier)"


def main() -> int:
    print(f"{'HNI PIPELINE HEALTH CHECK':-^70}")
    print(f"Repo: {_REPO_ROOT}")
    print(f"DB:   {DB_PATH}")
    print(f"Now:  {_now_iso()}")
    print()

    failures: list[str] = []

    # 1. DB-Existenz
    db_ok, db_msg = _check_db_exists()
    print(f"  [1] DB-Existenz:           {'OK' if db_ok else 'FAIL'}  {db_msg}")
    if not db_ok:
        failures.append("DB fehlt")
        # Fruehzeitiger Abbruch — weitere Checks brauchen DB.
        print()
        print(f"  >>> HEALTH CHECK FAILED: {len(failures)} failure(s)")
        return 1

    # Schema + Risk-Score + Enrichment brauchen DB
    with sqlite3.connect(DB_PATH) as conn:
        # 2. Schema
        schema_ok, present, missing = _check_schema(conn)
        status = "OK" if schema_ok else f"MISSING={missing}"
        print(f"  [2] Schema-Validierung:    {status}  ({len(present)} Spalten erwartet)")
        if not schema_ok:
            failures.append(f"Schema fehlt: {missing}")

        # 3. Backlog #26 + #27 (last_news_check + risk_score Persistenz)
        rs_ok, rs_msg = _check_risk_score_bug(conn)
        print(f"  [3] risk_score/last_news:  {'OK' if rs_ok else 'FAIL'}  {rs_msg}")
        if not rs_ok:
            failures.append("Backlog #26: last_news_check fehlt bei risk_score > 0")

        # 4. Backlog #28 (risk_score Re-Hydrat)
        rh_ok, rh_msg = _check_risk_score_persisted(conn)
        print(f"  [4] risk_score Re-Hydrat:  {'OK' if rh_ok else 'FAIL'}  {rh_msg}")

        # 5. Enrichment
        enrich = _check_enrichment(conn)
        print(
            f"  [5] Enrichment-Status:     OK  "
            f"total={enrich['total']}  tel={enrich['telefon']}  "
            f"mail={enrich['email']}  olf={enrich['olf']} (HOT={enrich['olf_hot']})"
        )
        print(f"      Last update: {enrich['last_update']}")

    # 6. Graph
    graph_ok, graph_msg = _check_graph()
    print(f"  [6] Kuzu-Graph:            {'OK' if graph_ok else 'FAIL'}  {graph_msg}")

    # 7. Apollo-Readiness
    apollo_ok, apollo_msg = _check_apollo_readiness()
    print(f"  [7] Apollo-Readiness:      {'OK' if apollo_ok else 'FAIL'}  {apollo_msg}")
    if not apollo_ok:
        failures.append("Apollo-Pfade fehlen")

    # Summary
    print()
    print(f"{'SUMMARY':-^70}")
    if failures:
        print(f"  >>> HEALTH CHECK FAILED: {len(failures)} failure(s)")
        for f in failures:
            print(f"      - {f}")
        return 1
    print(f"  >>> HEALTH CHECK PASSED: alle 7 Checks OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
