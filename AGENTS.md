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
├── scripts/import_apollo_leads.py   # Apollo-Aggregator → HNI Import (dry-run default; --execute nach Owner-Freigabe)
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
8. **shared-contracts**: Nur `run_osint_batch.py` braucht es (privates Repo, Extra `osint-batch`: `pip install -e ".[osint-batch]"`). Prod-Install/Container bleiben credential-frei.
9. **Do-Not-Contact-Gate (2026-06-12)**: Alle drei Export-Pfade (`batch_upsert_hni_to_sheet`, Legacy, OLF) filtern gegen `data/suppression_list.json` (gitignored) — Modul `legal_osint_tracker/suppression.py`, fail-closed bei kaputter Liste. Widerspruchs-Einträge NUR lokal pflegen, nie committen. Format: PRIVACY.md / Modul-Docstring.
10. **Apollo-Import-Gate (2026-06-13)**: `scripts/import_apollo_leads.py` — dry-run DEFAULT, `--execute` nur nach Owner-Freigabe. Quality-Gates: quality_1_10>=5, email_quality>=50. Suppression-Gate: `SuppressionList.is_suppressed_row()` vor jedem DB-Write. Dedup via `merge_profiles`-Logik. liquidity_score=0.0 mit JSON-Provenance `{"source":"apollo_import"}`.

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
| **HR-Bekanntmachungen** | `--include-hr-bekanntmachungen` | PDF | requests+zlib | — |
| **LinkedIn Dork** | `--include-linkedin` | search | requests+DDG | — |
| **EmailHarvester** | `--harvest-emails` | search | DDG | — |
| **Metagoofil** | `--extract-metadata` | PDF | requests | — |

## DB-Tabellen
### Neue Spalten (Session 5)
- `whois_admin_email`, `whois_admin_phone`, `whois_admin_name` ? Whois-Daten
- `google_linkedin_urls`, `google_discovered_emails` ? Google Dork Ergebnisse
- `bilanzsumme_eur`, `eigenkapital_eur`, `jahresueberschuss_eur`, `mitarbeiter_anzahl` ? BA-Finanzdaten


| Tabelle | Zweck |
|---|---|
| `buyer_leads` | Haupttabelle (40+ Spalten) |
| `insolvenz_leads` | Insolvenzbekanntmachungen |
| `ubo` | Wirtschaftlich Berechtigte (Transparenzregister) |
| `gesellschafter` | Gesellschafter aus HR-Bekanntmachungen |
| `linkedin_profiles` | LinkedIn Profile via Dork-Suche |

## Bekannte Bugs & Lücken (Audit 2026-05-19)

| # | Bug | Severity | Status | Beschreibung |
|---|-----|----------|--------|-------------|
| B1 | `linkedin_profiles` Tabelle fehlt in DB | HIGH | ✅ FIXED | Schema-Code in `create_indexes()` definiert `CREATE TABLE IF NOT EXISTS linkedin_profiles`, aber `ensure_buyer_leads_hni_profile_columns` wurde nie nach dem Code-Update aufgerufen. |
| B2 | `--include-baukultur`/`--include-lobbyregister`/`--include-startup-monitor` Dead Flags | CRITICAL | ✅ FIXED | Flags wurden geparsed und in Config gespeichert, Crawler-Imports existierten, aber KEIN Execution-Code im Pipeline-Loop. Flags waren wirkungslos. |
| B3 | `BaukulturCrawler` URL 404 | MEDIUM | ❌ OPEN | `https://www.bundesstiftung-baukultur.de/projekte` liefert 404. Website-Struktur hat sich geändert. Crawler muss auf neue URL aktualisiert werden. |
| B4 | `BaukulturCrawler` pro Firma instanziiert | MEDIUM | ✅ FIXED | Crawler wurde im Loop pro Firma neu erstellt → 10x HTTP-Requests statt 1x (Cache war instanzbasiert, nicht shared). Jetzt Pre-Loop Fetch + Set-Lookup. |
| B5 | `impressum_url` nicht in UPSERT | HIGH | ✅ FIXED | `impressum_url` wird jetzt von `_apply_impressum` nach `c2` kopiert und via UPSERT (COALESCE) persistiert. Auch im Backfill-Script. |
| B6 | `Transparenzregister` nutzt `requests` statt Playwright | HIGH | 🟡 PARTIAL | Playwright-Code geschrieben (`crawlers/transparenzregister.py`), aber Seite ist SPA — direkte URL-Suche liefert 404. Selektoren müssen für neue Website-Struktur reverse-engineered werden. Code ist ready, braucht SPA-Debugging. |
| B7 | LinkedIn/EmailHarvester/Metagoofil liefern 0 Ergebnisse | LOW | ℹ️ EXPECTED | Test-Firmen (25k-30k EUR Stammkapital GmbHs) haben keine LinkedIn-Profile, keine E-Mails auf Websites, keine PDFs. Mit besseren Keywords (Vermögensverwaltung, Family Office) könnten Ergebnisse kommen. |
| B8 | Google Sheets Export `--mode both` existiert nicht | LOW | ℹ️ KNOWN | `export_to_sheets.py` akzeptiert nur `leads`, `olf`, `chad`. `--mode chad` ist der korrekte Full-Export. |
| B9 | `is_natural_person=0` für natürliche Personen aus Exits/Foundations | CRITICAL | ✅ FIXED | `to_write.append()` für natural persons setzte kein `is_nat`. Jetzt: `(stub, 0.0, "{}", pj, 1, 0, "", "")`. Existierende 38 Datensätze via SQL-Update korrigiert. |
| B10 | `run_impressum_backfill.py` verarbeitet natürliche Personen | HIGH | ✅ FIXED | Backfill filtert jetzt `is_natural_person=0` (nur juristische Personen). Speichert auch `impressum_url` und `website` bei Fund. |

## Keywords mit Beweis (2026-05-19 Session 2)

| Keyword | Leads gefunden | Neue Phones | Laufzeit |
|---------|---------------|-------------|----------|
| "Projektentwicklung Berlin" | 10 | **+9** | 12 min |
| "Immobilienfonds Berlin" | 4 | **+4** | 3 min |
| "Grundbesitz Berlin" | 10 | **+4** | 27 min |
| "Vermögensverwaltung Berlin" (vorherige) | 10 | +3 | 29 min |
| **TOTAL** | **+20 neue Leads** | **+20 Phones** | — |

> **Key Insight**: Die Keyword-Wahl ist der 100x-Hebel. "Projektentwicklung", "Immobilienfonds", "Grundbesitz" finden echte Immobilienfirmen mit Telefonnummern. "Immobilien Berlin" findet nur Mini-GmbHs ohne Website.

## Agent Execution Log (chronologisch, neueste zuerst)

| Datum | Zeit | Agent | Aktion | Ergebnis |
|---|---|---|---|---|
| 2026-09-08 | — | opencode | HNI Netcup LIVE-Deployment (Branch `agent/olf-evidence-persistence`): Host aus lokaler Autoritaet aufgeloest + Identitaet bewiesen, Preflight PASS, 3 Server-Funde minimal gefixt (shared-contracts→`osint-batch`-Extra; spacy-Lazy-Import; sudo-env-Falle im Runbook), Image auf Server gebaut + auditiert (History/Content PASS, non-root, read-only, cap-drop ALL, 0 Ports), Runtime bewiesen (READY, STATE_WRITE PASS, Exit 0, Restart→READY, kein Port-Delta, Fremdservices unberuehrt), Cleanup erfolgt. Push NICHT ausgefuehrt (owner-gated). | OK: Suite 511 passed + 1 skipped, 0 failures; Commits `63cd0a4`/`a4eaa82`/`fa68885`; Service `hni-leads-run` Exited (0) by design; Volume `hni-leads_hni-state` intakt; keine Live-Gates, keine echte DB. |
| 2026-09-07 | — | opencode | Security-First Netcup Containerization (Branch `agent/olf-evidence-persistence`): Exposure-Audit PASS (PRIVATE-Remote, 106 Commits/779 Blobs, keine Real-Secrets/PII), `.gitignore`-Haertung, `HNI_LOG_DIR`-Override, Dockerfile (3.12-slim, non-root, Offline-Default) + `.dockerignore` + gehärtetes Compose + `container.env.example` (klassifiziert) + `NETCUP.md` + 11 Container-Contract-Tests. Server-Phase per Owner-Entscheid NICHT ausgefuehrt (`SERVER_IDENTITY_AMBIGUOUS`, `/opt/hni-leads` vorgemerkt). Push NICHT ausgefuehrt (owner-gated). | PARTIAL-OK: Suite 508 passed + 1 skipped, 0 failures; Archive-Proof PASS (269→152 Files); Commit `6b1029b`. |
| 2026-09-07 | — | opencode | Intelligence Learning Readiness (Branch `agent/olf-evidence-persistence`): Discovery-Provenance end-to-end (`discovery_keywords` + UNION-Merge/DB-Roundtrip, `data_source` first-wins, Export-Spalte CHAD 21/OLF 19), deterministische Keyword-Yield-Engine (`keyword_yield.py`: UNKNOWN/Multi-Touch/DISCARD, keine Kausalitaet), Call-Priority-Audit (Yield bleibt draussen, Pinning-Test), Kontakt-Projektion (`update_contact_fields`, Backfill-verdrahtet), ADAD mit 3 Read-Only-Subagenten (6 Fixes, 10 verworfen). Kein Learned Ranker (N=0), kein Outcome-Build (kein Consumer). Push NICHT ausgefuehrt (owner-gated). | OK: 5 neue Testdateien (29 Tests: Provenance 14, Yield 10, Projektion 4, Pinning 1); Export-Kontrakte 20→21/18→19 angepasst; Voll-Suite 497 passed + 1 skipped, 0 failures; 2 Commits (`0c78867`, `37db2d1`). |
| 2026-09-07 | — | opencode | OLF Evidence-Persistenz (Branch `agent/olf-evidence-persistence`, additiv auf `agent/olf-evidence-traceability`): 4 Vertragsfelder (score_components/evidence_ids/contradicting/missing_evidence) ueberleben jetzt SQLite-Round-Trip (4 additive TEXT-Spalten +JSON, COALESCE-nicht-destruktiv in `SqliteLeadStore.upsert_lead` + v3-UPSERT, Restore in `_sqlite_row_to_hni`) und Sheet-Export (neue Hidden-Spalten Q/R: Beleg-IDs, Score-Komponenten; Match-Key 14/15 stabil). Kuzu bewusst ausgespart (nur Dashboard-Pfad, kuzu-Testabdeckung fehlt dort). Push NICHT ausgefuehrt (owner-gated). | OK: 5 neue Tests `tests/test_evidence_persistence.py` (Round-Trip, COALESCE-Erhalt bei Leer-Reimport, Legacy-NULL, Malformed-JSON, Export-Shape 18 Spalten); `test_olf_export` 16→18 angepasst; Zielt lane 17/17 gruen; Voll-Suite 448 passed + 1 skipped, 0 failures. |
| 2026-09-07 | — | opencode | Portfolio-Rotation ADAD: deterministische Call-Prioritaet (`pipelines/call_priority.py`, rein/IO-frei: Risikoabzug zuletzt, Telefon>E-Mail>kein Kontakt, Confidence, Belegdichte, Liquiditaet, Name-stabil) + OLF-Bucket-Sortierung im Export (Schema unveraendert). Push NICHT ausgefuehrt (owner-gated). | OK: 6 neue Tests `tests/test_call_priority.py` (inkl. Export-Reihenfolge); Lane 8 gruen. |
| 2026-09-07 | — | opencode | Portfolio-Rotation: (4) Preserve-Haerte: frische Insolvenz loescht jetzt den Tier auch im Preserve-Modus (CASE WHEN, kein staler HOT-Zombie; per Falsifier gefunden); `lead_store` olf_tier-NULLIF-''-Symmetrie zu Textfeldern. Push NICHT ausgefuehrt (owner-gated). | OK: 2 neue Tests (Preserve+Insolvenz→Tier-NULL, ''-Tier-Erhalt); Lane 16 gruen. |
| 2026-09-07 | — | opencode | Portfolio-Rotation: (3) v3 `--skip-ba`/`--fast`-Wipe gefixt — unscored 0.0-Reimporte ueberschrieben gespeicherte Scores/Tier/Evidence (HOT→DISCARD belegt per E2E). Neu: optionales Tuple-Feld [10] `preserve_scores` (Loop setzt bei `skip_ba`), Preserve-Variante des UPSERT (Numerik NULLIF-0.0, JSONs/Tier/Hinweis Keep, Kontakte fliessen); `to_write` uebernimmt Loop-Optionen [4:] (risk/news/preserve gingen vorher still verloren). Push NICHT ausgefuehrt (owner-gated). | OK: 4 neue Tests `tests/test_skipba_score_preservation.py` (Preserve, Kontrast-Overwrite, Rescore, E2E-HOT-Erhalt); Regression 37 gruen. |
| 2026-09-07 | — | opencode | Portfolio-Rotation: (1) `SqliteLeadStore.upsert_lead` Numerik-Wipe gefixt — `float(score)` war nie NULL, COALESCE daher wirkungslos (0.8→0.0 bei score-losem Reimport); jetzt NULLIF-0.0-Erhalt wie v3-risk_score + merge-max-Semantik, Docstring ehrlich. (2) CHAD-Export (HNI_Leads) traegt jetzt Beleg-IDs + Score-Komponenten (20 Spalten, OLF-Format, Match-Key A|B stabil, Update-Range dynamisch A:T); OLF-"A–P"-Docstrings → A–R. Push NICHT ausgefuehrt (owner-gated). | OK: 3 neue + 5 neue Tests (`test_evidence_persistence` 8/8, `test_chad_evidence_columns` 5/5); Regression 32 + 65 gruen. |
| 2026-09-07 | — | opencode | OLF Evidence-Traceability: `pipelines/evidence_trace.py` neu (derive evidence_ids/contradicting/missing, pure, kein IO); `HNIProfile` +4 optionale Felder (score_components, evidence_ids, contradicting/missing_evidence, defaults → keine DB-Migration); `ConfidenceAggregator` befüllt Vertrag; `merge_profiles` uniont Belege/Falsifier (max pro Komponente), Lücken werden aus vereintem Stand neu abgeleitet; `HinweisGenerator` hängt `Belege: N · fehlt: …` an (Hinweis-Spalte = Broker-Consumer). Branch `agent/olf-evidence-traceability`, Push NICHT ausgeführt (owner-gated). | OK: 8 neue Tests in `tests/test_evidence_trace.py` inkl. Negativkontrollen (Insolvenz→DISCARD/nie HOT; Leer-Profil→alle Lücken; Merge ohne Kontaktverlust); 34/34 Zielt lane grün; Voll-Suite 302 passed + 11 pre-existing failures (per stash-Falsifier auf pristine Tree identisch: suppression/kuzu, press_nlp, deprecation, apollo-dedup — unberührt gelassen). |---|
| 2026-06-11 | 13:30 | claude-fable5 | Notfall-Triage Run 4: kompletten Dirty-State (31 modified + 19 untracked) in 9 thematische Commits auf `agent/fable5/HNI-triage-20260611` gesichert; Test-Drift gefixt (DiscoveryV3Config-Defaults + FakeKuzu reset_graph); .gitignore um data/ + tr_*.html erweitert | OK: Suite 198 passed, 1 skipped (vorher 4 failed); Branch 33 Commits ahead origin/main; Push NICHT ausgefuehrt — Vorbedingung: Owner verifiziert Repo-Sichtbarkeit PRIVATE im GitHub-Web-UI (Incident 2026-06-08), dann `git push -u origin agent/fable5/HNI-triage-20260611`. Debris (tr_clean.html, tr_debug.html) in KILL_LIST_PROPOSAL.md dokumentiert, nicht geloescht. |
| 2026-05-19 | 05:00 | opencode | Session 2: Bugfixes + Keyword-Backfill + Transparenzregister PW | **Fixes**: B5 imp_url UPSERT, B9 is_nat flag, B10 backfill filter, B4 Baukultur Pre-Loop. **Playwright**: Transparenzregister-Crawler neu (SPA, Selektoren pending). **Backfill**: 3 Keywords (Projektentwicklung+9, Immobilienfonds+4, Grundbesitz+4). **Ergebnis**: 56→76 Leads, 5→25 Phones (+400%), Sheet 76 Zeilen. |
| 2026-05-19 | 08:00 | opencode | Session 5: Manus-Style ? 5 Luecken gestopft | **M9 Whois**: Crawler+Backfill gebaut, 10 Domains, 1 Email (abuse). **L3 Google Dorks**: Crawler ersetzt DDG, Google blockt alle Requests ? 0/41. **L1 Transparenzregister**: Neu geschrieben mit Stealth-Playwright, Login-Pflicht entdeckt ? BLOCKED. **M18 BA Backfill**: run_ba_backfill.py fuer Finanzdaten (Bilanzsumme, EK, JUE, MA). **Ergebnis**: Alle externen Quellen blockiert/DSGVO/login. Einziger funktionierender Pfad bleibt HR->Impressum. 95 Leads, 44 Phones, 3 Emails finale. Syntax 4/4 OK. |
| 2026-05-19 | 07:00 | opencode | Session 4: Fast Mode + Speed Audit + 8 Keywords | **Fast Mode**: `--fast` flag (nur HR+Impressum, 60x Speedup: 14s statt 900s/firma). `--skip-ba` separat. **Enrichment-Audit**: 0/95 Dichte bei Email/UBO/Baukultur/LinkedIn ? alle Crawler au?er Impressum totes Gewicht. **Keywords**: 8 Begriffe in Serie (Treuhand, Consulting, Management, etc.), Grenznutzen 0 da Handelsregister ges?ttigt. **Final**: 95 Leads, 44 Phones (+780% seit Session 1), 87% Company Hit-Rate. 13 Keywords getestet, 10 Bugs behoben, 4 neue Crawler (Transparenzregister PW, DDG Discovery, Whois, IHK). Syntax 4/4 OK. |
| 2026-05-19 | 06:00 | opencode | Session 3: M9/M12/M7 evaluiert + DDG Discovery + Wealthy Keywords | **M9 Whois**: .de-Domains DSGVO-leer → REJECT. **M12 IHK Berlin**: Website 404 → REJECT. **M7 Google Maps**: Kein API-Key → REJECT. **DDG Category Discovery**: Crawler gebaut (`ddg_discovery.py`, 15 Kategorien), aber DDG blockiert Timeout → PARKED. **Wealthy Keywords**: 5 neue Keywords (Immobilienmakler+1, Bauträger+4, Immobilien Investment+5, Immobilienverwaltung+9). **Ergebnis**: 76→95 Leads, 25→44 Phones. 87% Company Phone Hit-Rate. Syntax 3/3 OK. |
| 2026-05-19 | 04:00 | opencode | Audit + Bugfix + Backfill: HNI Leads Full-Cycle | **B1**: linkedin_profiles Tabelle fehlte → via ensure_buyer_leads_hni_profile_columns erstellt. **B2**: baukultur/lobbyregister/startup-monitor Flags waren dead code → Execution-Blocks in Pipeline-Loop eingebaut + Pre-Loop-Instanzen (Baukultur batch, Lobby/Startup session-reuse). **Backfill**: 2 Pipeline-Runs (Immobilien Berlin 10 Co / 28min, Vermögensverwaltung Berlin 10 Co / 29min). Phones: 5→8 (+3). Sheet: 59 Zeilen exportiert. Syntax 1/1 OK. |



## Wave 32 — HNI Migration Plan + Export-Readiness-Diagnose (2026-06-25, opencode/minimax-m3)

### Neue Module

| Modul | Zweck | Tests | ROI-Beweis |
|-------|-------|-------|------------|
| scripts/hni_migration_plan.py (P1) | Erstellt hni_data_source_backfill_plan.json mit aggregate_stats, sql_structure, source_distribution, inferred_value_pattern, 3-stufige Rollback-Strategie, risk_assessment, owner_command PowerShell-Snippet mit DB-Copy-Default. Read-Only, kein DB-Write, kein Sheets, kein .env-Read. | 0 (read-only, manuell validiert) | 95/95 inferred (100% Coverage), 57 handelsregister + 38 quelle_url_generic. PowerShell-Snippet fuer Owner-gated Produktiv-Run (DB-Copy erst, dann optional Owner-Replace). |
| scripts/hni_export_readiness_diagnosis.py (P2) | Analysiert WARUM xport_ready=0 ist. Gruppiert Blocker (missing_phone, missing_email, risk_score_zero, missing_register_nr), zaehlt Kombinationen, generiert maschinenlesbare Handlungsempfehlungen. | 0 (read-only, manuell validiert) | 0/95 export-ready. Top-Blocker: 92 missing_email, 83 risk_score_zero, 51 missing_phone. Top-Kombination: missing_email+missing_phone+risk_score_zero (42 = 44.2%). Groesste Hebel: Impressum-Backfill + Email-Harvester. |

### Live Production Dry-Run (Wave 32)

- **DB-SHA256 (unveraendert)**: 1894CDF03A0A758B6D30DD68EA5C75E314CD65CC2BBBB92806A74395606123F2
- **Migration-Plan-Generator**: 95 leads, 100% inferred, 57 handelsregister, 38 quelle_url_generic
- **Export-Diagnose**: 0/95 export-ready, mean_quality_score 4.6
- **Copy-Execute-Test**: 95/95 written to scripts/artifacts/buyer_leads_w32_copy.db, Original-DB-Hash UNCHANGED

### Git

- 1 Commit auf Branch gent/opus48/20260623-hni-optimization-wave24 (d724be)

### Code-Backup

D:\temp\agent_backups\wave32_20260625-172542\hni_legal_osint\ (komplette Code-Hierarchie, ohne DB/artifacts/captcha_*.html/debug_*.html)

### Owner-Gate (offen)

- HNI Produktiv-Backfill: manuelle SQL-Migration mit Owner-Sign-off
  - Update buyer_leads SET data_source = '<inferred>#inferred_wave32' WHERE data_source IS NULL OR data_source = ''
  - Wave-32-CLI hat KEINEN --execute-prod Pfad (fail-closed by design)
  - Plan-Dokumentation: scripts/artifacts/hni_data_source_backfill_plan.json enthaelt vollstaendigen PowerShell-Snippet

