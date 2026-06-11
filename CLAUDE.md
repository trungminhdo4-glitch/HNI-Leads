# CLAUDE.md — Legal-OSINT-Tracker (HNI Leads Berlin)

> Projekt-spezifischer Kontext für Claude Code. Workspace-Regeln → `D:\CLAUDE.md`.

---

## Schnellstart

```powershell
Set-Location "D:\projects\HNI Leads\legal_osint_berlin"

# Tests:
& ".venv\Scripts\python.exe" -m pytest tests/ -x -q

# Pipeline (Discovery):
& ".venv\Scripts\python.exe" run_discovery_v3.py

# Sheets-Export:
& ".venv\Scripts\python.exe" export_to_sheets.py

# Dashboard:
& ".venv\Scripts\python.exe" -m streamlit run legal_osint_tracker/app/streamlit_app.py
```

**Python**: immer `.venv\Scripts\python.exe` — nie nacktes `python`.
**Python-Version**: 3.11–3.12 (nicht 3.13+, wegen `requires-python = ">=3.11,<3.13"`).
**DB**: `buyer_leads.db` (SQLite) + `data/kuzu/` (KuzuDB Graph).
**Logs**: `logs/` im Projektroot.

---

## Architektur

```
run_discovery_v3.py             Haupt-Pipeline-Entry (HR → BA → Liquidity → Insolvenz → Impressum → Cross-Ref → HNI → Sheet)
run_osint_batch.py              Batch-Orchestrator (shared_contracts)
export_to_sheets.py             Google Sheets Export (Leads + OLF)
legal_osint_tracker/
  app/streamlit_app.py          Review-Dashboard
  config/config_loader.py       Settings + Pfad-Resolution
  crawlers/                     bundesanzeiger, handelsregister, dub, exit, foundation
  integrations/google_sheets.py Sheets-Export + Rate-Limiter
  models/
    entities.py                 CompanyRecord, ImpressumData, InsolvenzLead, LiquidityScore
    hni_profile.py              HNIProfile, merge_profiles()
    lead_store.py               SQLite-Persistenz
    kuzu_connector.py           KuzuDB Graph-Connector
  pipelines/
    main_pipeline.py            Pipeline-Orchestration
    liquidity_scorer.py         Liquiditäts-Score (BA-Signale)
    luxury_scorer.py            Luxus-Score (Immobilien-Kaufkraft)
    ba_intent_nlp.py            Bundesanzeiger NLP-Extraktion
    cross_reference.py          Homeowner-Cross-Reference
    olf_classifier.py           OLF (Offene Liquiditäts-Finanzierung) Erkennung
  sources/                      HTTP-Clients: handelsregister, bundesanzeiger, insolvenz, northdata, impressum
tests/                          40+ Testdateien (pytest)
```

### Pipeline-Flow

```
Handelsregister (HR) → Bundesanzeiger (BA) → LiquidityScorer
    → InsolvenzCheck → ImpressumCrawler → HomeownerCrossRef
    → LuxuryScorer → HNIProfile → SQLite (buyer_leads.db)
    → Google Sheets Export
```

---

## Wichtige Pfade

| Pfad | Inhalt |
|---|---|
| `legal_osint_tracker/config/settings.yaml` | Haupt-Config (nicht committen!) |
| `.env` | Env-Vars (Google Sheets ID, Proxy, GCP Credentials) |
| `buyer_leads.db` | SQLite Lead-DB |
| `data/kuzu/` | KuzuDB Graph-Daten |
| `legal_osint_tracker/config/*.json` | GCP Service Account Key (nicht committen!) |

---

## Befehle

```powershell
# Tests:
& ".venv\Scripts\python.exe" -m pytest tests/ -x -q

# Lint:
& ".venv\Scripts\python.exe" -m ruff check . --fix

# Pipeline:
& ".venv\Scripts\python.exe" run_discovery_v3.py

# Sheets-Export:
& ".venv\Scripts\python.exe" export_to_sheets.py

# Dashboard:
& ".venv\Scripts\python.exe" -m streamlit run legal_osint_tracker/app/streamlit_app.py

# DB-Status:
python -c "import sqlite3; db=sqlite3.connect('buyer_leads.db'); print(db.execute('SELECT COUNT(*) FROM leads').fetchone()[0], 'leads'); db.close()"
```

---

## Konventionen

- **Python**: 3.11–3.12 (nicht 3.13+)
- **Formatting**: ruff (konfiguriert in `pyproject.toml`)
- **Type checking**: basedpyright (`pyrightconfig.json`)
- **Tests**: pytest, `testpaths = ["tests"]`
- **Package**: installierbar als `pip install -e ".[dev]"` — Entry-Points in `pyproject.toml`

---

## Bekannte Pitfalls

**Bundesanzeiger CAPTCHA**: Audio-CAPTCHA wird via `faster-whisper` oder `openai-whisper` gelöst (optional-dependency `ba_captcha`). Ohne diese Pakete schlägt BA-Crawling bei CAPTCHAs fehl.

**KuzuDB**: Graph-Daten in `data/kuzu/` — nie direkt in SQLite suchen wenn es um Beziehungen geht. KuzuDB-Connector in `models/kuzu_connector.py`.

**Handelsregister Rate-Limit**: HR-Crawling hat kein robustes Rate-Limit — zu viele Anfragen führen zu Temporary-Bans. `config_loader.get_settings()` enthält `hr_request_delay_seconds`.

**Google Sheets**: `GOOGLE_APPLICATION_CREDENTIALS` muss auf die Service-Account-JSON zeigen. Spreadsheet-ID aus Browser-URL (`/d/<ID>/edit`). Sheet-Rate-Limiter in `integrations/sheet_rate_limiter.py`.

**settings.yaml vs .env**: `settings.example.yaml` → kopieren nach `legal_osint_tracker/config/settings.yaml`. Danach `.env` mit Env-Vars befüllen. Beide sind gitignored.

**DEPRECATED**: `run_hni_discovery.py` (v1) und `run_discovery_v2.py` — nie verwenden. Immer `run_discovery_v3.py`.

**Python-Version**: `requires-python = ">=3.11,<3.13"` — Python 3.14 bricht das Projekt.

---

## Secrets / Env-Vars

| Variable | Pflicht | Zweck |
|---|---|---|
| `GOOGLE_SHEETS_SPREADSHEET_ID` | Ja | Google Sheets Ziel-Spreadsheet |
| `GOOGLE_APPLICATION_CREDENTIALS` | Ja | Pfad zur GCP Service Account JSON |
| `PROXY_HOST` / `PROXY_PORT` / `PROXY_USER` / `PROXY_PASS` | Nein | BrightData Residential Proxy |
| `PROXY_ENABLED` | Nein | Proxy an/aus (default: false) |

---

## Verboten

- `.env` oder `legal_osint_tracker/config/*.json` committen (GCP Service Account Keys!)
- `run_hni_discovery.py` oder `run_discovery_v2.py` ausführen (deprecated)
- Python 3.13+ verwenden (bricht Pakete)
- `git add .` verwenden (committet Config/Credentials)
