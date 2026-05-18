# Legal-OSINT-Tracker Berlin

OSINT-Tool zur automatisierten Identifikation von **High-Net-Worth-Individuals (HNI)** und investitionsbereiten juristischen Personen im Berliner Luxusimmobilienmarkt.

## Quickstart

```powershell
# 1. Repo klonen & Venv (Python 3.11–3.12)
git clone <repo-url> legal_osint_berlin
cd legal_osint_berlin
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Dependencies
pip install -e ".[dev]"
playwright install chromium

# 3. Konfiguration
copy settings.example.yaml legal_osint_tracker\config\settings.yaml
copy .env.example .env
# → .env mit echten Keys befuellen (siehe unten)

# 4. Verifizieren
python -c "from legal_osint_tracker.config.config_loader import get_settings; print('OK')"

# 5. Pipeline starten
python run_discovery_v3.py --schlagwort "Immobilien Berlin" --real-time-sheet --dry-run
```

## `.env` — ALLE Keys

| Variable | Pflicht | Beschreibung |
|---|---|---|
| `GOOGLE_SHEETS_SPREADSHEET_ID` | **JA** | Spreadsheet-ID aus Browser-URL (Teil nach `/d/`, vor `/edit`) |
| `GOOGLE_APPLICATION_CREDENTIALS` | **JA** | Pfad zur Service-Account-JSON (Google Cloud IAM) |
| `PROXY_HOST` | Nein | BrightData Proxy Host (default: `brd.superproxy.io`) |
| `PROXY_PORT` | Nein | BrightData Proxy Port (default: `22225`) |
| `PROXY_USER` | Nein | BrightData Proxy User |
| `PROXY_PASS` | Nein | BrightData Proxy Password |
| `PROXY_ENABLED` | Nein | `true` / `false` |
| `KUZU_RESET_GRAPH` | Nein | `1` → Kùzu-DB beim Start neu aufbauen |
| `NORTHDATA_API_KEY` | Nein | NorthData API-Key |
| `DISCOVERY_STATE_PATH` | Nein | Pfad fuer Resume-State (default: `data/discovery_v3_state.json`) |

## Google Sheets Setup

1. In [Google Cloud Console](https://console.cloud.google.com) ein Service-Account erstellen
2. JSON-Key herunterladen → als `credentials.json` im Projekt-Root ablegen
3. Spreadsheet-ID aus der Browser-URL kopieren → in `.env` als `GOOGLE_SHEETS_SPREADSHEET_ID`
4. Service-Account-E-Mail im Sheet als Bearbeiter hinzufuegen

## Pipeline starten

| Befehl | Beschreibung |
|---|---|
| `python run_discovery_v3.py --schlagwort "Immobilien"` | Voll-Pipeline: HR→BA→Liquidity→HNI→Sheet |
| `python run_discovery_v3.py --schlagwort "Bau Berlin" --real-time-sheet --max-results 100` | Mit Sofort-Sheet-Export |
| `python run_discovery_v3.py --schlagwort "Immobilien" --dry-run` | Testmodus (keine DB/Sheet-Writes) |
| `python run_discovery_v3.py --schlagwort "..." --resume` | Abgebrochenen Lauf fortsetzen |
| `python export_to_sheets.py --mode chad --sheet-name "HNI_Leads"` | DB→Sheet Chad-Export |
| `python export_to_sheets.py --mode olf` | OLF-Export (HOT/WARM/POOL) |
| `streamlit run legal_osint_tracker/app/streamlit_app.py` | Web-Dashboard |

### Flags (run_discovery_v3.py)

| Flag | Default | Beschreibung |
|---|---|---|
| `--schlagwort` | (Pflicht) | Suchbegriff im Handelsregister |
| `--bundesland` | `Berlin` | Bundesland-Filter |
| `--max-results` | `50` | Max. HR-Treffer |
| `--min-score` | `0.20` | Mindest-Liquiditäts-Score |
| `--min-confidence` | `0.08` | Mindest-Confidence |
| `--ba-page-limit` | `1` | Bundesanzeiger-Seiten |
| `--homeowner-file` | (None) | Homeowner-DB-Datei (CSV/JSONL) |
| `--include-exits` | `false` | Exit-Meldungen crawlen |
| `--include-foundations` | `false` | Stiftungsverzeichnis crawlen |
| `--include-northdata` | `false` | NorthData API abfragen |
| `--skip-impressum` | `false` | Impressum-Scraper ueberspringen |
| `--skip-insolvenz` | `false` | Insolvenz-Check ueberspringen |
| `--skip-enrichment` | `false` | Alle Anreicherungen ueberspringen |
| `--real-time-sheet` | `false` | Echtzeit-Sheet-Export nach JEDEM HNI |
| `--sheet-title` | `HNI_Leads` | Worksheet-Tab-Name |
| `--dry-run` | `false` | Keine DB/Sheet-Writes |
| `--output` | `both` | `sqlite`, `sheets`, `both`, `olf`, `all` |

## Fehlertabelle

| Symptom | Ursache | Loesung |
|---|---|---|
| `ModuleNotFoundError: shared_contracts` | shared-contracts fehlt | `pip install git+https://github.com/trungminhdo4-glitch/shared-contracts.git@v1.0.0` |
| `gspread.exceptions.APIError: 429` | Sheets Rate-Limit | Batch-Size reduzieren, Sheet-Rate-Limiter laesst 55 req/min zu |
| Leere Telefon-Spalte | Impressum-Scraper fand nichts | `--debug-scores` nutzen, Website pruefen |
| `CAPTCHA` in Telefon | Impressum-Scraper erkannte Bot-Protection | Telefon = "UNRESOLVED" — manuell nachtragen |
| `KUZU_RESET_GRAPH` ohne Effekt | Config nicht geladen | `KUZU_RESET_GRAPH=1` in `.env` setzen |
| `KeyError` im Bundesanzeiger | DOM-Aenderung auf BA-Seite | `bundesanzeiger.py:BA_PLAYWRIGHT_SELECTORS` aktualisieren |
| Handelsregister HTTP 429 | Rate-Limit | Automatischer 60s-Sleep+Retry (3 Versuche) |
| Pipeline crasht bei Firma N | Fehlerhafte Quelle | `--resume` → ueberspringt bereits verarbeitete |

## Tests

```powershell
pytest tests/ -v --tb=short
pytest tests/ -v -k "test_liquidity"         # Einzelne Suite
pytest tests/ --cov=legal_osint_tracker      # Coverage
```

## Datenquellen

| Quelle | Typ | API / Scraping | Rate-Limit |
|---|---|---|---|
| Handelsregister.de | Registern | mechanize | ~60/h, 1.5s Delay |
| Bundesanzeiger | Finanz | deutschland / Playwright / HTTP | Kein offizielles |
| Insolvenzbekanntmachungen | Insolvenz | InsolvencyAnnouncementsGer | Kein offizielles |
| DUB / nexxt-change | M&A | Playwright | 3s Delay |
| Impressum (Websites) | Kontakt | requests + DDG | 1s Delay |
| RSS Feeds (Exits, ImmoScout) | Nachrichten | feedparser | Kein offizielles |
| NorthData | Graph | HTTP API | API-Key-begrenzt |
| Stiftungsverzeichnisse | Stiftungen | Playwright | Kein offizielles |

## Architektur

Siehe [ARCHITECTURE.md](./ARCHITECTURE.md) fuer das vollstaendige Datenfluss-Diagramm.

## Datenschutz (GDPR)

- `ansprechpartner` wird vor Persistenz SHA-256-gehasht (siehe `PRIVACY.md`)
- Keine Namen natuerlicher Personen in Logs oder Sheets
- Rechtsgrundlage: Art. 6 Abs. 1 lit. f DSGVO (berechtigtes Interesse)
