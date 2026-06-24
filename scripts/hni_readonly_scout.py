"""
HNI Read-Only Quality Scout — Wave 28 + Gate (Wave 29).
========================================================

**Zweck** (Wave 28, READ-ONLY):
Scannt die HNI `buyer_leads.db` in strikter read-only Mode und
erzeugt aggregierte Qualitaets-Metriken. KEIN Schreibzugriff, KEIN
Sheets-Export, KEIN Live-Call.

**Wave 29 Erweiterung — `--gate` Mode**:
  - Hartkodierte Regeln fuer DSGVO-/Do-not-contact-Readiness
  - `n_export_ready >= 1` (sonst warning, kein hard_fail — Datenlage)
  - `n_missing_data_source` als warning
  - `supp_list_exists == True` als informational (noetig fuer Fail-Closed-Suppression)
  - KEIN hard_fail fuer n_insolvenz_flag / n_natural_person
    (das ist Scout, nicht Pre-Commit; Apollo-Import hat eigenes Gate)

**Was NICHT existiert** (bewusst weggelassen):
  - Keine `do_not_contact` Modifikation
  - Kein Sheets-Export
  - Keine DB-Mutation
  - Kein Apollo-Import-Pfad
  - Kein PII im stdout
  - Kein `.env`-File-Read

**Hard Guards**:
  - PRAGMA query_only=ON (SQLite enforced)
  - Read-only Connection (kein `INSERT/UPDATE/DELETE`)
  - Bei kaputter/fehlender DB: Exit 2, kein Crash
  - Bei fehlender Suppression-List: Warning, keine Eskalation
  - Stdout enthaelt nur aggregierte Zahlen + Tabellennamen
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
DEFAULT_OUT = HNI_ROOT / "scripts" / "artifacts" / "hni_readonly_scout.json"

#: Welche Spalten geprueft werden (Whitelist, niemals PII im Output).
#: Wir geben NUR Spalten-Namen + Anzahl aus, NIE Spalten-Werte.
COVERAGE_FIELDS: tuple[str, ...] = (
    "telefon",
    "email",
    "risk_score",
    "last_news_check",
    "data_source",
    "liquidity_score",
    "confidence",
    "register_nr",
    "insolvenz_flag",
    "is_natural_person",
)


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    """Prueft, ob Tabelle die Spalte hat (defensive fuer unbekannte Schemas)."""
    try:
        cur = conn.execute(f"PRAGMA table_info({table})")
        return any(r[1] == column for r in cur.fetchall())
    except sqlite3.Error:
        return False


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    """Oeffnet DB in strikter read-only Mode (PRAGMA query_only=ON).

    Raises:
        FileNotFoundError, sqlite3.Error
    """
    if not db_path.exists():
        raise FileNotFoundError(f"DB nicht gefunden: {db_path}")
    # uri=True + mode=ro → OS-level readonly. PRAGMA query_only = Defense-in-depth.
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def scout_hni_quality(
    db_path: Path = DEFAULT_DB,
    *,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Scannt HNI-DB und liefert aggregierte Qualitaets-Metriken.

    Returns:
        dict mit:
        - db_path: absoluter Pfad
        - n_total: Anzahl Leads total
        - n_by_table: dict[table -> count]
        - n_with_phone, n_with_email
        - n_stale_risk_score: NULL oder 0
        - n_missing_last_news_check
        - n_missing_data_source
        - n_missing_register_nr
        - n_insolvenz_flag
        - n_natural_person
        - n_with_liquidity_score
        - n_with_confidence
        - supp_list_exists: bool (ob suppression_list.json da ist)
        - supp_list_size: int (Anzahl Eintraege, falls lesbar)
        - field_coverage: dict[field -> n_non_null]
        - tables: list[str]
        - n_export_ready: leads mit phone UND email UND risk_score UND register_nr
        - n_manual_review: leads mit is_natural_person=1 ODER fehlender liquidity_score
    """
    result: dict[str, Any] = {
        "db_path": str(db_path),
        "n_total": 0,
        "tables": [],
        "n_by_table": {},
        "field_coverage": {},
        "n_with_phone": 0,
        "n_with_email": 0,
        "n_stale_risk_score": 0,
        "n_missing_last_news_check": 0,
        "n_missing_data_source": 0,
        "n_missing_register_nr": 0,
        "n_insolvenz_flag": 0,
        "n_natural_person": 0,
        "n_with_liquidity_score": 0,
        "n_with_confidence": 0,
        "n_export_ready": 0,
        "n_manual_review": 0,
        "supp_list_exists": False,
        "supp_list_size": 0,
    }

    conn = _open_readonly(db_path)
    try:
        # Tabellen-Inventar
        cur = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        tables = [r[0] for r in cur.fetchall()]
        result["tables"] = tables

        # Counts pro Tabelle
        for t in tables:
            try:
                cur = conn.execute(f"SELECT COUNT(*) FROM {t}")
                result["n_by_table"][t] = cur.fetchone()[0]
            except sqlite3.Error as e:
                log.warning("Skip table %s: %s", t, e)

        # buyer_leads Tabelle vorhanden?
        if "buyer_leads" not in tables:
            result["n_total"] = 0
            return result

        # Total-Count
        result["n_total"] = result["n_by_table"].get("buyer_leads", 0)

        # Pro Spalte: non-null Counts (Coverage-Analyse)
        for field in COVERAGE_FIELDS:
            if not _has_column(conn, "buyer_leads", field):
                result["field_coverage"][field] = None
                continue
            try:
                cur = conn.execute(
                    f"SELECT COUNT(*) FROM buyer_leads WHERE {field} IS NOT NULL AND {field} != ''"
                )
                result["field_coverage"][field] = cur.fetchone()[0]
            except sqlite3.Error:
                result["field_coverage"][field] = None

        def _count_or_none(sql: str) -> int | None:
            try:
                return conn.execute(sql).fetchone()[0]
            except sqlite3.Error:
                return None

        # Spezifische Aggregat-Checks (skip wenn Spalte fehlt)
        if _has_column(conn, "buyer_leads", "telefon"):
            result["n_with_phone"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads WHERE telefon IS NOT NULL AND telefon != ''"
            )
        if _has_column(conn, "buyer_leads", "email"):
            result["n_with_email"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads WHERE email IS NOT NULL AND email != ''"
            )
        if _has_column(conn, "buyer_leads", "risk_score"):
            result["n_stale_risk_score"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads WHERE risk_score IS NULL OR risk_score = 0.0"
            )
        if _has_column(conn, "buyer_leads", "last_news_check"):
            result["n_missing_last_news_check"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads WHERE last_news_check IS NULL OR last_news_check = ''"
            )
        if _has_column(conn, "buyer_leads", "data_source"):
            result["n_missing_data_source"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads WHERE data_source IS NULL OR data_source = ''"
            )
        if _has_column(conn, "buyer_leads", "register_nr"):
            result["n_missing_register_nr"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads WHERE register_nr IS NULL OR register_nr = ''"
            )
        if _has_column(conn, "buyer_leads", "insolvenz_flag"):
            result["n_insolvenz_flag"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads WHERE insolvenz_flag = 1"
            )
        if _has_column(conn, "buyer_leads", "is_natural_person"):
            result["n_natural_person"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads WHERE is_natural_person = 1"
            )
        if _has_column(conn, "buyer_leads", "liquidity_score"):
            result["n_with_liquidity_score"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads WHERE liquidity_score IS NOT NULL"
            )
        if _has_column(conn, "buyer_leads", "confidence"):
            result["n_with_confidence"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads WHERE confidence IS NOT NULL"
            )
        # Export-ready: phone + email + risk + register_nr (alle Spalten muessen da sein)
        if all(
            _has_column(conn, "buyer_leads", c)
            for c in ("telefon", "email", "risk_score", "register_nr")
        ):
            result["n_export_ready"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads "
                "WHERE telefon IS NOT NULL AND telefon != '' "
                "AND email IS NOT NULL AND email != '' "
                "AND risk_score IS NOT NULL AND risk_score != 0.0 "
                "AND register_nr IS NOT NULL AND register_nr != ''"
            )
        # Manual-review: natural_person OR missing liquidity
        if _has_column(conn, "buyer_leads", "is_natural_person") and _has_column(
            conn, "buyer_leads", "liquidity_score"
        ):
            result["n_manual_review"] = _count_or_none(
                "SELECT COUNT(*) FROM buyer_leads "
                "WHERE is_natural_person = 1 OR liquidity_score IS NULL"
            )
    finally:
        conn.close()

    # Suppression-List (PRIVACY-relevant, read-only Check ob vorhanden)
    supp = HNI_ROOT / "data" / "suppression_list.json"
    if supp.exists():
        result["supp_list_exists"] = True
        try:
            data = json.loads(supp.read_text(encoding="utf-8"))
            if isinstance(data, list):
                result["supp_list_size"] = len(data)
            elif isinstance(data, dict) and "entries" in data:
                result["supp_list_size"] = len(data["entries"])
            else:
                # JSON ist valides JSON, aber nicht die erwartete Struktur
                log.warning(
                    "suppression_list.json hat unerwartete Struktur: "
                    "erwartet list oder dict mit 'entries' key, gefunden: %s",
                    type(data).__name__,
                )
                # Wave 30: malformed-Flag fuer Gate
                result["supp_list_malformed"] = (
                    f"unerwartete Struktur: {type(data).__name__} "
                    f"(erwartet list oder dict mit 'entries' key)"
                )
        except (OSError, json.JSONDecodeError) as e:
            # Wave 29: Statt pass → expliziter Warning-Log, damit Operator
            # mitbekommt dass die Suppression-Liste ignoriert wird.
            log.warning(
                "suppression_list.json FEHLER beim Lesen: %s — "
                "Suppression-Gate laeuft mit leerer Liste",
                e,
            )
            # Wave 30: malformed-Flag fuer Gate (Gate behandelt das als
            # optionalen Hard-Fail — s. run_hni_quality_gate)
            result["supp_list_malformed"] = f"JSON parse error: {e}"

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return result


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "HNI Read-Only Quality Scout — aggregiert Metriken aus buyer_leads.db. "
            "STRICT read-only. Kein Schreibzugriff, kein Sheets-Export. "
            "Wave 29: --gate Mode fuer Quality-Gate. "
            "Wave 30: --init-suppression-list und --strict."
        )
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--no-stdout",
        action="store_true",
        help="Kein stdout-Output (nur Datei)",
    )
    parser.add_argument(
        "--gate",
        action="store_true",
        help="Wave 29: Quality-Gate ausfuehren (exit 0/1/2).",
    )
    parser.add_argument(
        "--init-suppression-list",
        action="store_true",
        help=(
            "Wave 30: Erstellt data/suppression_list.json (leer/strukturkonform) "
            "wenn nicht vorhanden. KEIN PII. Ueberschreibt NICHT."
        ),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Wave 30: --gate laeuft strikt — Warnings werden zu Hard-Failures. "
            "Nur fuer CI-/Cron-Einsatz."
        ),
    )
    args = parser.parse_args(argv)

    # Wave 30: --init-suppression-list (VOR DB-Check; hat nichts mit DB zu tun)
    if args.init_suppression_list:
        return _init_suppression_list()

    if not args.db.exists():
        print(f"FEHLER: DB fehlt: {args.db}", file=sys.stderr)
        return 2

    try:
        summary = scout_hni_quality(args.db, output_path=args.out)
    except (FileNotFoundError, sqlite3.Error) as e:
        err = {"error": f"scout_hni_quality failed: {e}"}
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 2

    if not args.no_stdout:
        print(f"Wave 30 HNI Read-Only Quality Scout:")
        print(f"  DB (read-only):                 {summary['db_path']}")
        print(f"  Total (buyer_leads):            {summary['n_total']}")
        print(f"  Tables:                         {', '.join(summary['tables'])}")
        print(f"  Field-Coverage (non-null/empty):")
        for field, count in summary["field_coverage"].items():
            print(f"    - {field:25} {count}")
        print(f"  With phone:                     {summary['n_with_phone']}")
        print(f"  With email:                     {summary['n_with_email']}")
        print(f"  Stale risk_score (NULL/0):      {summary['n_stale_risk_score']}")
        print(f"  Missing last_news_check:        {summary['n_missing_last_news_check']}")
        print(f"  Missing data_source:            {summary['n_missing_data_source']}")
        print(f"  Missing register_nr:            {summary['n_missing_register_nr']}")
        print(f"  Insolvenz-Flag:                 {summary['n_insolvenz_flag']}")
        print(f"  Natural-Person:                 {summary['n_natural_person']}")
        print(f"  With liquidity_score:           {summary['n_with_liquidity_score']}")
        print(f"  With confidence:                {summary['n_with_confidence']}")
        print(f"  Export-ready (phone+email+...): {summary['n_export_ready']}")
        print(f"  Manual-review (natural/missing): {summary['n_manual_review']}")
        print(
            f"  Suppression-Liste vorhanden:    {summary['supp_list_exists']} ({summary['supp_list_size']} Eintraege)"
        )
        print()
        print(f"Output-JSON: {args.out}")

    # Wave 29: --gate Mode (Quality Gate)
    if args.gate:
        gate_result = run_hni_quality_gate(summary, strict=args.strict)
        gate_path = args.out.parent / "hni_quality_gate.json"
        gate_path.write_text(
            json.dumps(
                {
                    "summary_metrics": {
                        "n_total": summary["n_total"],
                        "n_with_phone": summary["n_with_phone"],
                        "n_with_email": summary["n_with_email"],
                        "n_export_ready": summary["n_export_ready"],
                        "n_missing_data_source": summary["n_missing_data_source"],
                        "n_natural_person": summary["n_natural_person"],
                        "n_insolvenz_flag": summary["n_insolvenz_flag"],
                        "supp_list_exists": summary["supp_list_exists"],
                    },
                    "gate": gate_result,
                    "strict_mode": args.strict,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        if not args.no_stdout:
            print()
            print(f"Wave 30 HNI Quality Gate{' (STRICT)' if args.strict else ''}:")
            print(f"  Passed:        {gate_result['passed']}")
            print(f"  Exit-Code:     {gate_result['exit_code']}")
            print(f"  Checks run:    {gate_result['checks_run']}")
            print(f"  Hard failures: {len(gate_result['hard_failures'])}")
            print(f"  Warnings:      {len(gate_result['warnings'])}")
            if gate_result["hard_failures"]:
                print("  Hard failures:")
                for hf in gate_result["hard_failures"]:
                    print(f"    - {hf}")
            if gate_result["warnings"]:
                print("  Warnings:")
                for w in gate_result["warnings"]:
                    print(f"    - {w}")
            print()
            print(f"Gate-Output-JSON: {gate_path}")
        return gate_result["exit_code"]

    return 0


# ------------------------------------------------------------------
# Wave 30: --init-suppression-list
# ------------------------------------------------------------------
DEFAULT_SUPP_LIST = HNI_ROOT / "data" / "suppression_list.json"

# Strukturkonsistentes leeres Template. KEIN PII.
_EMPTY_SUPP_LIST: dict[str, Any] = {
    "_schema": "https://example.invalid/schemas/suppression_list_v1.json",
    "_version": 1,
    "last_updated": None,
    "entries": [],
}


def _init_suppression_list() -> int:
    """Erstellt data/suppression_list.json wenn nicht vorhanden.

    - KEIN PII
    - KEIN Ueberschreiben vorhandener Dateien
    - Strukturkonsistent (empty entries list, schema version)
    - gitignored (data/) — keine Versionskontrolle
    """
    DEFAULT_SUPP_LIST.parent.mkdir(parents=True, exist_ok=True)
    if DEFAULT_SUPP_LIST.exists():
        print(
            f"IDEMPOTENT: suppression_list.json existiert bereits: "
            f"{DEFAULT_SUPP_LIST} (nicht ueberschrieben)",
            file=sys.stderr,
        )
        return 0
    DEFAULT_SUPP_LIST.write_text(
        json.dumps(_EMPTY_SUPP_LIST, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Wave 30 Suppression-Liste initialisiert: {DEFAULT_SUPP_LIST}")
    print(f"  entries: 0 (leer, KEIN PII)")
    print(f"  gitignored via data/")
    return 0


# ------------------------------------------------------------------
# Wave 29: Quality Gate
# ------------------------------------------------------------------
#: Minimale Anzahl export-ready Leads (warning, kein hard_fail — Datenlage).
#: HNI DB hat aktuell 0 export-ready (per Wave-28 Scout); Gate ist deswegen
#: warning-only, nicht hard_fail, weil das den Apollo-Import-Workflow blockieren
#: wuerde (noch keine Leads vorhanden).
MIN_EXPORT_READY_WARNING: int = 1

#: Maximale fehlende data_source (warning, weil Apollo-Import diese automatisch fuellt).
MAX_MISSING_DATA_SOURCE_WARNING: int = 0  # Alle 95 Leads hatten 2026-06-23 kein data_source

#: Suppression-Liste ist Pflicht fuer Fail-Closed (warning, nicht hard_fail).
SUPPRESSION_LIST_REQUIRED: bool = True


def run_hni_quality_gate(
    summary: dict[str, Any],
    *,
    strict: bool = False,
) -> dict[str, Any]:
    """Prueft HNI-Quality-Regeln (Wave 29 + Wave 30).

    Args:
        summary: scout_hni_quality-Output.
        strict: Wenn True (Wave 30), werden Warnings zu Hard-Failures.

    Returns:
        dict mit:
        - passed: bool (True wenn keine hard_failures)
        - exit_code: 0/1/2
        - hard_failures: list[dict]
        - warnings: list[str]
        - checks_run: int
    """
    hard_failures: list[dict] = []
    warnings: list[str] = []
    checks_run = 0

    # 1. DB lesbar (summary["db_path"] muss da sein)
    checks_run += 1
    if not summary.get("db_path"):
        hard_failures.append({"rule": "db_path_missing", "error": "summary.db_path ist leer"})

    # 2. n_total > 0 (sonst hard_fail — leere DB)
    checks_run += 1
    n_total = summary.get("n_total") or 0
    if n_total == 0:
        hard_failures.append(
            {
                "rule": "n_total_positive",
                "metric": "n_total",
                "value": n_total,
                "expected_min": 1,
            }
        )

    # 3. n_export_ready — informational warning
    checks_run += 1
    n_export_ready = summary.get("n_export_ready") or 0
    if n_export_ready < MIN_EXPORT_READY_WARNING:
        warnings.append(
            f"n_export_ready={n_export_ready} < {MIN_EXPORT_READY_WARNING} "
            f"(Datenlage: noch keine Leads mit phone+email+risk+register_nr; "
            f"Apollo-Import befuellt das)"
        )

    # 4. n_missing_data_source — informational warning
    checks_run += 1
    n_missing_ds = summary.get("n_missing_data_source") or 0
    if n_missing_ds > MAX_MISSING_DATA_SOURCE_WARNING:
        warnings.append(
            f"n_missing_data_source={n_missing_ds} > "
            f"{MAX_MISSING_DATA_SOURCE_WARNING} "
            f"(Apollo-Import setzt data_source automatisch)"
        )

    # 5. n_natural_person — informational
    checks_run += 1
    n_natural = summary.get("n_natural_person") or 0
    if n_natural > 0:
        # Kein hard_fail, nur informational — natuerliche Personen sind OK,
        # sollten aber per Suppression-List separat behandelt werden.
        warnings.append(
            f"n_natural_person={n_natural} — prufen, ob Suppression-List "
            f"korrekt befuellt ist (DSGVO Art. 21)"
        )

    # 6. Suppression-List — informational warning
    checks_run += 1
    if SUPPRESSION_LIST_REQUIRED and not summary.get("supp_list_exists"):
        warnings.append(
            "data/suppression_list.json FEHLT — Suppression-Gate laeuft mit "
            "leerer Liste (fail-closed in Modul, aber keine realen Widersprueche "
            "geprueft). Owner-Aktion: Datei mit `data/suppression_list.example.json` "
            "als Template anlegen."
        )

    # 7. Wave 30: Suppression-List malformed (Struktur-Surprise) → hard_fail
    # wenn `supp_list_malformed` als Marker im summary steht (gesetzt durch
    # main / scout wenn load fehlschlaegt). Default: nicht im summary.
    checks_run += 1
    if summary.get("supp_list_malformed"):
        hard_failures.append(
            {
                "rule": "supp_list_malformed",
                "error": summary.get("supp_list_malformed"),
                "expected": "valid list OR dict with 'entries' key",
            }
        )

    # 8. Kein hard_fail fuer n_insolvenz_flag (Scout, nicht Pre-Commit)
    # Info-Output: Insolvenz-Flag ist ein guter Indikator, kein Gate-Block

    # Wave 30: strict mode — warnings werden zu hard_failures
    if strict:
        for w in warnings:
            hard_failures.append({"rule": "warning_in_strict", "warning": w})
        warnings = []  # In strict mode: alle warnings sind jetzt failures

    passed = not hard_failures
    exit_code = 0 if passed else 1
    if n_total == 0 and not summary.get("tables"):
        # Wenn DB nicht lesbar war (keine tables)
        exit_code = 2

    return {
        "passed": passed,
        "exit_code": exit_code,
        "hard_failures": hard_failures,
        "warnings": warnings,
        "checks_run": checks_run,
        "strict_mode": strict,
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    raise SystemExit(main())
