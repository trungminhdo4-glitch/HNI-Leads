import logging
import os
import sqlite3
from collections import defaultdict

import pandas as pd
import streamlit as st
import streamlit.components.v1 as html_component
from pyvis.network import Network

from legal_osint_tracker.config.config_loader import (
    get_buyer_leads_db_path,
    get_kuzu_reset_graph,
    get_settings,
    get_spreadsheet_id,
)
from legal_osint_tracker.logging_setup import ensure_project_file_logging
from legal_osint_tracker.config.proxy import load_proxy_config
from legal_osint_tracker.integrations.google_sheets import read_worksheet_records
from legal_osint_tracker.models.kuzu_connector import KuzuConnector
from legal_osint_tracker.pipelines.cross_reference import load_homeowner_leads
from legal_osint_tracker.pipelines.graph_builder import GraphBuilder
from legal_osint_tracker.pipelines.lead_sheet import (
    LEAD_COLUMNS,
    dashboard_sheet_sync,
    enrich_leads_recommendations,
)
from legal_osint_tracker.pipelines.main_pipeline import run_full_pipeline

logger = logging.getLogger(__name__)

ensure_project_file_logging()
st.set_page_config(page_title="Legal-OSINT-Tracker Berlin", layout="wide")

if "sheet_dashboard_sync" not in st.session_state:
    st.session_state["sheet_dashboard_sync"] = True
    st.session_state["neu_leads_count"] = 0
    try:
        st.session_state["neu_leads_count"] = dashboard_sheet_sync().neu_marked
    except Exception:
        logger.exception("Google-Sheet-Dashboard-Sync (Login/Neu-Markierung) fehlgeschlagen")


def _load_demo_data() -> list:
    """Lädt Demo-Fixtures wenn Kùzu leer/nicht erreichbar."""
    return [
        {
            "firmenname": "Demo Vermögensverwaltung GmbH",
            "register_nr": "HRB 123456 B",
            "liquiditaet_score": 0.87,
            "sitz": "Charlottenburg",
        },
        {
            "firmenname": "Berlin Capital GmbH",
            "register_nr": "HRB 789012 B",
            "liquiditaet_score": 0.65,
            "sitz": "Mitte",
        },
    ]


def load_companies():
    try:
        db_path = (get_settings().get("kuzu") or {}).get("db_path", "./data/kuzu")
        with KuzuConnector(db_path, reset_graph=get_kuzu_reset_graph()) as db:
            return db.run(
                """
                MATCH (c:Company)
                RETURN c.firmenname AS firmenname,
                       c.register_nr AS register_nr,
                       c.liquiditaet_score AS liquiditaet_score,
                       c.sitz AS sitz,
                       c.letzte_eintragung AS letzte_aktivitaet
                LIMIT 200
                """,
                {},
            )
    except Exception:
        logger.exception("Kùzu load_companies fehlgeschlagen")
        st.warning("Datenbank vorübergehend nicht erreichbar. Es werden Demo-Daten angezeigt.")
        return _load_demo_data()


def load_person_multi_company():
    """Personen mit mehr als einer verknüpften Firma (Kùzu, zwei Kantentypen getrennt abgefragt)."""
    try:
        db_path = (get_settings().get("kuzu") or {}).get("db_path", "./data/kuzu")
        with KuzuConnector(db_path, reset_graph=get_kuzu_reset_graph()) as db:
            q_gf = """
            MATCH (p:Person)-[:IST_GESCHAEFTSFUEHRER]->(c:Company)
            RETURN p.id AS id, p.name AS name, c.firmenname AS fname
            """
            q_ges = """
            MATCH (p:Person)-[:IST_GESELLSCHAFTER]->(c:Company)
            RETURN p.id AS id, p.name AS name, c.firmenname AS fname
            """
            acc: dict[str, dict] = defaultdict(lambda: {"name": "", "firmen": set()})
            for row in db.run(q_gf, {}) + db.run(q_ges, {}):
                pid = str(row.get("id") or "").strip()
                if not pid:
                    continue
                acc[pid]["name"] = str(row.get("name") or "").strip() or acc[pid]["name"]
                fn = (row.get("fname") or "").strip()
                if fn:
                    acc[pid]["firmen"].add(fn)
            out = []
            for pid, v in acc.items():
                if len(v["firmen"]) > 1:
                    out.append(
                        {
                            "id": pid,
                            "name": v["name"],
                            "anzahl_firmen": len(v["firmen"]),
                            "firmen": ", ".join(sorted(v["firmen"])),
                        }
                    )
            return sorted(out, key=lambda x: -x["anzahl_firmen"])
    except Exception:
        logger.exception("Personen-Netzwerk-Abfrage fehlgeschlagen")
        return []


def get_db_connection():
    try:
        db_path = (get_settings().get("kuzu") or {}).get("db_path", "./data/kuzu")
        return KuzuConnector(db_path, reset_graph=get_kuzu_reset_graph())
    except Exception:
        logger.exception("Kùzu-Konfiguration ungültig oder unvollständig")
        st.sidebar.error("Konfiguration konnte nicht geladen werden. Bitte Einstellungen prüfen.")
        return None


def render_network_graph(db):
    try:
        query = """
        MATCH (c:Company)-[r:IST_TOCHTER_VON]->(h:Holding)
        RETURN c.firmenname AS source_name,
               'Company' AS source_label,
               h.firmenname AS target_name,
               h.firmenname AS target_bezirk,
               'Holding' AS target_label,
               'IST_TOCHTER_VON' AS rel_type
        LIMIT 100
        UNION ALL
        MATCH (c:Company)-[r:BAUT_IN]->(b:Bezirk)
        RETURN c.firmenname AS source_name,
               'Company' AS source_label,
               b.name AS target_name,
               b.name AS target_bezirk,
               'Bezirk' AS target_label,
               'BAUT_IN' AS rel_type
        LIMIT 100
        """
        results = db.run(query, {})

        net = Network(
            height="600px",
            width="100%",
            bgcolor="#0e1117",
            font_color="white",
            heading="Network Graph",
        )

        for res in results:
            source = res["source_name"] or "Unknown"
            target = res["target_name"] or res["target_bezirk"] or "Unknown"

            color = "#1f77b4" if res["source_label"] == "Company" else "#ffd700"
            net.add_node(source, label=source, color=color)

            color = "#ffd700" if res["target_label"] == "Holding" else "#2ca02c"
            net.add_node(target, label=target, color=color)

            net.add_edge(source, target, title=res["rel_type"])

        path = os.path.join(os.getcwd(), "osint_graph.html")
        net.save_graph(path)

        with open(path, "r", encoding="utf-8") as f:
            html = f.read()

        html_component.html(html, height=620, scrolling=True)

    except Exception:
        logger.exception("Kùzu-Graph konnte nicht gerendert werden")
        st.warning("Der Netzwerk-Graph ist momentan nicht verfügbar.")


# Sidebar
st.sidebar.title("Legal OSINT Tracker")
st.sidebar.image("https://img.icons8.com/isometric/100/real-estate.png", width=80)

st.sidebar.subheader("Crawler & Pipeline")
if st.sidebar.button("Bundesanzeiger crawlen"):
    with st.sidebar:
        with st.spinner("Bundesanzeiger …"):
            try:
                r = run_full_pipeline({"sources": {"dub": {"enabled": False}}})
                st.session_state["neu_leads_count"] = r.neu_leads_marked
                if r.errors:
                    st.error("; ".join(r.errors))
                else:
                    st.success(
                        f"Fertig: {r.bundesanzeiger_companies} Firmen, "
                        f"{r.companies_upserted} im Graph, Scoring {r.liquidity_scored}."
                    )
            except Exception:
                logger.exception("Bundesanzeiger-Pipeline")
                st.error("Lauf fehlgeschlagen (Logs prüfen).")

if st.sidebar.button("DUB.de crawlen"):
    with st.sidebar:
        with st.spinner("DUB …"):
            try:
                r = run_full_pipeline({"sources": {"bundesanzeiger": {"enabled": False}}})
                st.session_state["neu_leads_count"] = r.neu_leads_marked
                if r.errors:
                    st.error("; ".join(r.errors))
                else:
                    st.success(
                        f"Fertig: {r.dub_listings} Listings, {r.listings_upserted} im Graph."
                    )
            except Exception:
                logger.exception("DUB-Pipeline")
                st.error("Lauf fehlgeschlagen (Logs prüfen).")

if st.sidebar.button("Vollständige Pipeline"):
    with st.sidebar:
        with st.spinner("Vollständige Pipeline …"):
            try:
                r = run_full_pipeline({})
                st.session_state["neu_leads_count"] = r.neu_leads_marked
                if r.errors:
                    st.warning("Mit Meldungen: " + "; ".join(r.errors))
                st.success(
                    f"BA {r.bundesanzeiger_companies} · DUB {r.dub_listings} · "
                    f"Scoring {r.liquidity_scored} · Personen-Blatt {r.person_leads_exported} Zeilen."
                )
            except Exception:
                logger.exception("Vollständige Pipeline")
                st.error("Lauf fehlgeschlagen (Logs prüfen).")

st.sidebar.markdown("---")
cr = get_settings().get("cross_reference") or {}
cr_path = str(cr.get("homeowner_db_path") or "").strip()
st.sidebar.subheader("Cross-Reference")
if cr_path:
    try:
        n_home = len(load_homeowner_leads(cr_path))
        st.sidebar.caption(
            f"Homeowner-DB: {n_home} Einträge · Fuzzy-Schwelle {cr.get('fuzzy_name_threshold', 85)}."
        )
    except Exception:
        st.sidebar.caption("Homeowner-DB: Pfad gesetzt, Lesen fehlgeschlagen (Datei/Schema prüfen).")
else:
    st.sidebar.caption("Cross-Reference: keine Homeowner-DB (`homeowner_db_path` leer).")

if get_spreadsheet_id():
    st.sidebar.caption("Google Sheet: ID konfiguriert (.env / GOOGLE_SHEETS_SPREADSHEET_ID).")
else:
    st.sidebar.caption("Google Sheet: keine SPREADSHEET_ID (optional .env).")

proxy_cfg = load_proxy_config()
if proxy_cfg.enabled and proxy_cfg.is_configured:
    st.sidebar.caption("🟢 Proxy aktiv (BrightData)")
elif not proxy_cfg.enabled:
    st.sidebar.caption("⚪ Proxy deaktiviert")
else:
    st.sidebar.caption("🔴 Proxy fehlkonfiguriert")

st.sidebar.info(
    "**Compliance & DSGVO**\n\n"
    "Alle Daten stammen aus öffentlichen Quellen. Natürliche Personen "
    "werden ausschließlich als anonymisierte Hash-IDs verarbeitet."
)

tab1, tab2, tab3, tab4, tab5 = st.tabs(
    [
        "🎯 Liquiditäts-Radar",
        "🕸️ Netzwerk-Graph",
        "📊 Leads (Google Sheet)",
        "👥 Personen-Netzwerk",
        "🎯 HNI Profiles",
    ]
)

with tab1:
    st.header("Berliner Firmen mit hohem Liquiditäts-Potenzial")

    score_filter = st.slider("Min. Liquidity Score", 0.0, 1.0, 0.5, key="tab1_liq")

    rows = load_companies()
    df = pd.DataFrame(rows)
    if df.empty:
        st.info("Keine Firmendaten in Kùzu gefunden.")
    else:
        if "liquiditaet_score" in df.columns:
            df = df[df["liquiditaet_score"].fillna(0) >= score_filter]
        st.dataframe(df, use_container_width=True)

with tab2:
    st.header("Holding-Strukturen & Stadt-Verstrickung")

    db = get_db_connection()
    if db:
        with db:
            render_network_graph(db)
    else:
        st.warning("Kùzu-Graph ist nicht verfügbar. Graph-Ansicht deaktiviert.")

with tab3:
    st.header("Leads aus Google Sheet")
    st.metric("Neue Leads", int(st.session_state.get("neu_leads_count", 0)))

    press_filter = st.slider("Min. Exit Signal Score (Spalte)", 0.0, 1.0, 0.0, key="tab3_exit")

    if st.button("Empfohlene Objekte berechnen & ins Sheet schreiben"):
        try:
            n = enrich_leads_recommendations()
            st.success(f"{n} Zeile(n) mit Objektvorschlägen aktualisiert.")
        except Exception:
            logger.exception("Lead-Sheet-Pipeline fehlgeschlagen")
            st.error("Sheet-Aktualisierung fehlgeschlagen (Auth, Netzwerk oder Konfiguration prüfen).")

    try:
        ws_title = (get_settings().get("google_sheets") or {}).get("leads_worksheet") or "Leads"
        sheet_rows = read_worksheet_records(ws_title, expected_headers=LEAD_COLUMNS)
        press_df = pd.DataFrame(sheet_rows)
        if press_df.empty:
            st.info("Keine Zeilen im Sheet (oder leeres Arbeitsblatt).")
        else:
            score_col = None
            for c in press_df.columns:
                if "exit" in str(c).lower() and "score" in str(c).lower():
                    score_col = c
                    break
            if score_col is not None:
                press_df[score_col] = pd.to_numeric(press_df[score_col], errors="coerce").fillna(0)
                press_df = press_df[press_df[score_col] >= press_filter]
            st.dataframe(press_df, use_container_width=True)
    except Exception:
        logger.exception("Google Sheet konnte nicht gelesen werden")
        st.warning("Sheet konnte nicht geladen werden (ID, Credentials, Tabellenname prüfen).")

with tab4:
    st.header("Personen mit mehreren Firmen")
    st.caption(
        "Kombination aus Geschäftsführer- und Gesellschafter-Kanten (Kùzu). "
        "Nur Personen mit mindestens zwei verschiedenen Firmennamen."
    )
    pm = load_person_multi_company()
    if not pm:
        st.info("Keine passenden Personen im Graph oder Datenbank nicht erreichbar.")
    else:
        st.dataframe(pd.DataFrame(pm), use_container_width=True)

with tab5:
    st.header("HNI-Profile (buyer_leads)")

    min_lux = st.sidebar.slider("Min. luxury_score (HNI-Tab)", 0.0, 1.0, 0.0, key="hni_min_lux")
    ent_f = st.sidebar.radio(
        "Entitätstyp",
        options=("alle", "juristische_person", "natuerliche_person"),
        key="hni_entity",
    )
    only_insol = st.sidebar.checkbox("Nur mit Insolvenz-Flag", value=False, key="hni_insol")
    tier_f = st.sidebar.radio(
        "OLF-Tier",
        options=("alle", "HOT", "WARM", "POOL", "DISCARD"),
        key="hni_tier",
    )

    dbp = get_buyer_leads_db_path()
    rows: list[dict] = []
    if not dbp.is_file():
        st.info("Keine ``buyer_leads.db`` unter dem konfigurierten Pfad — bitte Discovery v3 ausführen.")
    else:
        with sqlite3.connect(dbp) as con:
            con.row_factory = sqlite3.Row
            cur = con.execute("SELECT * FROM buyer_leads ORDER BY COALESCE(luxury_score, 0) DESC LIMIT 2000")
            rows = [dict(r) for r in cur.fetchall()]
    df = pd.DataFrame(rows)
    if not df.empty:
        if "luxury_score" in df.columns and min_lux > 0:
            df = df[pd.to_numeric(df["luxury_score"], errors="coerce").fillna(0) >= min_lux]
        if "entity_type" in df.columns and ent_f != "alle":
            df = df[df["entity_type"] == ent_f]
        if "insolvenz_flag" in df.columns and only_insol:
            df = df[pd.to_numeric(df["insolvenz_flag"], errors="coerce").fillna(0).astype(int) == 1]
        if "olf_tier" in df.columns and tier_f != "alle":
            df = df[df["olf_tier"].astype(str) == tier_f]

    n = int(len(df))
    avg_lux = float(df["luxury_score"].mean()) if n and "luxury_score" in df.columns else 0.0
    avg_conf = float(df["confidence"].mean()) if n and "confidence" in df.columns else 0.0
    c1, c2, c3 = st.columns(3)
    c1.metric("Profile (gefiltert)", n)
    c2.metric("Ø luxury_score", f"{avg_lux:.3f}")
    c3.metric("Ø confidence", f"{avg_conf:.3f}")

    if df.empty:
        st.caption("Keine passenden Zeilen (oder Tabelle noch ohne HNI-Spalten).")
    else:
        dis = df.copy()
        if "olf_tier" in dis.columns:
            _badge = {"HOT": "🔴", "WARM": "🟡", "POOL": "🟢", "DISCARD": "⚪"}

            dis.insert(
                0,
                "OLF",
                dis["olf_tier"].map(lambda t: f"{_badge.get(str(t), '⚪')} {t or '—'}"),
            )
        st.dataframe(dis, use_container_width=True)

    exp_min = st.sidebar.number_input("Min. liquidity (Export)", 0.0, 1.0, 0.0, key="hni_export_min")
    if st.button("Export to Sheet (buyer_leads)", key="hni_export_sheet"):
        try:
            from export_to_sheets import run_export

            sh = (get_settings().get("google_sheets") or {}).get("leads_worksheet", "Leads")
            run_export(str(sh), float(exp_min), update_only=False, configure_logging=False)
            st.success("Export angestoßen.")
        except Exception:
            logger.exception("HNI-Sheet-Export fehlgeschlagen")
            st.error("Export fehlgeschlagen (Zugangsdaten / Netzwerk).")
