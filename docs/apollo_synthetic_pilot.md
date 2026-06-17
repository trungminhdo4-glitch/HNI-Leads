# Apollo Synthetic Dry-Run Operator Pilot

Stand: 2026-06-17 (Opus 4.8 nach MiniMax M3 Audit)

## Zweck

End-to-end-Verifikation des `scripts/import_apollo_leads.py`-Operator-Pfads
**ohne echte Apollo-Daten und ohne DB-Writes**. Wird der echte Apollo-CSV
operativ unter `D:\projects\anti_bot_experiments\apollo_aggregator\` gelegt,
kann der gleiche Befehl mit dem echten Pfad genutzt werden (Owner-Gate +
DSGVO-Clearance für `--execute`).

## Voraussetzungen

- `D:\projects\HNI Leads\legal_osint_berlin\.venv` aktiv
- Kein Schreibzugriff auf `buyer_leads.db` (Dry-Run-Default)
- Kein `.env` mit echten Apollo-Credentials noetig (Skript nutzt sie nicht)

## Befehl (Dry-Run, sicher)

```powershell
cd "D:\projects\HNI Leads\legal_osint_berlin"
.\.venv\Scripts\python.exe scripts\import_apollo_leads.py --csv <PFAD> --dry-run
```

Beispiel mit externer synthetischer CSV (kein Repo-Clutter):

```powershell
.\.venv\Scripts\python.exe scripts\import_apollo_leads.py --csv "D:\temp\hni_apollo\synthetic_apollo_test.csv" --dry-run
```

## Erwarteter Output (Beispiel mit 5 synthetischen Zeilen)

```json
{
  "input_file": "synthetic_apollo_test.csv",
  "total": 5,
  "filtered_out": 1,
  "suppressed": 0,
  "would_import": 4,
  "inserted": 0,
  "merged": 0,
  "tier_missing": 0,
  "degraded_count": 0,
  "missing_signal_columns": [],
  "write_mode": "dry_run",
  "dry_run": 1
}
```

- `would_import > 0` → Apollo-CSV ist gesund (Quality + Suppression + Tier).
- `inserted == 0` und `merged == 0` → bestätigt Dry-Run (kein DB-Write).
- `write_mode == "dry_run"` und `dry_run == 1` → Modus-Flag.

## Schalter-Bedeutung

| Flag | Default | Effekt |
|---|---|---|
| `--csv <PFAD>` | (Pflicht) | Beliebiger Pfad. Skript verlangt nur `Path.exists()`. |
| `--dry-run` | **an** | Nur Zaehlen, kein Schreibzugriff. |
| `--execute` | aus | Echter Import. Owner-Freigabe + DSGVO-Clearance noetig. |
| `--db <PFAD>` | (Projekt-DB via config_loader) | Optionale abweichende DB. |
| `--suppression-path <PFAD>` | `data/suppression_list.json` | Optionale eigene Suppression-Liste. |
| `--min-quality N` | 5 | quality_1_10-Schwelle. |
| `--min-email-quality N` | 50 | email_quality-Schwelle. |

## Tests

`tests/test_import_apollo_leads.py::TestSyntheticDryRunOperatorPath` (3 Tests):

- `test_external_csv_path_is_accepted` — externe CSV in `tmp_path` wird gelesen.
- `test_dry_run_does_not_touch_db` — DB-Groesse unveraendert; inserted/merged == 0.
- `test_pilot_summary_matches_quality_gate` — 3 Zeilen (2 quality, 1 sub-threshold) → 2 would_import.

Run-Befehl:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_import_apollo_leads.py::TestSyntheticDryRunOperatorPath -q
```

## Synthetische Test-CSV erzeugen

Python-Snippet (5 Zeilen, 24 Spalten, UTF-8-BOM, alle Werte mit `Syn*`-Prefix):

```python
# Snippet siehe tests/test_import_apollo_leads.py::SYNTHETIC_ROW_HIGH_QUALITY
# bzw. SYNTHETIC_ROW_BELOW_QUALITY
```

Oder einfach:

```powershell
mkdir -p D:\temp\hni_apollo
# Synthetic CSV manuell anlegen mit Header:
# tier,first_name,last_name,full_name,title,seniority,company_name,
# company_website,company_industry,company_size,company_location,phone,
# email,linkedin_url,source,collected_at,offene_gf_name,offene_gf_position,
# offene_company_number,company_address,_site_text_len,_site_title,
# email_quality,quality_1_10
```

## Echte Apollo-CSV (Owner-Gated)

**Nur nach DSGVO-Clearance + Apollo-History-Purge-Entscheidung.**

1. Apollo-CSV aus `D:\projects\anti_bot_experiments\apollo_aggregator\berlin_decision_makers_enriched.csv`
   nach `D:\projects\HNI Leads\legal_osint_berlin\data\feeds\apollo\<datum>.csv` kopieren
   (gitignored via `data/` + `*.csv`).
2. **Dry-Run zuerst** mit dem obigen Befehl (Pfad = `data/feeds/apollo/<datum>.csv`).
3. Owner-Freigabe einholen (Apollo-PII-History-Purge-Entscheidung + DSGVO-Art-17).
4. Erst dann: `--execute` statt `--dry-run`.

## Owner-Action-Sequenz fuer echten Apollo-Import

1. Apollo-Aggregator-Repo: 4 PII-CSV-Namen via `git-filter-repo` aus History
   entfernen (oder History-Purge-Entscheidung revidieren). Bundle-Backup vorher!
2. Frischen Apollo-Export (783 Records) in `data/feeds/apollo/` ablegen.
3. DSGVO-Checkliste in `PRIVACY.md` aktualisieren.
4. Owner-Freigabe zur Apollo-Ausfuehrung in `OWNER_DECISIONS.md` eintragen.
5. `--execute` mit dem Befehl oben.
6. Resultat in `HNI/AGENT_LOG.md` protokollieren (Pool + HOT/WARM/POOL/DISCARD-Counts).
