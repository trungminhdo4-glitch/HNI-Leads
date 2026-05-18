#!/usr/bin/env python3
"""
export_maltego.py — Erzeugt Maltego-kompatible CSV aus SQLite + Kùzu.
Node-Types: Company, Person, UBO. Edge-Types: GF, GESELLSCHAFTER, UBO, VERBUNDEN.
"""

import csv
import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB = PROJECT_ROOT / "buyer_leads.db"
KUZU_DIR = PROJECT_ROOT / "data" / "kuzu"


def main() -> int:
    if not DB.exists():
        print("FAIL: buyer_leads.db not found")
        return 1

    out_path = (
        Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT_ROOT / "hni_graph.csv"
    )
    nodes: dict[str, tuple[str, str]] = {}  # key -> (label, type)
    edges: list[tuple[str, str, str]] = []  # source, target, edge_type

    conn = sqlite3.connect(str(DB))

    # ---- Nodes: Companies + Natural Persons from buyer_leads ----
    for row in conn.execute(
        "SELECT register_nr, firmenname, is_natural_person, asset_holding_company "
        "FROM buyer_leads WHERE register_nr IS NOT NULL AND register_nr != ''"
    ).fetchall():
        reg, name, is_nat, is_asset = row
        node_type = "Person" if is_nat else "Company"
        label = f"{name} ({reg})"[:80]
        nodes[f"company:{reg}"] = (label, node_type)
        if is_asset:
            nodes[f"company:{reg}"] = (f"{label} [AssetHolding]", "Company")

    # ---- Nodes: UBO persons ----
    try:
        for row in conn.execute(
            "SELECT id, ubo_name, register_nr FROM ubo WHERE ubo_name != ''"
        ).fetchall():
            uid, name, reg = row
            key = f"ubo:{uid}"
            nodes[key] = (name, "Person")
            if reg:
                edges.append((key, f"company:{reg}", "UBO_VON"))
    except sqlite3.OperationalError:
        pass  # ubo table may not exist yet

    # ---- Edges: Geschaeftsfuehrer relationships ----
    for row in conn.execute(
        "SELECT register_nr, geschaeftsfuehrer FROM buyer_leads "
        "WHERE geschaeftsfuehrer IS NOT NULL AND geschaeftsfuehrer != ''"
    ).fetchall():
        reg, gf_raw = row
        # Extract individual GF names
        import re

        names = re.split(r"[;,]\s*", str(gf_raw))
        for name in names:
            name = name.strip()
            if not name or len(name) < 3:
                continue
            person_key = f"person:{name}"
            if person_key not in nodes:
                nodes[person_key] = (name, "Person")
            edges.append((person_key, f"company:{reg}", "IST_GESCHAEFTSFUEHRER"))

    # ---- Edges: Connected companies via shared GF (SQLite fallback) ----
    seen_edges: set[tuple[str, str, str]] = set(edges)

    # ---- Kùzu layer (if available) ----
    kuzu_graph = KUZU_DIR / "graph.kuzu"
    if kuzu_graph.exists():
        try:
            sys.path.insert(0, str(PROJECT_ROOT))
            from legal_osint_tracker.models.kuzu_connector import KuzuConnector
            from legal_osint_tracker.pipelines.company_graph import CompanyGraph

            kconn = KuzuConnector(str(kuzu_graph), reset_graph=False)
            kconn.__enter__()
            kgraph = CompanyGraph(kconn)
            for reg_key in list(nodes.keys()):
                if not reg_key.startswith("company:"):
                    continue
                reg = reg_key.split(":", 1)[1]
                connected = kgraph.find_connected_companies(reg, max_depth=1)
                for c in connected:
                    target = f"company:{c.get('register_nr', '')}"
                    edge = (reg_key, target, "VERBUNDEN")
                    if target in nodes and edge not in seen_edges:
                        seen_edges.add(edge)
                        edges.append(edge)
            kconn.__exit__(None, None, None)
        except Exception:
            pass  # Kùzu optional

    conn.close()

    # ---- Write CSV ----
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if nodes:
            writer.writerow(["Type", "Label", "NodeID"])
            for key, (label, ntype) in sorted(nodes.items()):
                writer.writerow([ntype, label, key])
        if edges:
            writer.writerow([])
            writer.writerow(["Source", "Target", "EdgeType"])
            for src, tgt, etype in sorted(edges, key=lambda e: e[2]):
                writer.writerow(
                    [
                        nodes.get(src, (src, ""))[0],
                        nodes.get(tgt, (tgt, ""))[0],
                        etype,
                    ]
                )

    print(f"Maltego export written: {out_path}")
    print(f"  Nodes: {len(nodes)}")
    print(f"  Edges: {len(edges)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
