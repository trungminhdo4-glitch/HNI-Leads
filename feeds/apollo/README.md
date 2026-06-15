# feeds/apollo — Apollo-Aggregator Feeder

Apollo-Aggregator (`D:\projects\anti_bot_experiments\apollo_aggregator`) ist ein **eigenes
Git-Repo OHNE Remote** (Single Point of Failure). Voll-History-Backup:
`D:\backups\git-bundles-20260615\apollo_aggregator_a9f6175_20260615.bundle` (2026-06-15, `git bundle verify` = okay).

## Datenfluss
Apollo exportiert eine CSV mit Berliner Entscheider-Datensätzen →
`scripts/import_apollo_leads.py` mappt sie auf `buyer_leads` (Suppression-Gate Art. 21 +
Quality-Gate, **dry-run default**, Personennamen in Logs maskiert via `safe_log_name`).

## Operativer Datenpfad (gitignored — NIE committen)
Apollo-CSV unter `data/feeds/apollo/` ablegen. `.gitignore` schließt `data/` **und** `*.csv`
aus → PII-Rohdaten bleiben garantiert aus Git. `contract.find_apollo_csv()` liefert die
neueste CSV dort (liest keine Inhalte).

## Contract / Drift-Guard (`contract.py`)
Deklariert die Spalten, die der Import erwartet, und prüft per `validate_header(header)` einen
CSV-**Header** (Schema-only, keine PII). Bei Apollo-Schema-Drift ist `is_feeder_healthy(header)`
= False → der Import würde stumm degradierte Leads erzeugen. Test: `tests/test_apollo_feed_contract.py`.

## Dry-run (kein Schreibzugriff, kein Live-Crawl)
```powershell
.venv\Scripts\python.exe scripts/import_apollo_leads.py --csv data\feeds\apollo\<datei>.csv --dry-run
```

## ⚠ Offen (owner-gated)
Apollo trackt historische PII-CSVs in seiner Git-History (`berlin_decision_makers_enriched.csv` u.a.).
**Vor jedem Remote/Push für Apollo** müssen diese aus dem Index entfernt werden (History-Rewrite =
Owner-Entscheidung). Bis dahin ist das lokale Bundle das einzige sichere Backup.
