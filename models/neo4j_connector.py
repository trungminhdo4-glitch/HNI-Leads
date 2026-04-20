from neo4j import GraphDatabase
import logging
from typing import List, Dict

logger = logging.getLogger(__name__)

class Neo4jConnector:
    def __init__(self, uri: str, user: str, password: str):
        self.uri = uri
        self.user = user
        self.password = password
        self.driver = None

    def __enter__(self) -> "Neo4jConnector":
        self.driver = GraphDatabase.driver(self.uri, auth=(self.user, self.password))
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.driver:
            self.driver.close()

    def run(self, query: str, params: dict = {}) -> List[dict]:
        with self.driver.session() as session:
            result = session.run(query, params)
            return [record.data() for record in result]

    def run_batch(self, query: str, batch: List[dict]) -> None:
        with self.driver.session() as session:
            session.execute_write(lambda tx: tx.run(query, {"batch": batch}))

    def setup_schema(self):
        """
        Initializes constraints and indexes for the Legal OSINT graph.
        """
        queries = [
            "CREATE CONSTRAINT IF NOT EXISTS FOR (c:Company) REQUIRE c.register_nr IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (h:Holding) REQUIRE h.register_nr IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (p:AnonPerson) REQUIRE p.hash_id IS UNIQUE",
            "CREATE INDEX IF NOT EXISTS FOR (c:Company) ON (c.sitz)",
            "CREATE INDEX IF NOT EXISTS FOR (a:Article) ON (a.url)"
        ]
        
        with self.driver.session() as session:
            for q in queries:
                try:
                    session.run(q)
                    logger.info(f"Schema query executed: {q}")
                except Exception as e:
                    logger.warning(f"Could not execute schema query {q}: {e}")
