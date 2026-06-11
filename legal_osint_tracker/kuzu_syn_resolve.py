"""
Offline-Auflösung von SYN-* Company-Knoten gegen echte Handelsregister-Nummern (Kùzu).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

from legal_osint_tracker.models.kuzu_connector import KuzuConnector, resolve_kuzu_database_path

logger = logging.getLogger(__name__)


def _norm_key(name: str, sitz: str) -> str:
    return f"{(name or '').strip().lower()}|{(sitz or '').strip().lower()}"


def _list_companies(db: KuzuConnector) -> list[dict[str, Any]]:
    return db.run(
        """
        MATCH (c:Company)
        RETURN c.register_nr AS register_nr, c.firmenname AS firmenname, c.sitz AS sitz
        """
    )


def _best_canonical_match(
    syn_row: dict[str, Any], candidates: list[dict[str, Any]], *, min_score: int = 90
) -> str | None:
    syn_key = _norm_key(str(syn_row.get("firmenname") or ""), str(syn_row.get("sitz") or ""))
    best_nr: str | None = None
    best_sc = -1
    for row in candidates:
        nr = str(row.get("register_nr") or "")
        if nr.startswith("SYN-"):
            continue
        cand_key = _norm_key(str(row.get("firmenname") or ""), str(row.get("sitz") or ""))
        sc = int(fuzz.ratio(syn_key, cand_key))
        if sc >= min_score and sc > best_sc:
            best_sc = sc
            best_nr = nr
    return best_nr


def _move_erwaehnt_in(db: KuzuConnector, syn_nr: str, can_nr: str) -> None:
    rows = db.run(
        """
        MATCH (s:Company {register_nr: $syn})-[r:ERWAEHNT_IN]->(a:Article)
        RETURN a.url AS url, r.exit_signal_score AS sc
        """,
        {"syn": syn_nr},
    )
    for row in rows:
        db.execute_write(
            """
            MATCH (s:Company {register_nr: $syn})-[r:ERWAEHNT_IN]->(a:Article {url: $url})
            DELETE r
            """,
            {"syn": syn_nr, "url": row["url"]},
        )
        db.execute_write(
            """
            MATCH (c:Company {register_nr: $can}), (a:Article {url: $url})
            MERGE (c)-[r2:ERWAEHNT_IN]->(a)
            SET r2.exit_signal_score = $sc
            """,
            {"can": can_nr, "url": row["url"], "sc": row["sc"]},
        )


def _move_baut_in(db: KuzuConnector, syn_nr: str, can_nr: str) -> None:
    rows = db.run(
        """
        MATCH (s:Company {register_nr: $syn})-[r:BAUT_IN]->(b:Bezirk)
        RETURN b.name AS bname, r.match_score AS ms, r.adresse AS ad, r.datum AS dt
        """,
        {"syn": syn_nr},
    )
    for row in rows:
        db.execute_write(
            """
            MATCH (s:Company {register_nr: $syn})-[r:BAUT_IN]->(b:Bezirk {name: $bname})
            DELETE r
            """,
            {"syn": syn_nr, "bname": row["bname"]},
        )
        db.execute_write(
            """
            MATCH (c:Company {register_nr: $can}), (b:Bezirk {name: $bname})
            MERGE (c)-[r2:BAUT_IN]->(b)
            SET r2.match_score = $ms, r2.adresse = $ad, r2.datum = $dt
            """,
            {
                "can": can_nr,
                "bname": row["bname"],
                "ms": row["ms"],
                "ad": row["ad"],
                "dt": row["dt"],
            },
        )


def _move_ist_tochter(db: KuzuConnector, syn_nr: str, can_nr: str) -> None:
    rows = db.run(
        """
        MATCH (s:Company {register_nr: $syn})-[r:IST_TOCHTER_VON]->(h:Holding)
        RETURN h.register_nr AS hnr
        """,
        {"syn": syn_nr},
    )
    for row in rows:
        db.execute_write(
            """
            MATCH (s:Company {register_nr: $syn})-[r:IST_TOCHTER_VON]->(h:Holding {register_nr: $hnr})
            DELETE r
            """,
            {"syn": syn_nr, "hnr": row["hnr"]},
        )
        db.execute_write(
            """
            MATCH (c:Company {register_nr: $can}), (h:Holding {register_nr: $hnr})
            MERGE (c)-[:IST_TOCHTER_VON]->(h)
            """,
            {"can": can_nr, "hnr": row["hnr"]},
        )


def _move_hat_funk(db: KuzuConnector, syn_nr: str, can_nr: str) -> None:
    rows = db.run(
        """
        MATCH (s:Company {register_nr: $syn})-[r:HAT_FUNKTIONAER_HASH]->(p:AnonPerson)
        RETURN p.hash_id AS hid
        """,
        {"syn": syn_nr},
    )
    for row in rows:
        db.execute_write(
            """
            MATCH (s:Company {register_nr: $syn})-[r:HAT_FUNKTIONAER_HASH]->(p:AnonPerson {hash_id: $hid})
            DELETE r
            """,
            {"syn": syn_nr, "hid": row["hid"]},
        )
        db.execute_write(
            """
            MATCH (c:Company {register_nr: $can}), (p:AnonPerson {hash_id: $hid})
            MERGE (c)-[:HAT_FUNKTIONAER_HASH]->(p)
            """,
            {"can": can_nr, "hid": row["hid"]},
        )


def _move_hat_profil(db: KuzuConnector, syn_nr: str, can_nr: str) -> None:
    rows = db.run(
        """
        MATCH (s:Company {register_nr: $syn})-[r:HAT_PROFIL]->(h:HNIProfile)
        RETURN h.profile_id AS pid
        """,
        {"syn": syn_nr},
    )
    for row in rows:
        db.execute_write(
            """
            MATCH (s:Company {register_nr: $syn})-[r:HAT_PROFIL]->(h:HNIProfile {profile_id: $pid})
            DELETE r
            """,
            {"syn": syn_nr, "pid": row["pid"]},
        )
        db.execute_write(
            """
            MATCH (c:Company {register_nr: $can}), (h:HNIProfile {profile_id: $pid})
            MERGE (c)-[:HAT_PROFIL]->(h)
            """,
            {"can": can_nr, "pid": row["pid"]},
        )


def _move_incoming_gf(db: KuzuConnector, syn_nr: str, can_nr: str) -> None:
    rows = db.run(
        """
        MATCH (p:Person)-[r:IST_GESCHAEFTSFUEHRER]->(s:Company {register_nr: $syn})
        RETURN p.id AS pid
        """,
        {"syn": syn_nr},
    )
    for row in rows:
        db.execute_write(
            """
            MATCH (p:Person {id: $pid})-[r:IST_GESCHAEFTSFUEHRER]->(s:Company {register_nr: $syn})
            DELETE r
            """,
            {"syn": syn_nr, "pid": row["pid"]},
        )
        db.execute_write(
            """
            MATCH (p:Person {id: $pid}), (c:Company {register_nr: $can})
            MERGE (p)-[:IST_GESCHAEFTSFUEHRER]->(c)
            """,
            {"pid": row["pid"], "can": can_nr},
        )


def _move_incoming_ges(db: KuzuConnector, syn_nr: str, can_nr: str) -> None:
    rows = db.run(
        """
        MATCH (p:Person)-[r:IST_GESELLSCHAFTER]->(s:Company {register_nr: $syn})
        RETURN p.id AS pid
        """,
        {"syn": syn_nr},
    )
    for row in rows:
        db.execute_write(
            """
            MATCH (p:Person {id: $pid})-[r:IST_GESELLSCHAFTER]->(s:Company {register_nr: $syn})
            DELETE r
            """,
            {"syn": syn_nr, "pid": row["pid"]},
        )
        db.execute_write(
            """
            MATCH (p:Person {id: $pid}), (c:Company {register_nr: $can})
            MERGE (p)-[:IST_GESELLSCHAFTER]->(c)
            """,
            {"pid": row["pid"], "can": can_nr},
        )


def _delete_syn_company(db: KuzuConnector, syn_nr: str) -> None:
    db.execute_write(
        """
        MATCH (s:Company {register_nr: $syn})
        DELETE s
        """,
        {"syn": syn_nr},
    )


def _relocate_syn_to_canonical(db: KuzuConnector, syn_nr: str, can_nr: str) -> None:
    _move_erwaehnt_in(db, syn_nr, can_nr)
    _move_baut_in(db, syn_nr, can_nr)
    _move_ist_tochter(db, syn_nr, can_nr)
    _move_hat_funk(db, syn_nr, can_nr)
    _move_hat_profil(db, syn_nr, can_nr)
    _move_incoming_gf(db, syn_nr, can_nr)
    _move_incoming_ges(db, syn_nr, can_nr)
    _delete_syn_company(db, syn_nr)


def _merge_company_minimal(
    db: KuzuConnector,
    *,
    register_nr: str,
    firmenname: str,
    sitz: str = "Berlin",
) -> None:
    db.execute_write(
        """
        MERGE (c:Company {register_nr: $nr})
        SET c.firmenname = $name,
            c.sitz = $sitz,
            c.rechtsform = $form,
            c.status = $status,
            c.letzte_eintragung = $datum,
            c.quelle_url = $quelle_url,
            c.registergericht = $registergericht,
            c.bilanzsumme_eur = $bilanzsumme_eur,
            c.eigenkapital_eur = $eigenkapital_eur,
            c.umsatz_eur = $umsatz_eur,
            c.gewinn_verlust_eur = $gewinn_verlust_eur,
            c.geschaeftsjahr = $geschaeftsjahr,
            c.veroeffentlichungsdatum = $veroeffentlichungsdatum,
            c.liquiditaet_score = $liquiditaet_score,
            c.geschaeftsfuehrer = $geschaeftsfuehrer
        """,
        {
            "nr": register_nr,
            "name": firmenname,
            "sitz": sitz,
            "form": "GmbH",
            "status": "aktiv",
            "datum": "",
            "quelle_url": "https://example.test/hr",
            "registergericht": "Berlin",
            "bilanzsumme_eur": 0.0,
            "eigenkapital_eur": 0.0,
            "umsatz_eur": 0.0,
            "gewinn_verlust_eur": 0.0,
            "geschaeftsjahr": "",
            "veroeffentlichungsdatum": "",
            "liquiditaet_score": 0.0,
            "geschaeftsfuehrer": "",
        },
    )


def resolve_syn_keys(
    database_path: str | Path, *, dry_run: bool = False, reset_graph: bool = False
) -> list[str]:
    """
    Löst SYN-Company-Knoten auf (rapidfuzz ratio name+sitz ≥ 90).
    Idempotent: erneuter Lauf ohne SYN-Knoten ist no-op.
    """
    path = resolve_kuzu_database_path(str(database_path))
    log_lines: list[str] = []
    if not path.is_file():
        msg = f"No Kùzu database at {path}; skip SYN resolution."
        logger.warning(msg)
        return [msg]

    parent = path.parent if path.suffix == ".kuzu" else path
    db_dir = str(parent)

    with KuzuConnector(db_dir, reset_graph=reset_graph) as db:
        all_rows = _list_companies(db)
        syn_rows = [r for r in all_rows if str(r.get("register_nr") or "").startswith("SYN-")]
        if not syn_rows:
            log_lines.append("No SYN- companies found.")
            return log_lines

        for syn_row in syn_rows:
            syn_nr = str(syn_row["register_nr"])
            can_nr = _best_canonical_match(syn_row, all_rows, min_score=90)
            if not can_nr:
                line = f"No match for {syn_nr}: {syn_row.get('firmenname')}"
                logger.info(line)
                log_lines.append(line)
                continue
            line = f"Resolved {syn_nr} → {can_nr}"
            if dry_run:
                log_lines.append(f"[dry-run] {line}")
                continue
            _relocate_syn_to_canonical(db, syn_nr, can_nr)
            logger.info(line)
            log_lines.append(line)
            all_rows = _list_companies(db)

    return log_lines
