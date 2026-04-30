import csv
import logging
from typing import List, Tuple

from legal_osint_tracker.models.entities import CompanyRecord

logger = logging.getLogger(__name__)


def export_nodes_csv(companies: List[CompanyRecord], path: str) -> None:
    """
    Exports company nodes for Graph-DB-Bulk-Import (z. B. Kùzu/CSV).
    Header: :ID, firmenname, register_nr, :LABEL
    """
    try:
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([":ID", "firmenname", "register_nr", ":LABEL"])
            for co in companies:
                writer.writerow([co.register_nr, co.firmenname, co.register_nr, "Company"])
        logger.info("Nodes exported successfully to %s", path)
    except Exception as e:
        logger.error("Failed to export nodes: %s", e)


def export_edges_csv(relations: List[Tuple[str, str, str]], path: str) -> None:
    """
    Exports weighted edges for Graph-DB-Bulk-Import.
    Header: :START_ID, :END_ID, :TYPE
    """
    try:
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([":START_ID", ":END_ID", ":TYPE"])
            for start, end, rel_type in relations:
                writer.writerow([start, end, rel_type])
        logger.info("Edges exported successfully to %s", path)
    except Exception as e:
        logger.error("Failed to export edges: %s", e)
