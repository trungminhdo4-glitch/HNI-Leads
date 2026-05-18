# AGENTS.md — Legal-OSINT-Tracker Berlin (HNI Leads)

## Projekt-Zweck
OSINT-Tool zur automatisierten Identifikation von High-Net-Worth-Individuals (HNI) und
investitionsbereiten juristischen Personen im Berliner Luxusimmobilienmarkt. Aggregiert
öffentliche Registerdaten, Bundesanzeiger-Meldungen, M&A-Listings und Impressumsdaten
in eine SQLite-DB + Google Sheets.

## Projekt-Struktur
```
legal_osint_berlin/
├── run_discovery_v3.py              # Haupt-Pipeline (HR→BA→Liquidity→HNI→Sheet)
├── run_osint_batch.py               # Batch-Orchestrator (shared_contracts)
├── export_to_sheets.py              # Google Sheets Export (Leads + OLF)
├── run_hni_discovery.py             # DEPRECATED v1
├── run_discovery_v2.py              # DEPRECATED v2
├── settings.example.yaml            # Config-Vorlage → kopieren nach config/settings.yaml
├── legal_osint_tracker/
│   ├── app/streamlit_app.py         # Streamlit Dashboard
│   ├── config/                      # config_loader, proxy
│   ├── crawlers/                    # bundesanzeiger, handelsregister, dub, exit, foundation
│   ├── integrations/                # google_sheets, sheet_rate_limiter
│   ├── models/                      # entities, hni_profile, kuzu_connector, lead_store
│   ├── pipelines/                   # main_pipeline, liquidity_scorer, luxury_scorer, etc.
│   └── sources/                     # Clients: handelsregister, bundesanzeiger, insolvenz,
│                                    #           northdata, impressum
└── tests/                           # pytest (40+ Testdateien)
```

## Setup

```powershell
# 1. Virtuelle Umgebung (Python 3.11-3.12)
cd D:\projects\HNI Leads\legal_osint_berlin
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Dependencies
pip install -e ".[dev]"
playwright install chromium

# 3. Konfiguration
copy settings.example.yaml legal_osint_tracker\config\settings.yaml
copy .env.example .env
# → .env mit echten Keys befüllen

# 4. Verifizieren
python -c "from legal_osint_tracker.config.config_loader import get_settings; print('OK')"
```

## Env-Variablen (`.env`)

| Variable | Pflicht | Beschreibung |
|---|---|---|
| `GOOGLE_SHEETS_SPREADSHEET_ID` | Ja | Google Sheets Spreadsheet-ID (aus URL) |
| `GOOGLE_APPLICATION_CREDENTIALS` | Ja | Pfad zur Service-Account-JSON |
| `PROXY_HOST` | Nein | BrightData Proxy Host |
| `PROXY_PORT` | Nein | BrightData Proxy Port |
| `PROXY_USER` | Nein | BrightData Proxy User |
| `PROXY_PASS` | Nein | BrightData Proxy Pass |
| `PROXY_ENABLED` | Nein | `true` / `false` |
| `KUZU_RESET_GRAPH` | Nein | `1` → DB beim Start neu aufbauen |
| `DISCOVERY_STATE_PATH` | Nein | Pfad für Resume-State |
| `NORTHDATA_API_KEY` | Nein | NorthData API-Key |
| `LIQUIDITY_SCORING_JSON` | Nein | JSON-Override für liquidity_scoring |
| `PROPERTY_MATCHING_JSON` | Nein | JSON-Override für property_matching |
| `LEAD_QUALIFICATION_JSON` | Nein | JSON-Override für lead_qualification |
| `PROXY_JSON` | Nein | JSON-Override für proxy |
| `CROSS_REFERENCE_JSON` | Nein | JSON-Override für cross_reference |

## Pipeline-Fluss (v3)

```
1. Handelsregister-Suche  →  CompanyRecord (firmenname, sitz, register_nr, …)
2. Bundesanzeiger         →  AnnouncementRecord (Kapitalerhöhung, Gesellschafterwechsel)
3. Liquidity-Scoring      →  LiquidityScore (0.0–1.0)
4. Insolvenz-Check        →  Insolvenz-Flag (true/false)
5. Impressum-Scraping     →  Telefon, E-Mail, Ansprechpartner (gehasht)
6. Homeowner-Cross-Ref    →  Property-Matches mit Homeowner-DB
7. Luxury-Scoring         →  LuxuryScore (Immobilien-Signale)
8. Confidence-Aggregator  →  Confidence (0.0–1.0)
9. OLF-Klassifikation     →  HOT / WARM / POOL / DISCARD
10. SQLite-Persistenz     →  buyer_leads.db (UPSERT via register_nr)
11. Google Sheets Export  →  Leads, OLF_HOT, OLF_WARM, OLF_POOL
```

## Google Sheets Struktur

### Blatt "Leads" (HEADERS)
```
Firmenname | Geschäftsführer | Rechtsform | Sitz | Registernummer |
Liquiditäts-Score | Kapitalerhöhung | Gesellschafterwechsel |
Meldungen 12M | HR-Link | Entdeckt am | Telefon | Status | Notizen |
Letzte Aktivität | Zuletzt aktualisiert | E-Mail | Stammkapital (EUR)
```

### OLF-Blätter (HOT/WARM/POOL)
```
HNI_NAME | COMPANY | LIQUIDITY_SCORE | LUXURY_SCORE | CONFIDENCE |
TEL | EMAIL | SOURCE_URL | LAST_SEEN | HINWEIS | TYP
```

## Entry Points

| Befehl | Beschreibung |
|---|---|
| `python run_discovery_v3.py --schlagwort "Immobilien"` | Voll-Pipeline mit Stichwort |
| `python run_osint_batch.py --transfer-dir transfer` | Batch-Verarbeitung aus Transfer-Queue |
| `python export_to_sheets.py --mode leads --sheet-name "MeinSheet"` | DB → Sheets Export |
| `python export_to_sheets.py --mode olf` | OLF-Export (HOT/WARM/POOL) |
| `streamlit run legal_osint_tracker/app/streamlit_app.py` | Web-Dashboard |

## Tests

```powershell
pytest tests/ -v --tb=short
pytest tests/ -v -k "test_liquidity"  # einzelne Test-Suite
```

## Bekannte Fallen (Gotchas)

1. **Python 3.13/3.14**: `mechanize` und `deutschland` sind nicht kompatibel. Python 3.11/3.12 erzwingen.
2. **Kùzu-Schema-Change**: Bei Schema-Änderungen `graph.kuzu` löschen oder `KUZU_RESET_GRAPH=1` setzen.
3. **Google Sheets Rate-Limit**: Max 60 Requests/Minute. Batches von 50 Zeilen nutzen.
4. **Handelsregister.de Rate-Limit**: ~60 Requests/Stunde. `RATE_DELAY_SEC=1.5` zwischen Requests.
5. **Bundesanzeiger CAPTCHA**: Playwright erkennt CAPTCHA automatisch. Whisper-Fallback für Audio-CAPTCHA.
6. **BrightData Proxy**: Muss in `.env` aktiviert sein (`PROXY_ENABLED=true`) damit Proxy-Rotation greift.
7. **Impressum-Scraper**: `ansprechpartner` wird vor Persistenz SHA-256-gehasht (DSGVO-konform).
8. **shared-contracts**: Muss via GitHub installiert sein (`pip install -e ./shared_contracts`). Ohne läuft `run_osint_batch.py` nicht.

## Debugging-Guide

| Symptom | Ursache | Lösung |
|---|---|---|
| `ModuleNotFoundError: shared_contracts` | shared-contracts nicht installiert | `pip install git+https://...` |
| `gspread.exceptions.APIError: 429` | Google Sheets Rate-Limit | Sheet-Rate-Limiter prüfen, Batch-Size reduzieren |
| `KUZU_RESET_GRAPH` ohne Effekt | Setze `reset_graph: true` in settings.yaml | ODER `KUZU_RESET_GRAPH=1` in .env |
| Leere Telefon-Spalte in Sheets | Impressum-Scraper fand nichts | `--debug-scores` für Details, Website prüfen |
| `KeyError` im Bundesanzeiger | DOM-Änderung auf BA-Seite | Selektoren in `bundesanzeiger.py:BA_PLAYWRIGHT_SELECTORS` aktualisieren |
| Pipeline bricht ab bei Firma N | Einzelne Firma wirft Exception | `--resume` nutzen → überspringt bereits verarbeitete |

## Chad Batch Mode (Overnight)

### run_overnight_hni.ps1
```powershell
.\run_overnight_hni.ps1 -MaxPerKeyword 15 -PauseSeconds 120 -Resume
```
- 8 Suchbegriffe (Immobilien, Bau, Projektentwicklung...)
- 15 Firmen pro Keyword, 120s Pause zwischen Keywords (429-Schutz)
- Error-Handling: Ein Keyword-Crash stoppt nicht den Batch
- `-Resume`: Überspringt bereits verarbeitete Firmen

### run_impressum_backfill.py
```powershell
python run_impressum_backfill.py --all --real-time-sheet --limit 50
```
- Liest alle Leads ohne Telefon aus `buyer_leads.db`
- Führt NUR Impressum-Scraper aus (kein HR/BA)
- 2.5s Delay zwischen Requests (Rate-Limit)
- Schreibt gefundene Telefonnummern in DB + Sheet

## Chad Fill Status (2026-05-18)
| Tab | Zeilen | Telefon |
|---|---|---|
| HNI_Leads | 50 | 3 |
| OLF_WARM | 38 | — |
| OLF_POOL | 2 | — |
| DB total | 50 | 3 |

## Palantir Features (v3.5)

### Graph-DB Netzwerkanalyse (`--enable-graph --graph-depth 2`)
- `pipelines/company_graph.py`: CompanyGraph mit Kùzu-Backend
  - `add_company_node()`: Firmen-Knoten mit Geschäftsführer-Daten
  - `add_common_gf()`: Person→Company (IST_GESCHAEFTSFUEHRER)
  - `add_gesellschafter()`: Person→Company (IST_GESELLSCHAFTER)
  - `find_connected_companies()`: 2-Hop-Netzwerk-Traversal
  - `find_common_gf()`: Gemeinsame Geschäftsführer zwischen 2 Firmen
  - `suggest_related_hnis()`: Alle HNIs im Umkreis (max_depth=2)
  - `extract_and_add_gf()`: Regex-basierte GF-Extraktion aus HR-Text

### Negativ-News Scanner (`--include-negative-news`)
- `crawlers/negative_news.py`: RSS-basierter Risiko-Indikator
  - 5 Quellen: Handelsblatt, Süddeutsche, Tagesspiegel, Google News
  - 20 Risiko-Keywords (Insolvenz, Klage, Skandal, ...)
  - `company_risk_score()`: Aggregierter Risiko-Score (0.0–1.0)
  - 1h Cache, 3s Rate-Limit, kein Playwright

### CLI Erweiterungen
```powershell
python run_discovery_v3.py --schlagwort "Immobilien" \
  --enable-graph --graph-depth 2 \
  --include-negative-news \
  --include-baukultur --include-lobbyregister --include-startup-monitor \
  --real-time-sheet
```

### Fix 1: Dry-Run + Real-Time-Sheet = ValueError
- `run_discovery_v3.py::_parse()`: `--dry-run` + `--real-time-sheet` kombiniert wirft `ValueError`.
- Sheet-Upsert nur wenn `not cfg.dry_run`.

### Fix 2: Handelsregister Proxy Rotation bei 429
- `_proxy_pool`: Liste aller Proxies (BrightData + fallback_proxy_list aus Config).
- `_rotate_proxy()`: Rotiert durch Pool bei 429, loggt neuen Proxy.
- 429-Behandlung: `_rotate_proxy()` + 120s Sleep + Retry (max 3 Rotationen).

### Fix 3: Bundesanzeiger Captcha Detection + Skip
- `_BA_CAPTCHA_KEYWORDS`: 11 Keywords (captcha, recaptcha, cloudflare, etc.).
- `_detect_captcha(html)`: Checkt HTML auf Bot-Protection.
- Playwright-Fetch: Nach `search_by_company()` captcha check → Warnung + leere Liste.
- HTTP-Fetch: Vor `BeautifulSoup()` captcha check → Warnung + leere Liste.

### Fix 4: Echtes UPSERT in Google Sheets (UPDATE + APPEND)
- `_find_row_by_key(existing_rows, key)`: Sucht Zeile per NAME|COMPANY-Match.
- `batch_upsert_hni_to_sheet()`: Baut `key→row_index` Map, UPDATED existierende Zeilen (ganze Zeile überschrieben), APPENDET neue.
- Returns `{updated, added, skipped, total}`.

### Fix 5: Schema-Validierung für Sheets-Headers
- `verify_or_rebuild_headers(ws, expected)`: Prüft Zeile 1 gegen `CHAD_HEADERS`.
- Abweichung → Überschreibt Header-Zeile.
- Baut `col_index_map` für spaltenbasierte Updates.

### Fix 6: Kontext in JSON-Logs (company_name, register_nr)
- `CompanyContextAdapter(logging.LoggerAdapter)`: Injected `company` + `register_nr` in jedes Log.
- `_JsonFormatter`: Merged `company`, `register_nr`, `correlation_id` ins JSON-Root-Objekt.

### Fix 7: tqdm Progress Bar mit Resume-Support
- `_iter_companies(company_list, processed_set)`: Filtert bereits verarbeitete Firmen vor tqdm.
- Bei `--resume`: tqdm zeigt nur verbleibende Firmen (nicht Gesamtzahl).

## Low-Compute Sources (v3.1)

### Q1: Bundesstiftung Baukultur (`--include-baukultur`)
- Crawler: `crawlers/baukultur_crawler.py`
- Static HTML, 1 Request/Tag. Kein JS/Playwright.
- Extrahiert: Bauprojekte >10M EUR, beteiligte Firmen (Bauherr, Architekt, Investoren)
- Methode: `fetch_projects() → list[BauprojektRecord]`

### Q4: Lobbyregister Bundestag (`--include-lobbyregister`)
- Crawler: `crawlers/lobbyregister_crawler.py`
- Keine Subscription. API/HTML-Suche.
- Extrahiert: Interessenbereiche (Immobilien, Bau, Finanzen...)
- Methode: `search(company_name) → list[LobbyRecord]`

### Q5: Startup Monitor (`--include-startup-monitor`)
- Crawler: `crawlers/startup_monitor_crawler.py`
- Static JSON/HTML, 1h Cache. Berlin-Filter.
- Extrahiert: Finanzierungsrunden, Bewertung, Berlin-Bezug
- Methode: `search(company_name) → list[StartupRecord]`

### SQLite Indexes (Virgin Error 4)
- `idx_telefon`, `idx_register_nr`, `idx_firmenname`, `idx_olf_tier`
- Automatisch via `sqlite_schema.py::ensure_buyer_leads_hni_profile_columns()`

### Neue DB-Spalten
- `impressum_url`: Impressum-URL des Leads
- `northdata_shareholders`: NorthData Gesellschafter (JSON)
- `lobby_interests`: Lobbyregister Interessen (JSON)
- `baukultur_involved`: Baukultur-Projektbeteiligung (0/1)

## Quellen-Übersicht

| Quelle | Flag | Typ | Compute | API-Key |
|---|---|---|---|---|
| Handelsregister | (default) | register | mechanize | — |
| Bundesanzeiger | (default) | financial | deutschland/Playwright | — |
| Impressum | (default) | contact | requests | — |
| Insolvenz | (default) | insolvency | insolvenz_paket | — |
| Exits | `--include-exits` | RSS | feedparser | — |
| Foundations | `--include-foundations` | static | requests | — |
| NorthData | `--include-northdata` | graph | requests | ja |
| **Baukultur** | `--include-baukultur` | static | requests (1/Tag) | — |
| **Lobbyregister** | `--include-lobbyregister` | API | requests | — |
| **StartupMonitor** | `--include-startup-monitor` | static | requests (1h) | — |

