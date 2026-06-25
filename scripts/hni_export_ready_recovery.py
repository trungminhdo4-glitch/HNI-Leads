"""HNI Export-Ready Recovery Module (Wave 33).

**Zweck**:
Versucht aus vorhandenen Feldern/Tabellen `email_inferred` und
`risk_score_inferred` abzuleiten, um die `export_ready=0`-Quote zu senken.

**Heuristiken** (alle READ-ONLY In-Memory; Write nur in DB-Copy):

  - H2 (Website -> Domain): extrahiert eTLD+1 aus `website` URL.
  - H3 (Domain -> Email-Kandidat): baut `info@<domain>`, `kontakt@<domain>`.
  - H4 (Risk-Score-Derivation): nutzt liquidity_score + insolvenz_flag + last_news_check.
  - H5 (NULL risk_score -> 0.05 default): ehrliche Markierung "unbekannt".

**Hard Guards**:
  - Default: dry-run (KEIN DB-Write)
  - `--db-copy <path>` + `--execute-copy`: schreibt NUR in Kopie
  - NIEMALS overwrite von `email` oder `risk_score` (separate Spalten!)
  - Falls Spalte fehlt: nur Read-In-Memory, kein Write
  - Kein PII im Summary (nur Counts + Buckets)

**Use**:
```powershell
.\\.venv\\Scripts\\python.exe scripts\\hni_export_ready_recovery.py --dry-run --no-stdout
.\\.venv\\Scripts\\python.exe scripts\\hni_export_ready_recovery.py --db-copy scripts\\artifacts\\buyer_leads_recovery_w33_copy.db --execute-copy --no-stdout
```
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import shutil
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

HNI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = HNI_ROOT / "buyer_leads.db"
DEFAULT_OUT = HNI_ROOT / "scripts" / "artifacts" / "hni_export_ready_recovery.json"

# DoS-Hardening
DEFAULT_MAX_LEADS: int = 10000

# Domain-Blocklist (CDN/Hosting — nicht für info@-Pattern nutzen)
DOMAIN_BLOCKLIST: frozenset[str] = frozenset(
    {
        "gstatic.com",
        "google.com",
        "googleapis.com",
        "googledomains.com",
        "ggpht.com",
        "youtube.com",
        "wixpress.com",
        "squarespace.com",
        "s3.amazonaws.com",
        "amazonaws.com",
        "cloudflare.com",
        "wordpress.com",
        "wp.com",
        "wpmudev.com",
        "gmpg.org",
        "schema.org",
    }
)

# Generic Email-Localparts (NICHT personal)
GENERIC_LOCALS: frozenset[str] = frozenset(
    {
        "info",
        "kontakt",
        "contact",
        "office",
        "mail",
        "hello",
        "post",
        "service",
        "support",
        "anfrage",
        "vertrieb",
        "verkauf",
    }
)

# G6 DoS
MAX_WEBSITE_LEN: int = 500
MAX_DOMAIN_LEN: int = 253


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    try:
        cur = conn.execute(f"PRAGMA table_info({table})")
        return any(r[1] == column for r in cur.fetchall())
    except sqlite3.Error:
        return False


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


def extract_domain(website: str | None) -> str | None:
    """H2: extrahiert eTLD+1 aus URL. Returns None bei ungültiger URL.

    Beispiele:
      https://www.co2.de/impressum -> co2.de
      https://shop.co2.de          -> co2.de (eTLD+1 fallback)
      http://example.com:8080/path -> example.com
      not a url                    -> None
    """
    if not website or not isinstance(website, str):
        return None
    w = website.strip()
    if not w or len(w) > MAX_WEBSITE_LEN:
        return None
    # Schema-Prefix entfernen
    if "://" in w:
        try:
            after = w.split("://", 1)[1]
        except IndexError:
            return None
    else:
        after = w
    # Path, Query, Fragment entfernen
    after = after.split("/", 1)[0]
    # Port entfernen
    after = after.split(":", 1)[0]
    # Userinfo entfernen
    after = after.split("@", 1)[-1]
    # Lowercase
    after = after.strip().lower()
    if not after:
        return None
    # www. entfernen
    if after.startswith("www."):
        after = after[4:]
    # Sehr einfach: nimm letzten 2-3 TLD-Teile (de, com, co.uk, com.au, org.uk, ...)
    parts = after.split(".")
    if len(parts) < 2:
        return None
    # 2-Teilige Domains wie "co2.de" -> "co2.de"
    # 3-Teilige wie "shop.co2.de" -> "co2.de"
    # 4-Teilige wie "shop.co2.co.uk" -> "co2.co.uk" (eTLD+1 mit .co.uk SLD)
    if len(parts) == 2:
        return after
    if len(parts) == 3:
        return ".".join(parts[-2:])
    # 4+ Teile
    sld = parts[-2]
    tld = parts[-1]
    if sld in ("co", "com", "org", "net", "gov", "ac", "edu"):
        # co.uk, com.au etc.
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def build_email_candidates(domain: str | None) -> list[str]:
    """H3: baut info@<domain> + kontakt@<domain>. Returns [] wenn domain blocklist."""
    if not domain or len(domain) > MAX_DOMAIN_LEN:
        return []
    if domain in DOMAIN_BLOCKLIST:
        return []
    return [f"info@{domain}", f"kontakt@{domain}"]


def infer_risk_score(
    *,
    liquidity_score: float | None,
    insolvenz_flag: int | None,
    last_news_check: str | None,
    risk_score_raw: float | None,
) -> tuple[float | None, str | None]:
    """H4 + H5: leitet risk_score_inferred ab.

    Returns (risk_score_inferred, marker).
      - H4: liquidity>0, insolvenz=0, last_news_check vorhanden -> 0.05-0.30 abgeleitet
      - H5: risk_score NULL + last_news_check NULL -> 0.05 (default unknown)
      - sonst: None
    """
    has_liquidity = liquidity_score is not None and float(liquidity_score) > 0.0
    has_insolvenz = bool(insolvenz_flag) and int(insolvenz_flag) != 0
    has_news = bool(last_news_check) and str(last_news_check).strip() != ""

    # H4: nur wenn Original-Risk-Score=0 (nicht überschreiben)
    if (
        risk_score_raw is not None
        and float(risk_score_raw) == 0.0
        and has_liquidity
        and not has_insolvenz
        and has_news
    ):
        assert liquidity_score is not None
        derived = max(0.05, min(0.3, float(liquidity_score) * 0.3))
        return (round(derived, 3), "#derived_from_liquidity_2026")

    # H5: NULL + kein News-Check -> 0.05 default
    if risk_score_raw is None and not has_news:
        return (0.05, "#no_news_check")

    return (None, None)


# ---------------------------------------------------------------------------
# Main logic
# ---------------------------------------------------------------------------
def run_dry_run(
    db_path: Path,
    *,
    max_leads: int = DEFAULT_MAX_LEADS,
) -> dict[str, Any]:
    """Dry-Run: In-Memory-Inference OHNE DB-Write."""
    return _run(db_path, max_leads=max_leads, write_target=None)


def run_execute_copy(
    src_db: Path,
    target_db: Path,
    *,
    max_leads: int = DEFAULT_MAX_LEADS,
) -> dict[str, Any]:
    """Copy-Execute: Kopiert src nach target, schreibt NUR target.

    Fuegt automatisch die Recovery-Spalten (email_inferred, risk_score_inferred,
    +_marker) hinzu, falls noch nicht vorhanden.
    """
    if target_db.resolve() == DEFAULT_DB.resolve():
        raise ValueError(
            f"Safety-Guard: target_db darf NICHT die echte buyer_leads.db sein: {target_db}"
        )
    if src_db.resolve() == target_db.resolve():
        raise ValueError(f"Safety-Guard: src_db == target_db: {src_db}")
    target_db.parent.mkdir(parents=True, exist_ok=True)
    src_sha_pre = _file_sha256(src_db)
    shutil.copy2(src_db, target_db)
    log.info("Copy: %s -> %s (sha256_pre=%s)", src_db, target_db, src_sha_pre[:16])
    # Add recovery columns if missing (idempotent)
    _add_recovery_columns(target_db)
    return _run(
        target_db,
        max_leads=max_leads,
        write_target=target_db,
        src_sha_pre=src_sha_pre,
        _skip_write_target_guard=True,
    )


def _add_recovery_columns(target_db: Path) -> None:
    """Add email_inferred + risk_score_inferred columns (idempotent)."""
    conn = _open_writable(target_db)
    try:
        existing = {r[1] for r in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()}
        for col_ddl in (
            ("email_inferred", "TEXT"),
            ("email_inferred_marker", "TEXT"),
            ("risk_score_inferred", "REAL"),
            ("risk_score_inferred_marker", "TEXT"),
        ):
            col_name, col_type = col_ddl
            if col_name not in existing:
                conn.execute(f"ALTER TABLE buyer_leads ADD COLUMN {col_name} {col_type}")
                log.info("Added column: %s %s", col_name, col_type)
        conn.commit()
    finally:
        conn.close()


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
        if write_target.resolve() == DEFAULT_DB.resolve():
            raise ValueError(
                f"Safety-Guard: write_target darf NICHT die echte buyer_leads.db sein: {write_target}"
            )
        if write_target.resolve() == db_path.resolve():
            raise ValueError(
                f"Safety-Guard: write_target == db_path (wuerde Source mutieren): {write_target}"
            )

    conn = _open_readonly(db_path)
    try:
        if not _has_column(conn, "buyer_leads", "register_nr"):
            return {"error": "buyer_leads Tabelle fehlt", "n_total": 0}

        wanted = [
            "rowid",
            "register_nr",
            "firmenname",
            "website",
            "email",
            "telefon",
            "risk_score",
            "liquidity_score",
            "insolvenz_flag",
            "last_news_check",
            "data_source",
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
    col_idx = {n: i for i, n in enumerate(existing)}

    # Check if write_target has the recovery columns
    has_email_inferred_col = False
    has_risk_score_inferred_col = False
    if write_target is not None:
        tmp = _open_readonly(write_target)
        try:
            has_email_inferred_col = _has_column(tmp, "buyer_leads", "email_inferred")
            has_risk_score_inferred_col = _has_column(tmp, "buyer_leads", "risk_score_inferred")
        finally:
            tmp.close()
        if not has_email_inferred_col or not has_risk_score_inferred_col:
            log.warning(
                "Recovery-Spalten fehlen in %s (email_inferred=%s, risk_score_inferred=%s). "
                "Write wird uebersprungen.",
                write_target,
                has_email_inferred_col,
                has_risk_score_inferred_col,
            )

    # Aggregate counters
    email_inferred_count = 0
    email_inferred_blocked_domain = 0
    email_inferred_no_website = 0
    risk_inferred_count = 0
    risk_inferred_h4_count = 0
    risk_inferred_h5_count = 0
    risk_inferred_blocked_insolvenz = 0
    domain_distribution: Counter = Counter()
    rows_to_write: list[tuple[Any, ...]] = []

    for row in rows:
        website = row[col_idx["website"]] if "website" in col_idx else None
        email = row[col_idx["email"]] if "email" in col_idx else None
        risk_score_raw = row[col_idx["risk_score"]] if "risk_score" in col_idx else None
        liquidity = row[col_idx["liquidity_score"]] if "liquidity_score" in col_idx else None
        insolvenz = row[col_idx["insolvenz_flag"]] if "insolvenz_flag" in col_idx else None
        last_news = row[col_idx["last_news_check"]] if "last_news_check" in col_idx else None
        rowid = row[col_idx["rowid"]]

        # H2: extract domain
        domain = extract_domain(website) if website else None
        # H3: build email candidates
        candidates = build_email_candidates(domain)
        if candidates:
            domain_distribution[domain] += 1
        # nur schreiben wenn noch kein email vorhanden
        if candidates and (not email or str(email).strip() == ""):
            email_inferred_count += 1
            if write_target is not None and has_email_inferred_col:
                # Speichere nur das erste (info@) Kandidat
                rows_to_write.append(
                    (
                        candidates[0],
                        "#domain_guess_2026",
                        rowid,
                    )
                )
        elif domain and domain in DOMAIN_BLOCKLIST:
            email_inferred_blocked_domain += 1
        else:
            email_inferred_no_website += 1

        # H4 + H5: risk score inference
        derived, marker = infer_risk_score(
            liquidity_score=liquidity,
            insolvenz_flag=insolvenz,
            last_news_check=last_news,
            risk_score_raw=risk_score_raw,
        )
        if derived is not None:
            risk_inferred_count += 1
            if marker == "#derived_from_liquidity_2026":
                risk_inferred_h4_count += 1
            elif marker == "#no_news_check":
                risk_inferred_h5_count += 1
            if write_target is not None and has_risk_score_inferred_col:
                rows_to_write.append(
                    (
                        derived,
                        marker or "",
                        rowid,
                    )
                )
        elif risk_score_raw is not None and float(risk_score_raw) > 0:
            # Original risk_score > 0 → keine Inferenz noetig
            pass
        elif (
            "insolvenz_flag" in col_idx
            and row[col_idx["insolvenz_flag"]] is not None
            and int(row[col_idx["insolvenz_flag"]]) != 0
        ):
            risk_inferred_blocked_insolvenz += 1

    # Write
    n_written = 0
    if (
        write_target is not None
        and (has_email_inferred_col or has_risk_score_inferred_col)
        and rows_to_write
    ):
        conn = _open_writable(write_target)
        try:
            for new_value, marker, rowid in rows_to_write:
                # determine column: if value is string -> email_inferred, else risk
                if isinstance(new_value, str):
                    if not has_email_inferred_col:
                        continue
                    cur = conn.execute(
                        "UPDATE buyer_leads SET email_inferred = ?, email_inferred_marker = ? WHERE rowid = ?",
                        (new_value, marker, rowid),
                    )
                else:
                    if not has_risk_score_inferred_col:
                        continue
                    cur = conn.execute(
                        "UPDATE buyer_leads SET risk_score_inferred = ?, risk_score_inferred_marker = ? WHERE rowid = ?",
                        (new_value, marker, rowid),
                    )
                n_written += cur.rowcount
            conn.commit()
        finally:
            conn.close()

    result: dict[str, Any] = {
        "db_path": str(db_path),
        "n_total": n_total,
        "n_email_inferred": email_inferred_count,
        "n_email_inferred_blocked_domain": email_inferred_blocked_domain,
        "n_email_inferred_no_website": email_inferred_no_website,
        "n_risk_score_inferred": risk_inferred_count,
        "n_risk_score_inferred_h4_liquidity": risk_inferred_h4_count,
        "n_risk_score_inferred_h5_no_news": risk_inferred_h5_count,
        "n_risk_score_inferred_blocked_insolvenz": risk_inferred_blocked_insolvenz,
        "domain_distribution": dict(domain_distribution.most_common(20)),
        "n_written": n_written,
        "max_leads_used": max_leads,
        "mode": "execute_copy" if write_target is not None else "dry_run",
        "write_target": str(write_target) if write_target is not None else None,
        "has_email_inferred_col": has_email_inferred_col if write_target else None,
        "has_risk_score_inferred_col": has_risk_score_inferred_col if write_target else None,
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
            "HNI Export-Ready Recovery (Wave 33) — leitet email_inferred und "
            "risk_score_inferred aus vorhandenen Feldern ab. Default: dry-run. "
            "Mit --db-copy + --execute-copy: schreibt NUR in Kopie."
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
        help="Erfordert --db-copy: schreibt inferred Werte in die Kopie.",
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

    if args.execute_copy and not args.db_copy:
        print(
            "FEHLER: --execute-copy erfordert --db-copy <path>",
            file=sys.stderr,
        )
        return 1

    try:
        if args.execute_copy and args.db_copy:
            result = run_execute_copy(
                args.db,
                args.db_copy,
                max_leads=args.max_leads,
            )
        else:
            result = run_dry_run(args.db, max_leads=args.max_leads)
    except (FileNotFoundError, ValueError, sqlite3.Error) as e:
        err = {"error": f"run failed: {e}"}
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 2

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if not args.no_stdout:
        print(f"Wave 33 HNI Export-Ready Recovery:")
        print(f"  Source DB:                            {result['db_path']}")
        print(f"  Mode:                                 {result['mode']}")
        if result.get("write_target"):
            print(f"  Write target:                         {result['write_target']}")
        print(f"  Total (capped):                       {result['n_total']}")
        print()
        print(f"  --- Email-Inference (H2+H3) ---")
        print(f"  email_inferred (written):             {result['n_email_inferred']}")
        print(
            f"  email_inferred_blocked_domain:        {result['n_email_inferred_blocked_domain']}"
        )
        print(f"  email_inferred_no_website:            {result['n_email_inferred_no_website']}")
        print()
        print(f"  --- Risk-Score-Inference (H4+H5) ---")
        print(f"  risk_score_inferred:                  {result['n_risk_score_inferred']}")
        print(
            f"  risk_score_inferred H4 (liquidity):   {result['n_risk_score_inferred_h4_liquidity']}"
        )
        print(
            f"  risk_score_inferred H5 (no-news):     {result['n_risk_score_inferred_h5_no_news']}"
        )
        print(
            f"  risk_score blocked by insolvenz:      {result['n_risk_score_inferred_blocked_insolvenz']}"
        )
        if result.get("n_written", 0) > 0:
            print()
            print(f"  Written to target:                    {result['n_written']}")
        if result.get("src_sha256_pre"):
            print()
            print(f"  src_sha256_pre:                       {result['src_sha256_pre'][:16]}")
            print(
                f"  target_sha256_post:                   {result.get('target_sha256_post', 'n/a')[:16]}"
            )
        print()
        print(f"  Domain distribution (top 20):")
        for k, v in list(result["domain_distribution"].items())[:20]:
            print(f"    - {k:30} {v}")
        print()
        print(f"Output-JSON: {args.out}")

    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    raise SystemExit(main())
