# Crawler- und Pipeline-Status

Stand: 2026-04-25 (Agent-Lauf auf Windows, Workspace `legal_osint_berlin`).

## Vollpipeline (`run_full_pipeline()`)

Ein Lauf mit Standard-`settings.yaml` (Google Sheets + `./data/kuzu`) ergab:

| Metrik | Wert |
|--------|------|
| Bundesanzeiger (Roh-Treffer `bundesanzeiger_run`, `max_pages=2`) | 20 |
| DUB (Roh-Treffer `DUBCrawler.crawl`) | 0 |
| nexxt-change (Roh-Treffer `NexxtChangeCrawler.crawl`) | 20 |
| Nach Mindestkaufpreis-Filter (DUB+nexxt, Ausnahme `listing_typ == "Nachfolge"`) | 20 Listings |
| `companies_upserted` | 20 |
| `listings_upserted` | 20 |
| `liquidity_scored` | 18 |
| Sheet-Sync `sheet_companies_synced` | 5 |
| Sheet-Sync `sheet_ma_listings_synced` | 20 |
| `neu_leads_marked` | 25 |
| `demo_rows_tagged` (Notizen **DEMO** für Seed-`register_nr`) | 10 |

**Hinweis Zählung:** Vor diesem Dokument war `PipelineResult.dub_listings` fälschlich die **Gesamt**listing-Zahl nach Filter (DUB+nexxt). Im Code ist das korrigiert: `dub_listings` = nur DUB, `nexxt_listings` = nur nexxt.

### KùzuDB nach diesem Lauf (Abfrage `MATCH` + `count`)

- **Company-Knoten:** 18 (20 Upserts können sich bei gleicher `register_nr`/Merge-Logik auf weniger Knoten abbilden — GraphBuilder-Verhalten prüfen, falls exakte 1:1-Zahl nötig ist.)
- **MAListing-Knoten:** 20

### Fehler / Log-Hinweise

1. **`enrich_leads_recommendations`** (erster Lauf): `GSpreadException: the header row in the worksheet is not unique`. Ursache: doppelte Spaltenüberschriften in Zeile 1 des Leads-Sheets. **Behoben:** `read_worksheet_records(..., expected_headers=LEAD_COLUMNS)` in `enrich_leads_recommendations` und in der Streamlit-Ansicht der Leads-Tabelle. Bitte Pipeline **einmal erneut** ausführen, um `enrich_rows_updated` ohne diesen Fehler zu bestätigen.

2. **DUB:** Log `DUB DOM nicht erkannt (CSR/Schutz) - fallback wird genutzt.` — siehe unten.

3. **Baugenehmigungen / Berlin.de:** Viele Zeilen `Permit page not found for …` (Bezirks-URLs ohne erwartete Seite). Das ist Lärm vom Permit-Crawler-Pfad in der Pipeline, nicht die 20 nexxt-/BA-Haupttreffer.

## DUB (`headless=False`)

- **Treffer:** 0 Listings.
- **Beobachtung:** Crawler meldet wiederholt, dass das erwartete DOM nicht erkannt wird und ein Fallback genutzt wird — konsistent mit **CSR / stärkerem HTML ohne Listing-Selektoren**, **Bot-Schutz** oder **DOM-Änderung** auf den DUB-Seiten. Keine Listings durch die Pipeline geschickt (Roh = 0).

## nexxt-change Kaufgesuche („Nachfolge“)

- Im Crawler als **`MAListingRecord`** mit `listing_typ="Nachfolge"` modelliert.
- Pipeline: **`GraphBuilder.upsert_ma_listing`** → Kùzu `(:MAListing)`.
- Sheet: Zeilen mit synthetischer **`register_nr`** `MLIST-{listing_id}` im Leads-Blatt (Sync aus `MAListing`).
- **Preisfilter:** Listings mit Typ **Nachfolge** umgehen die Mindestkaufpreis-Schwelle (Kaufgesuche oft ohne Preis).

## Demo vs. echte Daten

- Demo-Firmen: `DEMO` in Spalte **Notizen** (bzw. angehängt), erkennbar an den festen Demo-`register_nr` aus `scripts/seed_demo_data.py`. Nicht gelöscht.

## Nächste sinnvolle Schritte

- Pagination nexxt (weitere Seiten) nach stabilem Sheet-Export.
- Optional: Permit-Crawler deaktivieren oder URLs pflegen, um Laufzeit und Log-Spam zu reduzieren.
- DUB: gezielt Selektoren / Wartezeiten / Playwright-Traces prüfen, falls echte DUB-Listings benötigt werden.
