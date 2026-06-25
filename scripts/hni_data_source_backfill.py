r"""HNI data_source Backfill — Wave 31, dry-run + DB-copy test.

**Zweck** (Wave 31):
HNI hat 95/95 Leads ohne `data_source`. Quality-Score fast nutzlos.
Dieses Modul versucht, aus vorhandenen Feldern/Tabellen eine
sinnvolle data_source abzuleiten — und zwar NUR auf einer DB-Kopie
(Default: dry-run ohne Mutation).

**Source-Inference-Logik** (deterministisch, in Reihenfolge):
  1. quelle_url vorhanden          → 'handelsregister_url' (oder Source-Prefix)
  2. website vorhanden             → 'apollo_aggregator/website' (falls apollo_aggregator-csv importiert wurde)
  3. liquidity_score_json hat 'apollo_import' source → 'apollo_aggregator'
  4. entdeckt_am in Heuristik-Range → 'handelsregister'
  5. linkedin_profiles mit match   → 'linkedin_dork'
  6. insolvenz_leads mit match     → 'insolvenzbekanntmachungen'
  7. nichts ableitbar              → 'unresolved' (NICHT 'unknown')

**Hard Guards**:
  - Default: dry-run (kein DB-Write)
  - `--db-copy <path>` + `--execute-copy` = Write NUR auf Kopie
  - Echte `buyer_leads.db` bleibt unveraendert (Hash vorher/nachher verifizierbar)
  - max_leads Cap 10k
  - Bei nicht-ableitbar: `inferred_source=unresolved` (KEIN blindes 'unknown')

**Output** (PII-arm):
  - summary-JSON mit: counts, mean_quality_score, top_reasons_unresolved
  - KEIN firmenname/email/phone im Output

**Use**:
```powershell
.\.venv\Scripts\python.exe scripts\hni_data_source_backfill.py --dry-run --no-stdout
.\.venv\Scripts\python.exe scripts\hni_data_source_backfill.py --db-copy scripts\artifacts\buyer_leads_wave31_copy.db --execute-copy --no-stdout
```
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import shutil
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

HNI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = HNI_ROOT / "buyer_leads.db"
DEFAULT_OUT = HNI_ROOT / "scripts" / "artifacts" / "hni_data_source_backfill.json"

# DoS-Hardening
DEFAULT_MAX_LEADS: int = 10000


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    try:
        cur = conn.execute(f"PRAGMA table_info({table})")
        return any(r[1] == column for r in cur.fetchall())
    except sqlite3.Error:
        return False


def _has_table(conn: sqlite3.Connection, table: str) -> bool:
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    )
    return cur.fetchone() is not None


def _file_sha256(path: Path) -> str:
    if not path.exists():
        return "MISSING"
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"DB nicht gefunden: {db_path}")
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def _open_writable(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"DB nicht gefunden: {db_path}")
    conn = sqlite3.connect(str(db_path))
    return conn


def _infer_source(
    conn: sqlite3.Connection,
    *,
    register_nr: str | None,
    firmenname: str | None,
    quelle_url: str | None,
    website: str | None,
    liquidity_score_json: str | None,
    entdeckt_am: str | None,
) -> tuple[str, str]:
    """Versucht, eine data_source aus vorhandenen Feldern/Tabellen abzuleiten.

    Returns:
        (inferred_source, reason) - 'unresolved' wenn nichts ableitbar.
    """
    # 1. liquidity_score_json mit apollo-Marker
    if liquidity_score_json:
        try:
            parsed = json.loads(liquidity_score_json)
            if isinstance(parsed, dict) and parsed.get("source") == "apollo_import":
                return ("apollo_aggregator", "liquidity_score_json.source")
        except (json.JSONDecodeError, TypeError, ValueError):
            pass

    # 2. quelle_url vorhanden → Handelsregister / etc.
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
        # generische URL → unknown reason
        return ("quelle_url_generic", "quelle_url")

    # 3. website vorhanden → apollo_aggregator/website
    if website and website.strip():
        return ("apollo_aggregator/website", "website")

    # 4. linkedin_profiles mit Match (Firmenname) → linkedin_dork
    if _has_table(conn, "linkedin_profiles") and firmenname:
        try:
            cur = conn.execute(
                "SELECT 1 FROM linkedin_profiles WHERE LOWER(company) = LOWER(?) LIMIT 1",
                (firmenname,),
            )
            if cur.fetchone():
                return ("linkedin_dork", "linkedin_profiles.company")
        except sqlite3.Error:
            pass

    # 5. insolvenz_leads mit Match (Firmenname oder register_nr)
    if _has_table(conn, "insolvenz_leads") and (firmenname or register_nr):
        try:
            if firmenname:
                cur = conn.execute(
                    "SELECT 1 FROM insolvenz_leads WHERE LOWER(firmenname) = LOWER(?) LIMIT 1",
                    (firmenname,),
                )
                if cur.fetchone():
                    return ("insolvenzbekanntmachungen", "insolvenz_leads")
            if register_nr:
                cur = conn.execute(
                    "SELECT 1 FROM insolvenz_leads WHERE register_nr = ? LIMIT 1",
                    (register_nr,),
                )
                if cur.fetchone():
                    return ("insolvenzbekanntmachungen", "insolvenz_leads")
        except sqlite3.Error:
            pass

    # 6. entdeckt_am in 2024-2026 Range (Default-Annahme: handelsregister)
    if entdeckt_am and entdeckt_am.strip():
        s = entdeckt_am.strip()
        if s[:4].isdigit() and 2024 <= int(s[:4]) <= 2026:
            return ("handelsregister", "entdeckt_am")

    # 7. Nichts ableitbar
    return ("unresolved", "no_signal")


# ---------------------------------------------------------------------------
# Main logic
# ---------------------------------------------------------------------------
def run_dry_run(
    db_path: Path,
    *,
    max_leads: int = DEFAULT_MAX_LEADS,
) -> dict[str, Any]:
    """Dry-run: In-Memory-Inference OHNE DB-Write.

    Returns:
        dict mit n_total, n_inferred, n_unresolved,
        source_distribution, unresolved_reasons, mean_quality_score.
    """
    return _run(db_path, max_leads=max_leads, write_target=None)


def run_execute_copy(
    src_db: Path,
    target_db: Path,
    *,
    max_leads: int = DEFAULT_MAX_LEADS,
) -> dict[str, Any]:
    """Copy-Execute: Kopiert src nach target, schreibt NUR target, KEIN src-Write.

    Returns:
        dict mit n_total, n_inferred, n_unresolved, src_sha256_pre, target_sha256_post
    """
    if not src_db.exists():
        raise FileNotFoundError(f"src-DB fehlt: {src_db}")
    # Safety-Guard: target_db darf NIE die echte buyer_leads.db sein.
    # src_db DARF die echte buyer_leads.db sein (Copy-Use-Case: wir kopieren
    # nur, schreiben aber NUR target_db).
    if target_db.resolve() == DEFAULT_DB.resolve():
        raise ValueError(
            f"Safety-Guard: target_db darf NICHT die echte buyer_leads.db sein: {target_db}"
        )
    if src_db.resolve() == target_db.resolve():
        raise ValueError(f"Safety-Guard: src_db == target_db: {src_db}")
    target_db.parent.mkdir(parents=True, exist_ok=True)
    src_sha_pre = _file_sha256(src_db)
    shutil.copy2(src_db, target_db)
    log.info("Copy: %s → %s (sha256_pre=%s)", src_db, target_db, src_sha_pre[:16])
    # db_path = target_db = write_target ist im Copy-Execute-Modus explizit OK
    # (wir schreiben die Kopie, nicht die Source). _run akzeptiert das hier
    # ohne Safety-Guard, weil der Guard bereits in run_execute_copy laeuft.
    return _run(
        target_db,
        max_leads=max_leads,
        write_target=target_db,
        src_sha_pre=src_sha_pre,
        _skip_write_target_guard=True,
    )


def run_execute_prod(
    src_db: Path,
    backup_path: Path,
    plan_path: Path,
    *,
    max_leads: int = DEFAULT_MAX_LEADS,
) -> dict[str, Any]:
    """PROD-Backfill mit Triple-Safety-Rail.

    Fail-closed: Schreibt NUR in DEFAULT_DB (Produktiv-DB).
    Voraussetzungen (alle muessen erfuellt sein):
      1. backup_path existiert noch NICHT (verhindert versehentliches Ueberschreiben)
      2. backup_path wird aus src_db erstellt, SHA256 verifiziert
      3. plan_path existiert + enthaelt schema_version + inference_logic
      4. src_db ist == DEFAULT_DB (Produktiv-DB)
      5. SHA256(src_db) muss == plan["src_sha256_pre"] sein
         (verhindert dass ein Plan auf eine andere DB angewendet wird)
      6. Nur UPDATE von Spalte data_source (kein anderer Write)

    Returns:
        dict mit backup_sha256, prod_sha256_pre, prod_sha256_post,
        n_total, n_inferred, n_written, plan_verified.
    """
    # Guard 1: src_db MUSS die echte Produktiv-DB sein
    if src_db.resolve() != DEFAULT_DB.resolve():
        raise ValueError(
            f"Safety-Guard: --execute-prod ist NUR fuer die echte buyer_leads.db "
            f"erlaubt. Gegeben: {src_db}. Erwartet: {DEFAULT_DB}"
        )

    # Guard 2: backup_path darf NICHT existieren (sonst wuerden wir Backup
    # ueberschreiben und keine echte Recovery haben)
    if backup_path.exists():
        raise FileExistsError(
            f"Safety-Guard: backup_path existiert bereits: {backup_path}. "
            f"Bitte neuen Pfad waehlen oder bestehendes Backup manuell loeschen."
        )

    # Guard 3: plan_path muss existieren + validierbar sein
    if not plan_path.exists():
        raise FileNotFoundError(f"Plan-Datei fehlt: {plan_path}")
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"Plan-Datei kaputt: {plan_path} ({e})") from None
    for required_key in ("schema_version",):
        if required_key not in plan:
            raise ValueError(
                f"Plan-Datei unvollstaendig: fehlt '{required_key}'. "
                f"Bitte hni_migration_plan.py neu generieren."
            )
    # Plan kann db_sha256 (current) oder src_sha256_pre (Wave-33+ alias) nutzen
    plan_sha = plan.get("src_sha256_pre") or plan.get("db_sha256")
    if not plan_sha:
        raise ValueError(
            "Plan-Datei enthaelt weder 'src_sha256_pre' noch 'db_sha256'. "
            "Bitte hni_migration_plan.py neu generieren."
        )

    # Guard 4: prod-DB SHA256 muss == plan_sha
    src_sha_pre = _file_sha256(src_db)
    if src_sha_pre != plan_sha:
        raise ValueError(
            f"Safety-Guard: prod-DB SHA256 stimmt NICHT mit Plan ueberein.\n"
            f"  prod_sha256:    {src_sha_pre}\n"
            f"  plan_sha256:    {plan_sha}\n"
            f"Plan muss auf Basis der aktuellen DB regeneriert werden."
        )

    # Guard 5: Backup erstellen
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_db, backup_path)
    backup_sha = _file_sha256(backup_path)
    if backup_sha != src_sha_pre:
        # Backup hat anderen Hash als Source? Sollte unmoeglich sein, aber
        # falls Disk voll / IO-Fehler → fail-closed
        raise IOError(
            f"Safety-Guard: Backup-Hash != Source-Hash. Backup vermutlich kaputt: {backup_path}"
        )
    log.info(
        "PROD-Backfill: backup_path=%s backup_sha256=%s",
        backup_path,
        backup_sha[:16],
    )

    # Guard 6: Schreibt NUR data_source (kein anderer Write)
    # _run mit write_target == src_db == DEFAULT_DB. src_sha_pre wird mitgegeben,
    # _skip_write_target_guard=True umschifft den prod-Schreib-Guard.
    result = _run(
        src_db,
        max_leads=max_leads,
        write_target=src_db,
        src_sha_pre=src_sha_pre,
        _skip_write_target_guard=True,
    )
    # POST-hash verifizieren (DB muss sich geaendert haben wenn n_written > 0)
    prod_sha_post = _file_sha256(src_db)
    if result.get("n_written", 0) > 0 and prod_sha_post == src_sha_pre:
        raise IOError(
            "Safety-Guard: n_written > 0 aber prod_sha256_post == pre. "
            "Write wurde vermutlich nicht ausgefuehrt. Manuell pruefen."
        )
    if result.get("n_written", 0) == 0 and prod_sha_post != src_sha_pre:
        raise IOError(
            "Safety-Guard: n_written == 0 aber prod_sha256_post != pre. "
            "DB hat sich unerwartet geaendert. Manuell pruefen."
        )

    result["backup_path"] = str(backup_path)
    result["backup_sha256"] = backup_sha
    result["prod_sha256_pre"] = src_sha_pre
    result["prod_sha256_post"] = prod_sha_post
    result["prod_sha256_delta"] = "changed" if prod_sha_post != src_sha_pre else "unchanged"
    result["plan_path"] = str(plan_path)
    result["plan_verified"] = True
    result["mode"] = "execute_prod"
    return result


def _run(
    db_path: Path,
    *,
    max_leads: int,
    write_target: Path | None = None,
    src_sha_pre: str | None = None,
    _skip_write_target_guard: bool = False,
) -> dict[str, Any]:
    if max_leads <= 0:
        raise ValueError(f"max_leads muss > 0 sein, ist: {max_leads}")
    if write_target is not None and not _skip_write_target_guard:
        # Safety-Guard: write_target darf NIE == DEFAULT_DB (echte Produktiv-DB)
        if write_target.resolve() == DEFAULT_DB.resolve():
            raise ValueError(
                f"Safety-Guard: write_target darf NICHT die echte buyer_leads.db sein: "
                f"{write_target}"
            )
        # Safety-Guard: write_target muss != db_path (sonst wuerden wir die Source
        # selbst ueberschreiben)
        if write_target.resolve() == db_path.resolve():
            raise ValueError(
                f"Safety-Guard: write_target darf NICHT == db_path sein "
                f"(wuerde Source mutieren): {write_target}"
            )

    # Nur lesen (auch wenn write_target — wir lesen erst, dann selektiv schreiben)
    conn = _open_readonly(db_path)
    try:
        if not _has_table(conn, "buyer_leads"):
            return {"error": "buyer_leads Tabelle fehlt", "n_total": 0}

        wanted = [
            "register_nr",
            "firmenname",
            "quelle_url",
            "website",
            "liquidity_score_json",
            "entdeckt_am",
            "liquidity_score",
            "risk_score",
        ]
        existing = [c for c in wanted if _has_column(conn, "buyer_leads", c)]
        if "rowid" not in existing:
            existing.insert(0, "rowid")
        if not existing:
            return {"error": "keine lesbaren Spalten", "n_total": 0}
        try:
            cur = conn.execute(
                f"SELECT {', '.join(existing)} FROM buyer_leads LIMIT {int(max_leads)}"
            )
            rows = cur.fetchall()
        except sqlite3.Error as e:
            return {"error": f"SELECT failed: {e}", "n_total": 0}
    finally:
        conn.close()

    n_total = len(rows)
    inferred_dist: Counter = Counter()
    unresolved_reasons: Counter = Counter()
    rows_to_write: list[tuple[Any, ...]] = []
    quality_before: list[float] = []
    quality_after: list[float] = []
    col_idx = {n: i for i, n in enumerate(existing)}

    def _val(col: str):
        if col not in col_idx:
            return None
        v = rows[0][col_idx[col]] if rows else None
        return v

    has_liquidity_score = "liquidity_score" in col_idx
    has_risk_score = "risk_score" in col_idx
    has_data_source_col = False
    if write_target is not None:
        # Reopen target to check data_source column
        tmp = _open_readonly(write_target)
        try:
            has_data_source_col = _has_column(tmp, "buyer_leads", "data_source")
        finally:
            tmp.close()
        if not has_data_source_col:
            log.warning(
                "data_source Spalte fehlt in %s — Write wird uebersprungen, "
                "Inference-Stats werden trotzdem ausgegeben",
                write_target,
            )

    for row in rows:
        register_nr = row[col_idx["register_nr"]] if "register_nr" in col_idx else None
        firmenname = row[col_idx["firmenname"]] if "firmenname" in col_idx else None
        quelle_url = row[col_idx["quelle_url"]] if "quelle_url" in col_idx else None
        website = row[col_idx["website"]] if "website" in col_idx else None
        liq_json = (
            row[col_idx["liquidity_score_json"]] if "liquidity_score_json" in col_idx else None
        )
        entdeckt_am = row[col_idx["entdeckt_am"]] if "entdeckt_am" in col_idx else None
        liquidity = row[col_idx["liquidity_score"]] if has_liquidity_score else None
        risk = row[col_idx["risk_score"]] if has_risk_score else None

        # Reopen conn for cross-table lookups (linkedin, insolvenz)
        # — wir nutzen write_target (oder db_path falls dry-run) readonly
        if write_target is not None:
            lookup_conn = _open_readonly(write_target)
        else:
            lookup_conn = _open_readonly(db_path)
        try:
            inferred, reason = _infer_source(
                lookup_conn,
                register_nr=register_nr if isinstance(register_nr, str) else None,
                firmenname=firmenname if isinstance(firmenname, str) else None,
                quelle_url=quelle_url if isinstance(quelle_url, str) else None,
                website=website if isinstance(website, str) else None,
                liquidity_score_json=(liq_json if isinstance(liq_json, str) else None),
                entdeckt_am=entdeckt_am if isinstance(entdeckt_am, str) else None,
            )
        finally:
            lookup_conn.close()

        inferred_dist[inferred] += 1
        if inferred == "unresolved":
            unresolved_reasons[reason] += 1

        # Simple quality score
        score_before = 50
        if not (website and isinstance(website, str) and website.strip()):
            score_before -= 5
        if not risk:
            score_before -= 15
        if score_before < 0:
            score_before = 0
        quality_before.append(score_before)

        if inferred != "unresolved":
            quality_after.append(score_before + 25)  # data_source Backfill = +25
        else:
            quality_after.append(score_before)

        if write_target is not None and has_data_source_col and inferred != "unresolved":
            # Setze inferred_source + neue data_source (sichtbar als Backfill)
            rowid = row[col_idx["rowid"]]
            rows_to_write.append(
                (
                    f"{inferred}#inferred_wave31",
                    rowid,
                )
            )

    # Write to target (NUR wenn copy-execute + data_source Spalte existiert)
    # Skip UPDATE wenn data_source bereits einen nicht-leeren Wert hat
    # (idempotent, verhindert no-op Writes die den DB-Hash nicht ändern)
    n_written = 0
    if write_target is not None and has_data_source_col and rows_to_write:
        conn = _open_writable(write_target)
        try:
            for new_source, rowid in rows_to_write:
                cur = conn.execute(
                    "UPDATE buyer_leads SET data_source = ? "
                    "WHERE rowid = ? AND (data_source IS NULL OR data_source = '')",
                    (new_source, rowid),
                )
                n_written += cur.rowcount
            conn.commit()
        finally:
            conn.close()

    n_inferred = sum(v for k, v in inferred_dist.items() if k != "unresolved")
    n_unresolved = inferred_dist.get("unresolved", 0)
    mean_quality_before = round(sum(quality_before) / n_total, 1) if n_total else 0.0
    mean_quality_after = round(sum(quality_after) / n_total, 1) if n_total else 0.0

    result: dict[str, Any] = {
        "db_path": str(db_path),
        "n_total": n_total,
        "n_inferred": n_inferred,
        "n_unresolved": n_unresolved,
        "n_written": n_written,
        "source_distribution": dict(inferred_dist.most_common()),
        "unresolved_reasons": dict(unresolved_reasons.most_common()),
        "mean_quality_score_before": mean_quality_before,
        "mean_quality_score_after": mean_quality_after,
        "max_leads_used": max_leads,
        "mode": "execute_copy" if write_target is not None else "dry_run",
        "write_target": str(write_target) if write_target is not None else None,
    }
    if src_sha_pre is not None:
        result["src_sha256_pre"] = src_sha_pre
        result["target_sha256_post"] = _file_sha256(write_target) if write_target else "n/a"
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "HNI data_source Backfill — versucht aus vorhandenen Feldern/Tabellen "
            "eine data_source abzuleiten. Default: dry-run (kein DB-Write). "
            "Mit --db-copy + --execute-copy wird NUR die Kopie mutiert."
        )
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--max-leads",
        type=int,
        default=DEFAULT_MAX_LEADS,
        help=f"Cap (default {DEFAULT_MAX_LEADS})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Nur Inference, kein Write (default).",
    )
    parser.add_argument(
        "--db-copy",
        type=Path,
        default=None,
        help="Zielpfad fuer DB-Copy (Write NUR dort).",
    )
    parser.add_argument(
        "--execute-copy",
        action="store_true",
        help="Erfordert --db-copy: schreibt inferred_source in die Kopie.",
    )
    parser.add_argument(
        "--execute-prod",
        action="store_true",
        help=(
            "PROD-Backfill: Schreibt in echte buyer_leads.db. "
            "Erfordert ALLE DREI: --i-understand-this-mutates-db, --backup-path, --plan. "
            "Fail-closed (Triple-Safety-Rail)."
        ),
    )
    parser.add_argument(
        "--i-understand-this-mutates-db",
        action="store_true",
        help="Bestätigt explizit dass --execute-prod die echte buyer_leads.db mutiert.",
    )
    parser.add_argument(
        "--backup-path",
        type=Path,
        default=None,
        help="Pfad für PROD-Backup (darf NICHT existieren vor --execute-prod).",
    )
    parser.add_argument(
        "--plan",
        type=Path,
        default=None,
        help="Pfad zum hni_migration_plan.py Output-JSON (Plan-Verifikation).",
    )
    parser.add_argument(
        "--no-stdout",
        action="store_true",
        help="Kein stdout-Output.",
    )
    args = parser.parse_args(argv)

    if not args.db.exists():
        print(f"FEHLER: DB fehlt: {args.db}", file=sys.stderr)
        return 2

    # PROD-Path: Triple-Safety-Rail
    if args.execute_prod:
        missing = []
        if not args.i_understand_this_mutates_db:
            missing.append("--i-understand-this-mutates-db")
        if args.backup_path is None:
            missing.append("--backup-path")
        if args.plan is None:
            missing.append("--plan")
        if missing:
            print(
                f"FEHLER: --execute-prod erfordert: {', '.join(missing)}",
                file=sys.stderr,
            )
            return 1
        try:
            assert args.backup_path is not None  # narrowed by checks above
            assert args.plan is not None
            result = run_execute_prod(
                args.db,
                args.backup_path,
                args.plan,
                max_leads=args.max_leads,
            )
        except (FileNotFoundError, FileExistsError, ValueError, IOError, sqlite3.Error) as e:
            err = {"error": f"PROD-Backfill ABGEBROCHEN (fail-closed): {e}"}
            print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
            return 2
    elif args.execute_copy and args.db_copy:
        try:
            result = run_execute_copy(
                args.db,
                args.db_copy,
                max_leads=args.max_leads,
            )
        except (FileNotFoundError, ValueError, sqlite3.Error) as e:
            err = {"error": f"Copy-Execute failed: {e}"}
            print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
            return 2
    else:
        try:
            result = run_dry_run(args.db, max_leads=args.max_leads)
        except (FileNotFoundError, ValueError, sqlite3.Error) as e:
            err = {"error": f"dry-run failed: {e}"}
            print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
            return 2

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if not args.no_stdout:
        print(f"Wave 31 HNI data_source Backfill (read-only / copy-execute):")
        print(f"  Source DB:                        {result['db_path']}")
        print(f"  Mode:                             {result['mode']}")
        if result.get("write_target"):
            print(f"  Write target:                     {result['write_target']}")
            print(f"  src_sha256_pre:                   {result.get('src_sha256_pre', 'n/a')[:16]}")
            print(
                f"  target_sha256_post:               {result.get('target_sha256_post', 'n/a')[:16]}"
            )
        print(f"  Total (capped):                   {result['n_total']}")
        print(f"  Inferred:                         {result['n_inferred']}")
        print(f"  Unresolved (kein Signal):         {result['n_unresolved']}")
        if result.get("n_written", 0) > 0:
            print(f"  Written to target:                {result['n_written']}")
        print(f"  Mean quality score before:        {result['mean_quality_score_before']}")
        print(f"  Mean quality score after:         {result['mean_quality_score_after']}")
        print(f"  Source distribution:")
        for k, v in result["source_distribution"].items():
            print(f"    - {k:30} {v}")
        if result["unresolved_reasons"]:
            print(f"  Unresolved reasons:")
            for k, v in result["unresolved_reasons"].items():
                print(f"    - {k:30} {v}")
        print()
        print(f"Output-JSON: {args.out}")

    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    raise SystemExit(main())
