#!/usr/bin/env python3
"""
FastAPI Backend — /api/leads + /api/graph Endpunkte.
Start: uvicorn scripts.api_server:app --port 8000
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB = PROJECT_ROOT / "buyer_leads.db"

try:
    from fastapi import FastAPI, Query
    from fastapi.middleware.cors import CORSMiddleware
except ImportError:
    print("fastapi not installed. pip install fastapi uvicorn")
    sys.exit(1)

app = FastAPI(title="HNI Palantir API")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


def _query_leads(tier: str = "", limit: int = 50) -> list[dict[str, Any]]:
    conn = sqlite3.connect(str(DB))
    conn.row_factory = sqlite3.Row
    sql = "SELECT * FROM buyer_leads WHERE 1=1"
    params: list = []
    if tier:
        sql += " AND olf_tier = ?"
        params.append(tier.upper())
    sql += " ORDER BY zuletzt_aktualisiert DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _query_graph(register_nr: str = "") -> dict[str, Any]:
    conn = sqlite3.connect(str(DB))
    conn.row_factory = sqlite3.Row
    if register_nr:
        company = conn.execute(
            "SELECT * FROM buyer_leads WHERE register_nr = ?", (register_nr,)
        ).fetchone()
        connected = conn.execute(
            "SELECT firmenname, register_nr, geschaeftsfuehrer FROM buyer_leads "
            "WHERE geschaeftsfuehrer LIKE (SELECT '%'||geschaeftsfuehrer||'%' FROM buyer_leads WHERE register_nr = ? LIMIT 1) "
            "AND register_nr != ? LIMIT 10",
            (register_nr, register_nr),
        ).fetchall()
        ubo_rows = []
        try:
            ubo_rows = conn.execute(
                "SELECT * FROM ubo WHERE register_nr = ?", (register_nr,)
            ).fetchall()
        except sqlite3.OperationalError:
            pass
        conn.close()
        return {
            "company": dict(company) if company else {},
            "connected": [dict(r) for r in connected],
            "ubos": [dict(r) for r in ubo_rows],
        }
    conn.close()
    return {"nodes": [], "edges": []}


@app.get("/api/leads")
def get_leads(tier: str = Query(""), limit: int = Query(50)):
    return _query_leads(tier, limit)


@app.get("/api/graph")
def get_graph(register_nr: str = Query("")):
    return _query_graph(register_nr)


@app.get("/api/health")
def health():
    return {"status": "ok", "db": str(DB), "db_exists": DB.exists()}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
