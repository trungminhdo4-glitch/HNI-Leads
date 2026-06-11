# Kùzu: eingebettete Graph-DB (lokale Datei). Einfachste Lösung: kein separater Dienst, kein Bolt.
# Cypher: Kùzu unterstützt kein Neo4j-``type(r)`` für Kantenvariablen — Relationstypen sind feste Tabellen
# (siehe _REL_DDL); Aggregation pro Typ erfolgt über getrennte MATCH()-[:REL]->()-Abfragen.
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, List, Optional, Union

import kuzu

if TYPE_CHECKING:
    from legal_osint_tracker.models.hni_profile import HNIProfile

logger = logging.getLogger(__name__)

# Projekt-Root: legal_osint_berlin
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def resolve_kuzu_database_path(configured: str) -> Path:
    """
    Liefert einen echten Kùzu-Dateipfad. Reine Pfade ohne Suffix (z. B. ./data/kuzu)
    werden <dir>/graph.kuzu zugeordnet, da Kùzu ein Datei-DB-Pfad braucht.
    """
    raw = (configured or "").strip() or str(_PROJECT_ROOT / "data" / "kuzu")
    p = Path(raw)
    if not p.is_absolute():
        p = (_PROJECT_ROOT / raw).resolve()
    if p.suffix == "" and not p.is_file():
        p = p / "graph.kuzu"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _is_existing_schema_error(msg: str) -> bool:
    s = (msg or "").lower()
    return "already" in s or "exist" in s or "duplicate" in s


def _connection_has_legacy_geschaeftsfuehrer_rel(conn: kuzu.Connection) -> bool:
    """
    True, wenn noch die alte Kante Company→Person (HAT_GESCHAEFTSFUEHRER) existiert.
    Fehlt die Relationstabelle, liefert die Abfrage einen Binder-Fehler → False.
    """
    try:
        conn.execute(
            "MATCH (:Company)-[:HAT_GESCHAEFTSFUEHRER]->(:Person) RETURN 1 AS x LIMIT 1"
        )
        return True
    except Exception as e:
        msg = str(e).lower()
        if "table person does not exist" in msg:
            return False
        if "hat_geschaeftsfuehrer" in msg and any(
            s in msg for s in ("not exist", "does not exist", "unknown", "binder", "cannot find")
        ):
            return False
        if "hat_geschaeftsfuehrer" in msg:
            return False
        raise


def _connection_has_incompatible_company_schema(conn: kuzu.Connection) -> bool:
    """
    Erkennt alte Company-Schemata ohne aktuelle Finanzfelder oder ohne quelle_url.
    """
    try:
        conn.execute("MATCH (c:Company) RETURN c.bilanzsumme_eur AS b LIMIT 1")
        conn.execute("MATCH (c:Company) RETURN c.quelle_url AS q LIMIT 1")
        conn.execute("MATCH (c:Company) RETURN c.geschaeftsfuehrer AS gfn LIMIT 1")
        return False
    except Exception as e:
        msg = str(e).lower()
        if "table company does not exist" in msg:
            return False
        if "cannot find property bilanzsumme_eur" in msg:
            return True
        if "bilanzsumme_eur" in msg and "cannot find property" in msg:
            return True
        if "cannot find property quelle_url" in msg:
            return True
        if "quelle_url" in msg and "cannot find property" in msg:
            return True
        if "cannot find property geschaeftsfuehrer" in msg:
            return True
        if "geschaeftsfuehrer" in msg and "cannot find property" in msg:
            return True
        raise


class LegacySchemaDetected(Exception):
    """Graph-Datei nutzt ein veraltetes Schema; Löschen nur mit ``reset_graph=True`` / ``--reset-graph``."""

    pass


def migrate_schema_if_legacy(database_file: Path, *, reset_graph: bool = False) -> None:
    """
    Erkennt veraltetes Schema (HAT_GESCHAEFTSFUEHRER oder inkompatible Company-Properties).

    Ohne ``reset_graph=True``: klare WARNING + ``LegacySchemaDetected`` — **kein** automatisches Löschen.
    Mit ``reset_graph=True``: Datei wird entfernt, damit ``setup_schema()`` neu anlegen kann.
    """
    if not database_file.is_file():
        return
    db = kuzu.Database(str(database_file))
    conn = kuzu.Connection(db)
    try:
        legacy_gf = _connection_has_legacy_geschaeftsfuehrer_rel(conn)
        legacy_co = _connection_has_incompatible_company_schema(conn)
    finally:
        conn.close()
        del conn, db
    if not legacy_gf and not legacy_co:
        return
    issues: list[str] = []
    if legacy_gf:
        issues.append("legacy relationship HAT_GESCHAEFTSFUEHRER (Company→Person)")
    if legacy_co:
        issues.append(
            "Company node schema incompatible (missing bilanzsumme_eur, quelle_url, and/or geschaeftsfuehrer)"
        )
    detail = "; ".join(issues)
    if not reset_graph:
        logger.warning(
            "Kùzu legacy schema detected at %s: %s. Automatic deletion is disabled. "
            "Pass reset_graph=True to KuzuConnector, CLI --reset-graph, or set kuzu.reset_graph / "
            "KUZU_RESET_GRAPH=1, then retry.",
            database_file,
            detail,
        )
        raise LegacySchemaDetected(
            f"Legacy Kùzu schema at {database_file}: {detail}. "
            "Remove the file manually or re-open with reset_graph=True / --reset-graph."
        )
    logger.warning(
        "reset_graph=True: removing legacy Kùzu file %s (%s)",
        database_file,
        detail,
    )
    try:
        database_file.unlink()
    except OSError:
        logger.exception("Konnte veraltete Kùzu-Datei nicht löschen: %s", database_file)


_NODE_DDL: List[str] = [
    """CREATE NODE TABLE Company(
        register_nr STRING,
        firmenname STRING,
        sitz STRING,
        rechtsform STRING,
        status STRING,
        letzte_eintragung STRING,
        quelle_url STRING,
        registergericht STRING,
        bilanzsumme_eur DOUBLE,
        eigenkapital_eur DOUBLE,
        umsatz_eur DOUBLE,
        gewinn_verlust_eur DOUBLE,
        geschaeftsjahr STRING,
        veroeffentlichungsdatum STRING,
        liquiditaet_score DOUBLE,
        geschaeftsfuehrer STRING,
        olf_tier STRING,
        liquidity_score DOUBLE,
        ba_intent_score DOUBLE,
        PRIMARY KEY(register_nr)
    )""",
    """CREATE NODE TABLE Holding(
        register_nr STRING,
        firmenname STRING,
        PRIMARY KEY(register_nr)
    )""",
    """CREATE NODE TABLE Article(
        url STRING,
        titel STRING,
        quelle STRING,
        datum STRING,
        exit_signal_score DOUBLE,
        PRIMARY KEY(url)
    )""",
    """CREATE NODE TABLE AnonPerson(
        hash_id STRING,
        PRIMARY KEY(hash_id)
    )""",
    """CREATE NODE TABLE Person(
        id STRING,
        name STRING,
        geburtsdatum STRING,
        phone STRING,
        plz STRING,
        PRIMARY KEY(id)
    )""",
    """CREATE NODE TABLE Bezirk(
        name STRING,
        PRIMARY KEY(name)
    )""",
    """CREATE NODE TABLE MAListing(
        listing_id STRING,
        titel STRING,
        branche STRING,
        standort STRING,
        kaufpreis_min DOUBLE,
        kaufpreis_max DOUBLE,
        umsatz DOUBLE,
        mitarbeiter INT64,
        listing_typ STRING,
        quelle_url STRING,
        erfasst_am STRING,
        PRIMARY KEY(listing_id)
    )""",
    """CREATE NODE TABLE HNIProfile(
        profile_id STRING,
        entity_type STRING,
        name STRING,
        liquidity_score DOUBLE,
        luxury_score DOUBLE,
        confidence DOUBLE,
        insolvenz_flag BOOLEAN,
        has_ma_listing BOOLEAN,
        sources STRING,
        created_at STRING,
        PRIMARY KEY(profile_id)
    )""",
    """CREATE NODE TABLE UBOPerson(
        person_id STRING,
        name STRING,
        source_company STRING,
        source_url STRING,
        PRIMARY KEY(person_id)
    )""",
]

_REL_DDL: List[str] = [
    "CREATE REL TABLE ERWAEHNT_IN( FROM Company TO Article, exit_signal_score DOUBLE );",
    "CREATE REL TABLE BAUT_IN( FROM Company TO Bezirk, match_score DOUBLE, adresse STRING, datum STRING );",
    "CREATE REL TABLE IST_TOCHTER_VON( FROM Company TO Holding );",
    "CREATE REL TABLE HAT_FUNKTIONAER_HASH( FROM Company TO AnonPerson );",
    "CREATE REL TABLE IST_GESCHAEFTSFUEHRER( FROM Person TO Company );",
    "CREATE REL TABLE IST_GESELLSCHAFTER( FROM Person TO Company );",
    "CREATE REL TABLE HAT_KAUFINTERESSE( FROM Person TO MAListing, score DOUBLE );",
    "CREATE REL TABLE HAT_PROFIL( FROM Company TO HNIProfile );",
    "CREATE REL TABLE IST_EIGENTUEMER( FROM HNIProfile TO HNIProfile );",
    "CREATE REL TABLE IST_UBO_VON( FROM UBOPerson TO Company );",
]


class KuzuConnector:
    def __init__(self, db_path: str, *, reset_graph: bool = False):
        self._configured = db_path
        self._path = resolve_kuzu_database_path(db_path)
        self._reset_graph = bool(reset_graph)
        self._db: Optional[kuzu.Database] = None
        self._conn: Optional[kuzu.Connection] = None
        self._auto_schema: bool = True

    @property
    def database_path(self) -> Path:
        return self._path

    def __enter__(self) -> "KuzuConnector":
        migrate_schema_if_legacy(self._path, reset_graph=self._reset_graph)
        self._db = kuzu.Database(str(self._path))
        self._conn = kuzu.Connection(self._db)
        if self._auto_schema:
            self.setup_schema()
            self._ensure_company_lead_property_columns()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._conn is not None:
            self._conn.close()
        self._conn = None
        self._db = None

    def _execute(
        self, query: str, params: Optional[dict] = None
    ) -> Union[kuzu.query_result.QueryResult, list[kuzu.query_result.QueryResult]]:
        p = params or {}
        if self._conn is None:
            msg = "KuzuConnector: Context Manager (with) verwenden."
            raise RuntimeError(msg)
        return self._conn.execute(query, p)

    def _exec_safe(self, query: str) -> None:
        try:
            self._execute(query, {})
        except RuntimeError as e:
            if not _is_existing_schema_error(str(e)):
                raise

    def run(self, query: str, params: Optional[dict] = None) -> List[dict]:
        res = self._execute(query, params)
        parts = res if isinstance(res, list) else [res]
        out: List[dict] = []
        for r in parts:
            if r.get_num_tuples() == 0:
                continue
            r.rows_as_dict()
            out.extend(r.get_all())
        return out

    def execute_write(self, query: str, params: Optional[dict] = None) -> None:
        self._execute(query, params or {})

    def run_batch(self, query: str, batch: List[dict]) -> None:
        for row in batch:
            self._execute(query, row)

    def setup_schema(self) -> None:
        for sql in _NODE_DDL + _REL_DDL:
            self._exec_safe(sql)

    def _ensure_company_lead_property_columns(self) -> None:
        """
        Bestehende DBs: ALTER ADD für OLF-/Lead-Spiegel — ignoriert „Spalte existiert“.
        Neu angelegte Tabellen aus _NODE_DDL enthalten die Felder bereits.
        """
        for stmt in (
            "ALTER TABLE Company ADD olf_tier STRING",
            "ALTER TABLE Company ADD liquidity_score DOUBLE",
            "ALTER TABLE Company ADD ba_intent_score DOUBLE",
        ):
            try:
                self._execute(stmt, {})
            except RuntimeError as e:
                msg = str(e).lower()
                if _is_existing_schema_error(msg):
                    continue
                if "cannot add" in msg and "already" in msg:
                    continue
                if "duplicate" in msg:
                    continue
                if "already exists" in msg:
                    continue
                logger.debug("ALTER optional column skipped: %s (%s)", stmt, e)

    def sync_company_lead_columns_from_buyer_leads_sqlite(self, sqlite_path: Path) -> int:
        """
        Spiegelt ``buyer_leads`` (OLF/Liquidität/BA-Intent) auf ``Company``-Knoten mit gleichem ``register_nr``.

        Ohne passende SQLite-Zeilen oder ohne Company-Knoten bleiben die Graph-Felder leer — das ist erwartbar,
        wenn die Pipeline nur den Graph ohne v3-SQLite-Lauf füllt.
        """
        p = Path(sqlite_path)
        if not p.is_file():
            return 0
        n = 0
        with sqlite3.connect(p) as con:
            con.row_factory = sqlite3.Row
            cur = con.execute(
                """
                SELECT register_nr, liquidity_score, olf_tier, ba_intent_score
                FROM buyer_leads
                WHERE register_nr IS NOT NULL AND TRIM(register_nr) != ''
                """
            )
            rows = cur.fetchall()
        for row in rows:
            reg = str(row["register_nr"]).strip()
            if not reg:
                continue
            liq = row["liquidity_score"]
            liq_f = float(liq) if liq is not None else 0.0
            ba = row["ba_intent_score"]
            ba_f = float(ba) if ba is not None else 0.0
            tier = row["olf_tier"]
            tier_s = (str(tier).strip() if tier is not None else "") or ""
            self.execute_write(
                """
                MATCH (c:Company { register_nr: $register_nr })
                SET c.liquidity_score = $liquidity_score,
                    c.ba_intent_score = $ba_intent_score,
                    c.olf_tier = $olf_tier
                """,
                {
                    "register_nr": reg,
                    "liquidity_score": liq_f,
                    "ba_intent_score": ba_f,
                    "olf_tier": tier_s,
                },
            )
            n += 1
        return n

    def upsert_hni_profile(self, profile: "HNIProfile") -> None:
        """Schreibt/aktualisiert einen HNIProfile-Knoten; ``profile_id`` = SHA-256 des Schlüsselstrings."""
        from legal_osint_tracker.models.hni_profile import HNIProfile as HNIProfileType

        p: HNIProfileType = profile
        key = f"{p.entity_type}{p.name}{p.register_nr or ''}"
        profile_id = hashlib.sha256(key.encode("utf-8")).hexdigest()
        body = p.created_at.isoformat() if p.created_at else ""
        self.execute_write(
            """
            MERGE (h:HNIProfile { profile_id: $profile_id })
            SET h.entity_type = $entity_type,
                h.name = $name,
                h.liquidity_score = $liquidity_score,
                h.luxury_score = $luxury_score,
                h.confidence = $confidence,
                h.insolvenz_flag = $insolvenz_flag,
                h.has_ma_listing = $has_ma_listing,
                h.sources = $sources,
                h.created_at = $created_at
            """,
            {
                "profile_id": profile_id,
                "entity_type": p.entity_type,
                "name": p.name,
                "liquidity_score": float(p.liquidity_score),
                "luxury_score": float(p.luxury_score),
                "confidence": float(p.confidence),
                "insolvenz_flag": p.insolvenz_flag,
                "has_ma_listing": p.has_ma_listing,
                "sources": json.dumps(p.sources, ensure_ascii=True),
                "created_at": body,
            },
        )

    def upsert_ubo_person(
        self, name: str, source_company: str, source_url: str, company_register_nr: str
    ) -> None:
        """``person_id`` = SHA-256(name + source_company); Kante zu ``Company`` per ``register_nr``."""
        key = f"{name}{source_company}"
        person_id = hashlib.sha256(key.encode("utf-8")).hexdigest()
        self.execute_write(
            """
            MATCH (c:Company { register_nr: $register_nr })
            MERGE (u:UBOPerson { person_id: $person_id })
            SET u.name = $name,
                u.source_company = $source_company,
                u.source_url = $source_url
            MERGE (u)-[:IST_UBO_VON]->(c)
            """,
            {
                "register_nr": company_register_nr,
                "person_id": person_id,
                "name": name,
                "source_company": source_company,
                "source_url": source_url,
            },
        )
