"""
Company Graph — Echte Netzwerkanalyse auf Kùzu.
Baut Beziehungen zwischen Firmen und Personen aus Handelsregister + BA.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Optional

import kuzu

logger = logging.getLogger(__name__)

_GF_EXTRACTION_RE = re.compile(
    r"(?:Geschäftsführer|GF|Geschäftsführerin|Vorstand|Liquidator)\s*[:\-]?\s*"
    r"([A-ZÄÖÜ][a-zäöüß\-]+\s+[A-ZÄÖÜ][a-zäöüß\-]+(?:\s*,?\s*(?:und|,)\s*[A-ZÄÖÜ][a-zäöüß\-]+\s+[A-ZÄÖÜ][a-zäöüß\-]+)*)",
    re.IGNORECASE,
)


class CompanyGraph:
    """Kùzu-basierte Netzwerkanalyse für Firmenbeziehungen."""

    def __init__(self, connector) -> None:
        self._conn = connector
        self._cache: dict[str, list[dict]] = {}

    # ------------------------------------------------------------------
    # Relationship Building
    # ------------------------------------------------------------------

    def add_company_node(self, company: dict) -> None:
        """Legt Company-Knoten an (idempotent via MERGE)."""
        if not company.get("register_nr"):
            return
        self._conn.execute_write(
            """
            MERGE (c:Company { register_nr: $register_nr })
            SET c.firmenname = $firmenname,
                c.sitz = $sitz,
                c.rechtsform = $rechtsform,
                c.status = $status,
                c.quelle_url = $quelle_url,
                c.liquiditaet_score = $liquiditaet_score,
                c.geschaeftsfuehrer = $geschaeftsfuehrer
            """,
            {
                "register_nr": str(company["register_nr"]),
                "firmenname": str(company.get("firmenname", "")),
                "sitz": str(company.get("sitz", "")),
                "rechtsform": str(company.get("rechtsform", "")),
                "status": str(company.get("status", "aktiv")),
                "quelle_url": str(company.get("quelle_url", "")),
                "liquiditaet_score": float(company.get("liquidity_score", 0.0)),
                "geschaeftsfuehrer": str(company.get("geschaeftsfuehrer", "")),
            },
        )

    def add_common_gf(self, person_name: str, company_register_nr: str) -> None:
        """Verknüpft Person als Geschäftsführer mit Company."""
        if not person_name or not company_register_nr:
            return
        person_id = hashlib.sha256(person_name.encode()).hexdigest()[:32]
        self._conn.execute_write(
            """
            MERGE (p:Person { id: $person_id })
            SET p.name = $name
            MERGE (c:Company { register_nr: $register_nr })
            MERGE (p)-[:IST_GESCHAEFTSFUEHRER]->(c)
            """,
            {
                "person_id": person_id,
                "name": person_name.strip(),
                "register_nr": company_register_nr,
            },
        )

    def add_gesellschafter(self, person_name: str, company_register_nr: str) -> None:
        """Verknüpft Person als Gesellschafter mit Company."""
        if not person_name or not company_register_nr:
            return
        person_id = hashlib.sha256(person_name.encode()).hexdigest()[:32]
        self._conn.execute_write(
            """
            MERGE (p:Person { id: $person_id })
            SET p.name = $name
            MERGE (c:Company { register_nr: $register_nr })
            MERGE (p)-[:IST_GESELLSCHAFTER]->(c)
            """,
            {
                "person_id": person_id,
                "name": person_name.strip(),
                "register_nr": company_register_nr,
            },
        )

    # ------------------------------------------------------------------
    # Network Queries
    # ------------------------------------------------------------------

    def find_common_gf(self, company_a_reg: str, company_b_reg: str) -> list[str]:
        """
        Findet gemeinsame Geschäftsführer zwischen zwei Firmen.
        Gemeinsamer GF = starker HNI-Indikator (Multi-Firmen-Netzwerk).
        """
        try:
            rows = self._conn.run(
                """
                MATCH (p:Person)-[:IST_GESCHAEFTSFUEHRER]->(a:Company { register_nr: $reg_a })
                MATCH (p)-[:IST_GESCHAEFTSFUEHRER]->(b:Company { register_nr: $reg_b })
                RETURN p.name AS name
                """,
                {"reg_a": company_a_reg, "reg_b": company_b_reg},
            )
            return list({r["name"] for r in rows if r.get("name")})
        except Exception as exc:
            logger.debug("find_common_gf: %s", exc)
            return []

    def find_connected_companies(
        self, register_nr: str, max_depth: int = 2
    ) -> list[dict]:
        """
        Findet alle Firmen im Umkreis von max_depth Hops.
        Hops: GF→Firma, Gesellschafter→Firma.
        Returns [{"firmenname": str, "register_nr": str, "distance": int}, ...]
        """
        try:
            rows = self._conn.run(
                """
                MATCH (c:Company { register_nr: $rn })
                MATCH (p:Person)-[r]->(c)
                WHERE type(r) IN ['IST_GESCHAEFTSFUEHRER', 'IST_GESELLSCHAFTER']
                WITH p, c
                MATCH (p)-[r2]->(other:Company)
                WHERE type(r2) IN ['IST_GESCHAEFTSFUEHRER', 'IST_GESELLSCHAFTER']
                  AND other.register_nr <> c.register_nr
                RETURN DISTINCT
                    other.firmenname AS firmenname,
                    other.register_nr AS register_nr,
                    other.rechtsform AS rechtsform,
                    1 AS distance
                UNION ALL
                MATCH (c:Company { register_nr: $rn })
                MATCH (p1:Person)-[r1]->(c)
                WHERE type(r1) IN ['IST_GESCHAEFTSFUEHRER', 'IST_GESELLSCHAFTER']
                MATCH (p1)-[r2]->(mid:Company)
                WHERE mid.register_nr <> c.register_nr
                MATCH (p2:Person)-[r3]->(mid)
                WHERE p2.id <> p1.id
                MATCH (p2)-[r4]->(far:Company)
                WHERE far.register_nr <> c.register_nr
                  AND far.register_nr <> mid.register_nr
                RETURN DISTINCT
                    far.firmenname AS firmenname,
                    far.register_nr AS register_nr,
                    far.rechtsform AS rechtsform,
                    2 AS distance
                """,
                {"rn": register_nr},
            )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.debug("find_connected_companies (depth=%d): %s", max_depth, exc)
            return []

    def suggest_related_hnis(self, register_nr: str, depth: int = 2) -> list[dict]:
        """
        Vorschlag von HNIs im Netzwerk — alle Personen/Firmen im Umkreis.
        """
        connected = self.find_connected_companies(register_nr, max_depth=depth)
        gfs = self._get_managers_for_company(register_nr)
        results: list[dict] = []

        for c in connected:
            results.append(
                {
                    "type": "connected_company",
                    "name": c.get("firmenname", ""),
                    "register_nr": c.get("register_nr", ""),
                    "distance": c.get("distance", 1),
                    "rechtsform": c.get("rechtsform", ""),
                }
            )

        for gf in gfs:
            results.append(
                {
                    "type": "manager",
                    "name": gf,
                    "register_nr": register_nr,
                    "distance": 0,
                    "rechtsform": "person",
                }
            )

        return results

    def _get_managers_for_company(self, register_nr: str) -> list[str]:
        """Liste aller GF/Personen für eine Firma."""
        try:
            rows = self._conn.run(
                """
                MATCH (p:Person)-[r]->(c:Company { register_nr: $rn })
                WHERE type(r) IN ['IST_GESCHAEFTSFUEHRER', 'IST_GESELLSCHAFTER']
                RETURN DISTINCT p.name AS name
                """,
                {"rn": register_nr},
            )
            return [r["name"] for r in rows if r.get("name")]
        except Exception:
            return []

    def extract_and_add_gf(self, company: dict, text_blob: str | None = None) -> int:
        """
        Extrahiert GF-Namen aus Text und fügt sie dem Graph hinzu.
        Returns Anzahl neu erstellter Personen-Knoten.
        """
        count = 0
        register_nr = str(company.get("register_nr") or "")
        if not register_nr:
            return 0

        gf_text = str(company.get("geschaeftsfuehrer") or "")
        if text_blob:
            gf_text = f"{gf_text} {text_blob}"

        matches = _GF_EXTRACTION_RE.findall(gf_text)
        seen: set[str] = set()

        for m in matches:
            names = re.split(r"\s*(?:und|,)\s*", m.strip())
            for name in names:
                name = name.strip()
                if len(name) < 5 or len(name) > 80:
                    continue
                if name.lower() in seen:
                    continue
                seen.add(name.lower())
                try:
                    self.add_common_gf(name, register_nr)
                    count += 1
                except Exception:
                    logger.debug("GF-Add failed for %s", name)

        return count
