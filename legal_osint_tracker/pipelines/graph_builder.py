import logging
from typing import List, Optional

from legal_osint_tracker.models.company_key import company_register_key
from legal_osint_tracker.models.entities import (
    CompanyRecord,
    LiquidityScore,
    MAListingRecord,
    PressArticle,
    PropertyMatch,
)
from legal_osint_tracker.crawlers.dub_crawler import listing_id as ma_listing_id
from legal_osint_tracker.models.kuzu_connector import KuzuConnector

logger = logging.getLogger(__name__)

# Nur statisch erlaubte Beziehungstypen (Cypher-Injection vermeiden)
VALID_RELATIONS = frozenset({"IST_TOCHTER_VON"})


def _merge_company_cypher() -> str:
    """MERGE Company nach register_nr (bereits finaler Schlüssel in $nr)."""
    return """
        MERGE (c:Company {register_nr: $nr})
        SET c.firmenname = $name,
            c.sitz = $sitz,
            c.rechtsform = $form,
            c.status = $status,
            c.letzte_eintragung = $datum,
            c.quelle_url = $quelle_url,
            c.bilanzsumme_eur = $bilanzsumme_eur,
            c.eigenkapital_eur = $eigenkapital_eur,
            c.umsatz_eur = $umsatz_eur,
            c.gewinn_verlust_eur = $gewinn_verlust_eur,
            c.geschaeftsjahr = $geschaeftsjahr,
            c.veroeffentlichungsdatum = $veroeffentlichungsdatum,
            c.geschaeftsfuehrer = $geschaeftsfuehrer
        """


def company_merge_params(record: CompanyRecord) -> dict:
    """register_nr primär, sonst Hash aus firmenname + sitz."""
    nr = company_register_key(record.register_nr, record.firmenname, record.sitz)
    return {
        "nr": nr,
        "name": record.firmenname,
        "sitz": record.sitz,
        "form": record.rechtsform,
        "status": record.status,
        "datum": str(record.letzte_eintragung_datum or ""),
        "quelle_url": (record.quelle_url or "")[:2000],
        "bilanzsumme_eur": record.bilanzsumme_eur,
        "eigenkapital_eur": record.eigenkapital_eur,
        "umsatz_eur": record.umsatz_eur,
        "gewinn_verlust_eur": record.gewinn_verlust_eur,
        "geschaeftsjahr": (record.geschaeftsjahr or ""),
        "veroeffentlichungsdatum": str(record.veroeffentlichungsdatum or ""),
        "geschaeftsfuehrer": (record.geschaeftsfuehrer or "")[:200],
    }


def company_merge_params_from_names(register_nr: Optional[str], firmenname: str, sitz: str = "") -> dict:
    """Für Presse-/Matcher-Pfade ohne vollständiges CompanyRecord."""
    nr = company_register_key(register_nr, firmenname, sitz)
    return {"nr": nr, "name": firmenname.strip(), "sitz": (sitz or "").strip() or "unbekannt"}


class GraphBuilder:
    def __init__(self, connector: KuzuConnector):
        self.db = connector

    def upsert_company(self, record: CompanyRecord) -> None:
        query = _merge_company_cypher()
        self.db.run(query, company_merge_params(record))

    def upsert_liquidity_score(self, score: LiquidityScore) -> None:
        # Kùzu: Self-Edges Company→Company sind unzuverlässig; Liquidität nur als Property.
        query = """
        MERGE (c:Company {register_nr: $nr})
        SET c.liquiditaet_score = $score
        """
        params = {
            "nr": score.firmen_id,
            "score": float(score.score),
        }
        self.db.run(query, params)

    def upsert_press_signal(self, article: PressArticle) -> None:
        candidates = []
        for co_name in article.firmen_kandidaten:
            if not co_name or not str(co_name).strip():
                continue
            name = str(co_name).strip()
            p = company_merge_params_from_names(None, name, "")
            candidates.append({"register_nr": p["nr"], "firmenname": p["name"]})

        q_art = """
        MERGE (a:Article {url: $url})
        SET a.titel = $titel,
            a.quelle = $quelle,
            a.datum = $datum,
            a.exit_signal_score = $score
        """
        self.db.run(
            q_art,
            {
                "url": article.url,
                "titel": article.titel,
                "quelle": article.quelle,
                "datum": str(article.publikationsdatum),
                "score": article.exit_signal_score,
            },
        )

        if not candidates:
            return

        q_links = """
        MATCH (a:Article {url: $url})
        UNWIND $candidates AS cand
        MERGE (c:Company {register_nr: cand.register_nr})
        SET c.firmenname = coalesce(c.firmenname, cand.firmenname)
        MERGE (c)-[r:ERWAEHNT_IN]->(a)
        SET r.exit_signal_score = $score
        """
        self.db.run(
            q_links,
            {
                "url": article.url,
                "candidates": candidates,
                "score": article.exit_signal_score,
            },
        )

    def upsert_property_match(self, match: PropertyMatch) -> None:
        p = company_merge_params_from_names(None, match.firmenname, match.lage)
        query = """
        MERGE (c:Company {register_nr: $nr})
        SET c.firmenname = coalesce(c.firmenname, $name)
        MERGE (b:Bezirk {name: $lage})
        MERGE (c)-[r:BAUT_IN]->(b)
        SET r.match_score = $score,
            r.adresse = $adresse,
            r.datum = $datum
        """
        params = {
            "nr": p["nr"],
            "name": match.firmenname,
            "lage": match.lage,
            "score": match.match_score,
            "adresse": match.adresse_geschaeftssitz,
            "datum": str(match.datum),
        }
        self.db.run(query, params)

    def link_holding_structure(
        self,
        subsidiary_nr: str,
        holding_nr: str,
        relation_type: str = "IST_TOCHTER_VON",
    ) -> None:
        if relation_type not in VALID_RELATIONS:
            raise ValueError(f"relation_type must be one of {sorted(VALID_RELATIONS)}")
        query = """
        MERGE (sub:Company {register_nr: $sub_nr})
        MERGE (hold:Holding {register_nr: $hold_nr})
        MERGE (sub)-[:IST_TOCHTER_VON]->(hold)
        """
        self.db.run(query, {"sub_nr": subsidiary_nr, "hold_nr": holding_nr})

    def upsert_ma_listing(self, rec: MAListingRecord) -> None:
        """Schreibt ein M&A-Listing (DUB / nexxt-change) in den Graph."""
        lid = ma_listing_id(rec)
        q = """
        MERGE (m:MAListing {listing_id: $lid})
        SET m.titel = $titel,
            m.branche = $branche,
            m.standort = $standort,
            m.kaufpreis_min = $kmin,
            m.kaufpreis_max = $kmax,
            m.umsatz = $umsatz,
            m.mitarbeiter = $mita,
            m.listing_typ = $ltyp,
            m.quelle_url = $url,
            m.erfasst_am = $eam
        """
        self.db.run(
            q,
            {
                "lid": lid,
                "titel": rec.titel[:300],
                "branche": rec.branche or "",
                "standort": rec.standort or "",
                "kmin": rec.kaufpreis_min,
                "kmax": rec.kaufpreis_max,
                "umsatz": rec.umsatz,
                "mita": int(rec.mitarbeiter) if rec.mitarbeiter is not None else 0,
                "ltyp": rec.listing_typ,
                "url": rec.quelle_url[:2000],
                "eam": rec.erfasst_am.isoformat(),
            },
        )

    def link_anon_person(self, company_nr: str, hash_id: str) -> None:
        """
        GDPR Enforcement: Only creates person if linked to company.
        No attributes but hash_id.
        """
        if not company_nr:
            raise ValueError("AnonPerson must be linked to a Company (company_nr required).")

        query = """
        MATCH (c:Company {register_nr: $nr})
        MERGE (p:AnonPerson {hash_id: $pid})
        MERGE (c)-[:HAT_FUNKTIONAER_HASH]->(p)
        """
        self.db.run(query, {"nr": company_nr, "pid": hash_id})

    def find_multi_exit_holdings(self, min_subsidiaries: int = 2) -> List[dict]:
        query = """
        MATCH (h:Holding)<-[:IST_TOCHTER_VON]-(c:Company)
        WHERE coalesce(c.liquiditaet_score, 0) >= 0.5
        WITH h, collect(c.firmenname) AS tnames, count(*) AS count
        WHERE count >= $min_subsidiaries
        RETURN h.firmenname AS holding_name,
               h.register_nr AS holding_nr,
               count,
               tnames AS tochtergesellschaften
        ORDER BY count DESC
        """
        return self.db.run(query, {"min_subsidiaries": min_subsidiaries})
