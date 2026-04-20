import csv
import logging
from typing import List, Tuple
from models.entities import CompanyRecord
import os
import sys

# Ensure relative imports work
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

logger = logging.getLogger(__name__)

def export_nodes_csv(companies: List[CompanyRecord], path: str) -> None:
    """
    Exports company nodes for Neo4j bulk import.
    Header: :ID, firmenname, register_nr, :LABEL
    """
    try:
        with open(path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow([':ID', 'firmenname', 'register_nr', ':LABEL'])
            for co in companies:
                writer.writerow([co.register_nr, co.firmenname, co.register_nr, 'Company'])
        logger.info(f"Nodes exported successfully to {path}")
    except Exception as e:
        logger.error(f"Failed to export nodes: {e}")

def export_edges_csv(relations: List[Tuple[str, str, str]], path: str) -> None:
    """
    Exports weighted edges for Neo4j bulk import.
    Header: :START_ID, :END_ID, :TYPE
    """
    try:
        with open(path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow([':START_ID', ':END_ID', ':TYPE'])
            for start, end, rel_type in relations:
                writer.writerow([start, end, rel_type])
        logger.info(f"Edges exported successfully to {path}")
    except Exception as e:
        logger.error(f"Failed to export edges: {e}")
