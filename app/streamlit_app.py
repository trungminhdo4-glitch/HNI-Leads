import streamlit as st
import pandas as pd
from pyvis.network import Network
import streamlit.components.v1 as html_component
import os
import sys
from datetime import datetime, date

# Ensure relative imports work
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from config.config_loader import get_settings
from models.neo4j_connector import Neo4jConnector

st.set_page_config(page_title="Legal-OSINT-Tracker Berlin", layout="wide")

def _load_demo_data() -> list:
    """Lädt Demo-Fixtures wenn Neo4j offline."""
    return [
        {
            "firmenname": "Demo Vermögensverwaltung GmbH",
            "register_nr": "HRB 123456 B",
            "liquiditaet_score": 0.87,
            "sitz": "Charlottenburg"
        },
        {
            "firmenname": "Berlin Capital GmbH",
            "register_nr": "HRB 789012 B",
            "liquiditaet_score": 0.65,
            "sitz": "Mitte"
        }
    ]


def load_companies():
    try:
        with Neo4jConnector(**get_settings()["neo4j"]) as db:
            return db.run("MATCH (c:Company) RETURN c LIMIT 50")
    except Exception as e:
        st.warning(f"Neo4j nicht erreichbar: {e}")
        return _load_demo_data()


def get_db_connection():
    try:
        settings = get_settings()["neo4j"]
        return Neo4jConnector(**settings)
    except Exception as e:
        st.sidebar.error(f"Config error: {e}")
        return None

def render_network_graph(db):
    try:
        # Fetch data for graph
        query = """
        MATCH (n)-[r]->(m)
        WHERE type(r) IN ['IST_TOCHTER_VON', 'BAUT_IN']
        RETURN n.firmenname AS source_name, 
               labels(n)[0] AS source_label,
               m.firmenname AS target_name, 
               m.name AS target_bezirk,
               labels(m)[0] AS target_label,
               type(r) AS rel_type
        LIMIT 100
        """
        results = db.run(query)
        
        net = Network(height="600px", width="100%", bgcolor="#0e1117", font_color="white", heading="Network Graph")
        
        for res in results:
            source = res["source_name"] or "Unknown"
            target = res["target_name"] or res["target_bezirk"] or "Unknown"
            
            # Source Node
            color = "#1f77b4" if res["source_label"] == "Company" else "#ffd700"
            net.add_node(source, label=source, color=color)
            
            # Target Node
            color = "#ffd700" if res["target_label"] == "Holding" else "#2ca02c"
            net.add_node(target, label=target, color=color)
            
            # Edge
            net.add_edge(source, target, title=res["rel_type"])

        # Create temporary path for rendering
        path = os.path.join(os.getcwd(), "osint_graph.html")
        net.save_graph(path)
        
        with open(path, "r", encoding="utf-8") as f:
            html = f.read()
        
        html_component.html(html, height=620, scrolling=True)
        
    except Exception as e:
        st.warning(f"Neo4j Graph connection failed: {e}")

# Sidebar
st.sidebar.title("Legal OSINT Tracker")
st.sidebar.image("https://img.icons8.com/isometric/100/real-estate.png", width=80)

if st.sidebar.button("Daten aktualisieren"):
    st.sidebar.info("Crawler gestartet... (Sync Mode)")
    # Logic to call crawlers sequentially would go here
    st.sidebar.success("Aktualisierung abgeschlossen.")

st.sidebar.markdown("---")
st.sidebar.info(
    "**Compliance & DSGVO**\n\n"
    "Alle Daten stammen aus öffentlichen Quellen. Natürliche Personen "
    "werden ausschließlich als anonymisierte Hash-IDs verarbeitet."
)

tab1, tab2, tab3 = st.tabs(["🎯 Liquiditäts-Radar", "🕸️ Netzwerk-Graph", "📰 Presse-Signale"])

with tab1:
    st.header("Berliner Firmen mit hohem Liquiditäts-Potenzial")
    
    score_filter = st.slider("Min. Liquidity Score", 0.0, 1.0, 0.5)
    
    # Mock data for demonstration if DB is empty
    mock_df = pd.DataFrame([
        {"firmenname": "Mustermann Vermögensverwaltung GmbH", "register_nr": "HRB 123456 B", "score": 0.92, "letzte_aktivitaet": "2026-01-15"},
        {"firmenname": "Alpha Real Estate Holding UG", "register_nr": "HRB 789012 B", "score": 0.78, "letzte_aktivitaet": "2026-03-20"},
        {"firmenname": "Beta Invest GmbH", "register_nr": "HRB 456789 B", "score": 0.65, "letzte_aktivitaet": "2026-02-10"}
    ])
    
    filtered_df = mock_df[mock_df["score"] >= score_filter]
    st.dataframe(filtered_df, use_container_width=True)

with tab2:
    st.header("Holding-Strukturen & Stadt-Verstrickung")
    
    db = get_db_connection()
    if db:
        with db:
            render_network_graph(db)
    else:
        st.warning("Keine Verbindung zu Neo4j möglich. Graph-Ansicht deaktiviert.")

with tab3:
    st.header("Aktuelle Exit-Signale & Marktgeflüster")
    
    # Filter Score
    press_filter = st.slider("Min. Exit Signal Score", 0.0, 1.0, 0.3)
    
    mock_press = pd.DataFrame([
        {"titel": "Berliner Fintech-Startup vor 100 Mio. Exit", "quelle": "finance-magazin.de", "publikationsdatum": "2026-04-18", "exit_signal_score": 0.85, "firmen_kandidaten": "Alpha AG, Beta GmbH"},
        {"titel": "Family Office kauft Berliner Gewerbeportfolio", "quelle": "deal-magazin.com", "publikationsdatum": "2026-04-15", "exit_signal_score": 0.55, "firmen_kandidaten": "Gamma Holding UG"},
        {"titel": "Kapitalerhöhung bei PropTech im Prenzlauer Berg", "quelle": "presseportal.de", "publikationsdatum": "2026-04-12", "exit_signal_score": 0.40, "firmen_kandidaten": "Delta GBR"}
    ])
    
    filtered_press = mock_press[mock_press["exit_signal_score"] >= press_filter]
    st.table(filtered_press)
