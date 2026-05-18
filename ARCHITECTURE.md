# ARCHITECTURE.md — Legal-OSINT-Tracker Berlin

## Datenfluss (Mermaid)

```mermaid
flowchart TD
    subgraph Input
        HR[Handelsregister.de]
        BA[Bundesanzeiger]
        INS[Insolvenzbekanntmachungen]
        DUB[DUB / nexxt-change]
        IMP[Website-Impressum]
        EXIT[Exit-RSS-Feeds]
        FOUND[Stiftungsverzeichnisse]
        ND[NorthData API]
        HW[Homeowner-Scraper-DB]
    end

    subgraph Pipeline_v3
        direction LR
        S1[1. HR-Suche] --> S2[2. BA-Meldungen]
        S2 --> S3[3. Liquidity-Scoring]
        S3 --> S4[4. Insolvenz-Check]
        S4 --> S5[5. Impressum-Scraping]
        S5 --> S6[6. Cross-Reference]
        S6 --> S7[7. Luxury-Scoring]
        S7 --> S8[8. Confidence-Aggregation]
        S8 --> S9[9. OLF-Klassifikation]
    end

    subgraph Persistenz
        SQLite[(SQLite<br/>buyer_leads.db)]
        Kuzu[(Kùzu Graph-DB<br/>Firmen + Listings)]
    end

    subgraph Output
        Sheet[HNI_Leads<br/>Google Sheets]
        OLF_HOT[OLF_HOT]
        OLF_WARM[OLF_WARM]
        OLF_POOL[OLF_POOL]
    end

    HR --> S1
    BA --> S2
    INS --> S4
    IMP --> S5
    HW --> S6
    EXIT --> S7
    FOUND --> S7
    ND --> S7
    DUB --> Kuzu

    S9 --> SQLite
    S8 -->|"--real-time-sheet"| Sheet
    SQLite --> Sheet
    S9 --> OLF_HOT
    S9 --> OLF_WARM
    S9 --> OLF_POOL
    Kuzu --> Sheet
```

## Komponenten

### `run_discovery_v3.py` — Haupt-Pipeline (v3, aktuell)

1. **Handelsregister-Suche** (`handelsregister_client.py`)
   - Mechanize-basierter Crawler für `handelsregister.de`
   - Extrahiert: Firmenname, Registernummer, Rechtsform, Sitz, Registergericht
   - Proxy-Support via BrightData (wenn `PROXY_ENABLED=true`)
   - Retry bei HTTP 429 mit 60s Cooldown

2. **Bundesanzeiger** (`bundesanzeiger_client.py`)
   - Drei Fallback-Level: `deutschland` API → Playwright → HTTP
   - Extrahiert: Kapitalerhöhungen, Gesellschafterwechsel, Jahresabschlüsse
   - Klassifikation per Keyword-Matching

3. **Liquidity-Scoring** (`pipelines/liquidity_scorer.py`)
   - Berechnet 0.0–1.0 Score aus BA-Meldungen + Umsatzschwellen + Branchenbonus
   - Gewichte: Kapitalerhöhung (0.5), Gesellschafterwechsel (0.3), Anzahl Meldungen (0.2)

4. **Insolvenz-Check** (`sources/insolvenz_client.py`)
   - `InsolvencyAnnouncementsGer` Package
   - Berlin-Filter, Abgleich per Firmenname

5. **Impressum-Scraping** (`sources/impressum_scraper.py`)
   - Website-Fallback: DuckDuckGo-Suche nach Firmenwebsite
   - Extrahiert: Telefon (phonenumbers), E-Mail (Regex), Ansprechpartner
   - CAPTCHA-Erkennung → Telefon = "UNRESOLVED" (kein Abbruch)
   - `ansprechpartner` wird vor Persistenz SHA-256-gehasht (DSGVO)

6. **Cross-Reference** (`pipelines/cross_reference.py`)
   - Abgleich mit Homeowner-Scraper-DB (RapidFuzz token_sort_ratio)
   - Property-Matches, PLZ-Abgleich, Telefon-Normalisierung

7. **Luxury-Scoring** (`pipelines/luxury_scorer.py`)
   - Immobilien-Signale aus Listing-Texten, Branche, Sitz
   - M&A-Listings (DUB/nexxt-change) als Kaufsignal

8. **Confidence-Aggregator** (`pipelines/confidence_aggregator.py`)
   - Kombiniert Liquidität + Luxus + BA-Intent + M&A zu einer Confidence (0.0–1.0)

9. **OLF-Klassifikation** (`pipelines/olf_classifier.py`)
   - HOT: score >= 0.70 | WARM: 0.45–0.70 | POOL: 0.20–0.45 | DISCARD: < 0.20

### `export_to_sheets.py` — Google Sheets Export (Chad Edition)

- **Chad-Format**: `HNI_NAME | COMPANY | LIQUIDITY_SCORE | LUXURY_SCORE | CONFIDENCE | TEL | EMAIL | SOURCE_URL | LAST_SEEN | HINWEIS | TYP`
- **Batch-Upsert**: Dedupliziert per NAME|COMPANY-Key, schreibt nur neue Zeilen
- **Retry**: 5x mit Exponential Backoff (2s→30s) bei Transient-Fehlern
- **Auto-Create**: Sheet + Headers werden automatisch erstellt
- **Rate-Limit**: `SheetRateLimiter` (55 req/min) + 1.2s Batch-Delay
- **Correlation-ID**: UUID pro Export-Operation für Tracing

### `run_osint_batch.py` — Batch-Orchestrator

- Verarbeitet `shared_contracts`-Transfer-Queue (JSONL)
- 3 Exception-Klassen: `TransientNetworkError`, `RateLimitError`, `ParsingError`
- tenacity Retry (3 Versuche) für Netzwerkfehler
- DLQ (Dead Letter Queue) für fehlgeschlagene Leads

### Datenbanken

| DB | Pfad | Zweck |
|---|---|---|
| SQLite | `buyer_leads.db` | Primäre Lead-Speicherung (v3-Pipeline) |
| Kùzu | `data/kuzu/` | Graph-DB (Firmen→M&A-Listings, für Streamlit) |

### Logging

- **Text-Log**: `logs/legal_osint.log` (RotatingFileHandler, 5 MB, 3 Backups)
- **JSON-Log**: `logs/legal_osint.jsonl` (eine JSON-Zeile pro Record, inkl. correlation_id)
- **Correlation-ID**: Thread-lokal via `logging_setup.set_correlation_id()`

## Module-Übersicht

```
legal_osint_tracker/
├── app/streamlit_app.py          # Streamlit Dashboard
├── config/
│   ├── config_loader.py          # YAML + .env + Defaults → Singleton
│   └── proxy.py                  # BrightData Proxy-Konfiguration
├── crawlers/
│   ├── base_scraper.py           # Abstrakte Basisklasse
│   ├── bundesanzeiger.py         # Playwright-Crawler (968 Zeilen)
│   ├── dub_crawler.py            # DUB M&A-Listings
│   ├── exit_crawler.py           # RSS Exit-Nachrichten
│   ├── foundation_crawler.py     # Stiftungsverzeichnisse
│   ├── handelsregister.py        # Handelsregister Playwright-Crawler (HEADLESS-Alternative)
│   ├── immoscout_rss.py          # ImmoScout24 RSS
│   └── nexxt_change_crawler.py   # nexxt-change M&A
├── integrations/
│   ├── google_sheets.py          # gspread-Client + Authentifizierung
│   └── sheet_rate_limiter.py     # 55 req/min Rate-Limiter
├── models/
│   ├── entities.py               # Pydantic: CompanyRecord, HNIProfile, LiquidityScore, ...
│   ├── hni_profile.py            # HNIProfile + merge_profiles()
│   ├── kuzu_connector.py         # Kùzu Graph-DB Connector
│   ├── lead_store.py             # Abstraktion (SQLite vs. Kùzu)
│   └── ...
├── pipelines/
│   ├── main_pipeline.py          # Kùzu-basierte Pipeline (Streamlit)
│   ├── liquidity_scorer.py       # Liquidity-Score (0.0–1.0)
│   ├── luxury_scorer.py          # Luxus-Signale + M&A
│   ├── confidence_aggregator.py  # Gewichtete Confidence
│   ├── cross_reference.py        # Homeowner-DB-Abgleich
│   ├── olf_classifier.py         # HOT/WARM/POOL/DISCARD
│   ├── olf_export.py             # OLF-Sheet-Export
│   ├── hinweis_generator.py      # Regelbasierte Hinweise
│   └── ...
├── sources/
│   ├── handelsregister_client.py # Mechanize HR-Client (846 Zeilen)
│   ├── bundesanzeiger_client.py  # BA 3-Level-Client (277 Zeilen)
│   ├── impressum_scraper.py      # HTTP + DDG Impressum-Scraper
│   ├── insolvenz_client.py       # Insolvenzbekanntmachungen
│   └── northdata_client.py       # NorthData API
├── sqlite_schema.py              # Schema-Migrationen
├── kuzu_syn_resolve.py           # Kùzu Synonym-Resolution
└── logging_setup.py              # Text + JSON RotatingFileHandler
```
