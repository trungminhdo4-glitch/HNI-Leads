import logging
from typing import List, Optional
import os
import sys

# Ensure relative imports work
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from models.entities import CompanyRecord, LiquidityScore, PressArticle, PropertyMatch
from models.neo4j_connector import Neo4jConnector

logger = logging.getLogger(__name__)

class GraphBuilder:
    def __init__(self, connector: Neo4jConnector):
        self.db = connector

    def upsert_company(self, record: CompanyRecord) -> None:
        query = """
        MERGE (c:Company {register_nr: $nr})
        SET c.firmenname = $name,
            c.sitz = $sitz,
            c.rechtsform = $form,
            c.status = $status,
            c.letzte_eintragung = $datum
        """
        params = {
            "nr": record.register_nr,
            "name": record.firmenname,
            "sitz": record.sitz,
            "form": record.rechtsform,
            "status": record.status,
            "datum": str(record.letzte_eintragung_datum)
        }
        self.db.run(query, params)

    def upsert_liquidity_score(self, score: LiquidityScore) -> None:
        query = """
        MATCH (c:Company {register_nr: $nr})
        MERGE (c)-[r:HAT_LIQUIDITAETS_SCORE]->(c)
        SET r.score = $score,
            r.berechnet_am = $at,
            c.liquiditaet_score = $score
        """
        params = {
            "nr": score.firmen_id,
            "score": score.score,
            "at": str(score.berechnet_am)
        }
        self.db.run(query, params)

    def upsert_press_signal(self, article: PressArticle) -> None:
        # 1. Create Article Node
        q_art = """
        MERGE (a:Article {url: $url})
        SET a.titel = $titel,
            a.quelle = $quelle,
            a.datum = $datum,
            a.exit_signal_score = $score
        """
        self.db.run(q_art, {
            "url": article.url,
            "titel": article.titel,
            "quelle": article.quelle,
            "datum": str(article.publikationsdatum),
            "score": article.exit_signal_score
        })

        # 2. Link Companies mentioned
        for co_name in article.firmen_kandidaten:
            q_link = """
            MATCH (a:Article {url: $url})
            MERGE (c:Company {firmenname: $co_name})
            MERGE (c)-[r:ERWAEHNT_IN]->(a)
            SET r.exit_signal_score = $score
            """
            self.db.run(q_link, {
                "url": article.url,
                "co_name": co_name,
                "score": article.exit_signal_score
            })

    def upsert_property_match(self, match: PropertyMatch) -> None:
        # Link Company to Bezirk
        query = """
        MERGE (c:Company {firmenname: $co_name})
        MERGE (b:Bezirk {name: $lage})
        MERGE (c)-[r:BAUT_IN]->(b)
        SET r.match_score = $score,
            r.adresse = $adresse,
            r.datum = $datum
        """
        params = {
            "co_name": match.firmenname,
            "lage": match.lage,
            "score": match.match_score,
            "adresse": match.adresse_geschaeftssitz,
            "datum": str(match.datum)
        }
        self.db.run(query, params)

    def link_holding_structure(
        self, 
        subsidiary_nr: str, 
        holding_nr: str, 
        relation_type: str = "IST_TOCHTER_VON"
    ) -> None:
        query = f"""
        MERGE (sub:Company {{register_nr: $sub_nr}})
        MERGE (hold:Holding {{register_nr: $hold_nr}})
        MERGE (sub)-[:{relation_type}]->(hold)
        """
        self.db.run(query, {"sub_nr": subsidiary_nr, "hold_nr": holding_nr})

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
        WHERE c.liquiditaet_score >= 0.5
        WITH h, collect(c) AS subsidiaries, count(c) AS count
        WHERE count >= $min_subsidiaries
        RETURN h.firmenname AS holding_name, 
               h.register_nr AS holding_nr, 
               count,
               [s IN subsidiaries | s.firmenname] AS tochtergesellschaften
        ORDER BY count DESC
        """
        return self.db.run(query, {"min_subsidiaries": min_subsidiaries})
