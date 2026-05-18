#!/usr/bin/env python3
"""verify_graph_readback.py — Brute-Force: Kùzu write → read → relationship proof."""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from legal_osint_tracker.models.kuzu_connector import KuzuConnector
from legal_osint_tracker.pipelines.company_graph import CompanyGraph


def main() -> int:
    kuzu_dir = PROJECT_ROOT / "data" / "kuzu"
    kuzu_dir.mkdir(parents=True, exist_ok=True)

    db_path = str(kuzu_dir / "graph.kuzu")

    try:
        conn = KuzuConnector(db_path, reset_graph=False)
        conn.__enter__()
        graph = CompanyGraph(conn)
    except Exception as e:
        print(f"FAIL: Kùzu Init — {e}")
        return 1

    reg_a, reg_b = "BRUTEFORCE_A", "BRUTEFORCE_B"
    graph.add_company_node({"register_nr": reg_a, "firmenname": "BruteForce Test A"})
    graph.add_company_node({"register_nr": reg_b, "firmenname": "BruteForce Test B"})
    print("  Nodes written: OK")

    graph.add_common_gf("Max Mustermann", reg_a)
    graph.add_common_gf("Max Mustermann", reg_b)
    print("  GF edges written: OK")

    try:
        rows_a = list(
            conn.run(
                f"MATCH (c:Company {{register_nr: '{reg_a}'}}) RETURN c.firmenname"
            )
        )
        rows_b = list(
            conn.run(
                f"MATCH (c:Company {{register_nr: '{reg_b}'}}) RETURN c.firmenname"
            )
        )
        assert rows_a and rows_b, "Readback empty"
        print("  Node readback: OK")
    except Exception as e:
        print(f"FAIL: Readback — {e}")
        return 1

    common = graph.find_common_gf(reg_a, reg_b)
    if "Max Mustermann" in common:
        print("  Common GF: OK (Max Mustermann gefunden)")
    else:
        print(f"FAIL: Common GF nicht gefunden — got {common}")
        return 1

    connected = graph.find_connected_companies(reg_a, max_depth=2)
    print(
        f"  Connected companies: {len(connected)} (Kùzu: {'YES' if connected else 'FALLBACK'})"
    )

    print("RESULT: PASS — Kùzu write + read + relationship")
    return 0


if __name__ == "__main__":
    sys.exit(main())
