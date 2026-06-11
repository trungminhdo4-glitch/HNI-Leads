# DeepSeek Audit Guardrails - HNI / Nobilis Lead System

Diese Datei ist der Startpunkt fuer den naechsten automatisierten Audit-Agenten.
Ziel: keine alte Story fortschreiben, sondern sichtbare Beweise liefern.

## Zweck

Der naechste Agent soll nicht blind neue Features bauen. Er soll zuerst pruefen,
welche Aussagen im Code und in lokalen Daten wirklich belegbar sind.

Prioritaet:

1. Wahrheit vor Story.
2. Beweis vor Behauptung.
3. Offline-Checks vor externen Aktionen.
4. Kleine Audit-Skripte vor Architektur-Umbau.
5. Keine Live-Scraping-, API-, Docker-, Trading- oder Exchange-Aktionen ohne explizite Freigabe.

## Korrigierter Gap-Status

| # | Vorher behauptete Luecke | Korrigierter Status | Agent-Regel fuer naechstes Mal |
|---|---|---|---|
| 1 | Kuzu nicht initialisiert | FALSCH. `_get_company_graph()` initialisiert ueber `conn.__enter__()`. | Erst Codepfad lesen und Zeile belegen, dann urteilen. |
| 2 | Graph-DB keine Commits | FALSCH. `execute_write()` committed automatisch. | Backend-API-Verhalten pruefen, bevor fehlende Commits behauptet werden. |
| 3 | `risk_score` keine Persistenz | ECHT. Score wurde nur geloggt, nicht gespeichert. | Persistenz mit DB-Abfrage beweisen. |
| 4 | Kein Error-Handling fuer Graph | UEBERTRIEBEN. `try/except` war bereits vorhanden. | Zwischen "fehlt" und "ist noch schwach" unterscheiden. |
| 5 | Graph-Traversal ohne Daten | ECHT. Leere Kuzu-DB ergibt leere Resultate. | Graph-Inhalt separat von Graph-Codefaehigkeit pruefen. |
| 6 | Schema-Migration `risk_score` fehlt | ECHT. Spalte existierte vorher nicht. | Schema per SQLite-PRAGMA oder Verify-Skript beweisen. |
| 7 | Config nicht weitergereicht | FALSCH. Flags waren in Dataclass, Parser und Constructor vorhanden. | Mapping Ende-zu-Ende pruefen, nicht aus fehlender Wirkung schliessen. |

## Bereits behauptete Fakten, die neu belegt werden muessen

Diese Punkte duerfen nicht als Wahrheit uebernommen werden. Sie gelten erst als
bewiesen, wenn der Agent Pfad, Command und echten Output im Audit-Report zeigt.

| Aussage | Mindestbeweis |
|---|---|
| Syntax Checks laufen durch | `python -m compileall ...` mit Output |
| Schema enthaelt `risk_score` | SQLite-PRAGMA oder Audit-Skript mit Spaltenliste |
| Schema enthaelt `last_news_check` | SQLite-PRAGMA oder Audit-Skript mit Spaltenliste |
| Schema enthaelt `baukultur_involved` | SQLite-PRAGMA oder Audit-Skript mit Spaltenliste |
| Schema enthaelt `impressum_url` | SQLite-PRAGMA oder Audit-Skript mit Spaltenliste |
| Graph-DB kann initialisiert werden | Offline-Test, keine Portalaufrufe |
| SQLite-Fallback findet Firmen via Geschaeftsfuehrer-Matching | Lokaler Test mit DB-Ausgabe |
| `risk_score` wird gespeichert | Testlauf plus DB-Abfrage, nicht nur Log-Ausgabe |
| Config Flags werden weitergereicht | Parser-, Dataclass- und Constructor-Beleg oder gezielter Test |

Wenn ein Punkt nicht belegbar ist, exakt so markieren:

```text
NICHT BEWIESEN
```

## Fehler, die DeepSeek nicht wiederholen darf

1. Keine alte Chat-Zusammenfassung als technische Tatsache behandeln.
2. Keine "7 Gaps geschlossen"-Story wiederholen, wenn nur 3 echte technische Luecken geschlossen wurden.
3. Keine Funktion als fehlend melden, bevor `rg` und relevante Dateien gelesen wurden.
4. Keine Persistenz behaupten, wenn nur Logs existieren.
5. Keine leeren Graph-Resultate als Traversal-Bug interpretieren, bevor Graph-Daten geprueft wurden.
6. Kein Error-Handling als "fehlt" bezeichnen, wenn `try/except` existiert.
7. Keine Config-Luecke behaupten, ohne Parser, Dataclass und Aufrufstelle zu pruefen.
8. Keine Live-Crawler, bezahlten APIs, Google-Sheets-Schreiblaeufe oder externen Workflows starten, nur um einen Audit zu beweisen.
9. Keine `.env`, `.env.example`, Credential-, Token-, Key- oder private Config-Dateien lesen, drucken, kopieren, zusammenfassen oder veraendern.
10. Keine neuen Dependencies einfuehren.

## Evidence-First Workflow

Der Audit muss in dieser Reihenfolge starten:

1. Repo-Struktur pruefen.
2. Naechste `AGENTS.md` lesen.
3. Relevante Dateien per `rg` finden.
4. Bestehende Tests und Skripte identifizieren.
5. Sichere Offline-Commands ausfuehren.
6. Falls ein Beweis fehlt: minimalen Audit-Test unter `scripts/_audit/` erstellen.
7. Report schreiben.

Jede technische Aussage braucht diese vier Felder:

| Behauptung | Beweis-Datei | Beweis-Befehl | Ergebnis |
|---|---|---|---|

Ohne echtes Ergebnis ist die Aussage nicht bewiesen.

## Sichere Start-Commands fuer Windows / PowerShell

Diese Commands sind als erste Audit-Schicht erlaubt, sofern keine Secrets gelesen
und keine externen Dienste kontaktiert werden:

```powershell
cd "D:\projects\HNI Leads\legal_osint_berlin"
rg --files -g "!**/.env*" -g "!**/*secret*" -g "!**/*token*" -g "!**/*key*"
rg "risk_score|last_news_check|baukultur_involved|impressum_url|enable_graph|include_negative_news" legal_osint_tracker scripts tests run_discovery_v3.py
python -m compileall legal_osint_tracker scripts run_discovery_v3.py export_to_sheets.py
```

Falls vorhanden und offline sicher:

```powershell
python scripts/health_check.py
python scripts/verify_schema.py
python scripts/test_graph_init.py
python scripts/test_gf_fallback.py
```

Falls diese Skripte fehlen, minimal unter `scripts/_audit/` anlegen. Die Skripte
muessen lesend oder lokal sicher sein und verstaendlichen Output erzeugen.

## Minimaler Audit-Report, den der naechste Agent liefern muss

```markdown
# Audit Report - HNI / Nobilis Lead System

## Kurzfazit
GO / PARTIAL GO / NO GO mit kurzer Begruendung.

## Was funktioniert bewiesen?
Tabelle mit Behauptung, Datei, Command und Output.

## Was war vorher falsch angenommen?
Die 4 falschen oder uebertriebenen Punkte aus dem korrigierten Gap-Status.

## Welche echten Luecken wurden geschlossen?
Die 3 echten Punkte: risk_score Persistenz, Graph ohne Daten, Schema-Migration risk_score.

## Was ist noch schwach?
Nur belegte Restprobleme. Keine Spekulation.

## Was kann ich jetzt selbst sehen?
Lokale DB-Inhalte, risk_score-Werte, last_news_check, Graph-Inhalt, Fallback-Treffer.

## Commands zum Nachpruefen
PowerShell-kompatible Commands mit erwartbarem Output.

## Phase 8 Empfehlung
Maximal 5 Aufgaben, Fokus Sichtbarkeit vor neuen Features.
```

## Phase-8-Leitplanken

Phase 8 ist kein Feature-Sprint. Phase 8 ist Sichtbarkeit.

Maximal diese Aufgaben empfehlen:

1. CLI- oder Dashboard-Report fuer Lead-Zaehler, Kontaktquoten, `risk_score`, Impressum, Graph-Verbindungen und Fallback-Treffer.
2. Graph-Daten sichtbar machen: leer oder befuellt, optional lokaler Seed aus SQLite, danach Beispielabfrage.
3. Google-Sheets-QA: Tabs, Zeilen, Spalten, UPSERT-Nachweis, aber keine Schreibaktion ohne Freigabe.
4. Risiko-Scanner pruefen: Persistenz von `risk_score`, Update von `last_news_check`, Verhalten bei RSS-Fehlern.
5. Regression-Tests fuer Schema, Risk-Score-Persistenz, Graph-Init, SQLite-Fallback und Config-Mapping.

## Stop-Kriterium

Wenn ein Beweis externe Portale, bezahlte APIs, Google-Sheets-Schreibzugriff,
Docker, Scraping oder Secrets benoetigt, muss der Agent stoppen und Freigabe
einholen. Ohne Freigabe darf er nur Offline-Alternativen dokumentieren.
