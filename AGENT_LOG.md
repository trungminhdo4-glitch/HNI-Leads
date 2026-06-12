
### 2026-06-12 01:30 - Push-Readiness-Checker (Fable 5)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Fable 5) |
| Task | feat(privacy): scripts/check_push_readiness.py (metadata-only Push-Gate gegen Wave-8-PII-Klassen) + 4 Tests; Ist-Stand: 0 Blocker, 35 ahead, manueller Private-Check bleibt Pflicht |
| Commit | `8558c3c` auf agent/fable5/20260612-hni-push-readiness |
| Ergebnis | OK: 202 passed / 1 skipped (79,7s); ECC Grade A 99/100; Bundle HNI-fable5-push-readiness.bundle verifiziert |

### 2026-06-12 02:35 - Insolvenz-Confidence-Gate (Fable 5)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Fable 5) |
| Task | feat(scoring): ConfidenceAggregator daempft Confidence bei insolvenz_flag (Lead-Qualitaet; insolvent != HNI-Kaeufer); konfigurierbar via settings.olf.insolvenz_penalty |
| Commit | `32f5c26` auf agent/fable5/20260612-hni-push-readiness |
| Ergebnis | OK: 205 passed/1 skipped; Push-Readiness 0 Blocker/38 ahead |
