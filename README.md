# Legal-OSINT-Tracker Berlin
Python-basiertes Tool zur Aggregation öffentlicher Unternehmensdaten
für die Berliner Luxusimmobilien-Marktanalyse.

## Setup
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Breaking Change: Kùzu-Schema (Graph)

Ab dem Wechsel auf **Person → Company** (`IST_GESCHAEFTSFUEHRER` / `IST_GESELLSCHAFTER`) erkennt `KuzuConnector` beim Öffnen der DB noch das alte Schema mit **`HAT_GESCHAEFTSFUEHRER` (Company → Person)**. In diesem Fall wird die lokale Datei **`graph.kuzu`** (bzw. der konfigurierte Pfad) **automatisch gelöscht** und beim nächsten Zugriff neu angelegt.

Alternative manuell: Ordner `data/kuzu/` leeren bzw. die `.kuzu`-Datei löschen, dann Pipeline erneut ausführen.

## Pipeline

Die zentrale Orchestrierung liegt in `legal_osint_tracker.pipelines.main_pipeline.run_full_pipeline()`. In der Streamlit-App gibt es Schaltflächen für Bundesanzeiger, DUB und die vollständige Pipeline.

Konfiguration: `legal_osint_tracker/config/settings.yaml` (Schlüssel `sources`, `sheets`, `cross_reference`, …). Google Sheets: `GOOGLE_SHEETS_SPREADSHEET_ID` und `GOOGLE_APPLICATION_CREDENTIALS` weiterhin per `.env` setzbar.
