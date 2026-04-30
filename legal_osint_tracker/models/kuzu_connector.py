# Kùzu: eingebettete Graph-DB (lokale Datei). Einfachste Lösung: kein separater Dienst, kein Bolt.
from __future__ import annotations

import hashlib
import json
import logging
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


def migrate_schema_if_legacy(database_file: Path) -> None:
    """
    Entfernt eine lokale Kùzu-Datei mit veraltetem Schema (v. a. HAT_GESCHAEFTSFUEHRER),
    damit setup_schema() ein sauberes IST_GESCHAEFTSFUEHRER / IST_GESELLSCHAFTER-Schema anlegt.
    """
    if not database_file.is_file():
        return
    db = kuzu.Database(str(database_file))
    conn = kuzu.Connection(db)
    try:
        legacy = _connection_has_legacy_geschaeftsfuehrer_rel(conn) or _connection_has_incompatible_company_schema(conn)
    finally:
        conn.close()
        del conn, db
    if not legacy:
        return
    logger.warning(
        "Kùzu-Schema veraltet (HAT_GESCHAEFTSFUEHRER). Datei %s wird gelöscht und "
        "beim nächsten Zugriff neu angelegt — siehe README (Breaking Change).",
        database_file,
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
]


class KuzuConnector:
    def __init__(self, db_path: str):
        self._configured = db_path
        self._path = resolve_kuzu_database_path(db_path)
        self._db: Optional[kuzu.Database] = None
        self._conn: Optional[kuzu.Connection] = None
        self._auto_schema: bool = True

    @property
    def database_path(self) -> Path:
        return self._path

    def __enter__(self) -> "KuzuConnector":
        migrate_schema_if_legacy(self._path)
        self._db = kuzu.Database(str(self._path))
        self._conn = kuzu.Connection(self._db)
        if self._auto_schema:
            self.setup_schema()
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
