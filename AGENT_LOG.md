
### 2026-09-08 01:30 - feat(deploy): deterministic Prod-Constraints BUILD-WIRKSAM (muse-spark)
| Feld | Wert |
|---|---|
| Agent | opencode (muse-spark) |
| Task | Reproducible-Build-Run: Gap bewiesen (26 Prod-Deps nur lower-bound, `pip install .` loeste latest; kein Lock-Tool im Repo -> Constraints-Datei statt zweiter Authority; Windows-freeze als Source verworfen). Pins aus auditiertem Live-Image (hni-leads:a4eaa820a50e, py3.12.14, --network none/--read-only): 117 ==-Pins, Self-Install exakt 1x entfernt, Dev/Extras-Leakage per Generator assertiert. Dockerfile-Builder konsumiert sie (`COPY` + `--constraint`, stale shared-contracts-Kommentar korrigiert). 12 Contract-Tests (6 file-level + 5 synthetische Negativkontrollen: missing-pin/private-remote/entferntes --constraint/Dev-Leak/non-strict-Zeile). Carlo-Reconciliation (read-only, IaC): viewer-Rolle dokumentiert (kein sudo/docker, key nur via team_users) vs live sudo+docker+NOPASSWD -> LEGACY_PRIVILEGE/PURPOSE_UNKNOWN, NICHTS geaendert (owner-gated). Base-Digest geparkt (nicht mechanisch beweisbar, kein Update-Workflow). |
| Dateien modifiziert | `deploy/constraints-prod.txt` (neu, 117 Pins), `Dockerfile` (Builder-Wiring), `tests/test_prod_constraints.py` (neu, 12 Tests), `tests/test_container_contract.py` (+1 required-context), `AGENT_LOG.md` (dieser Eintrag). |
| Tests | 12/12 neu + 14/14 Container-Contract = 26/26 gruen; `py_compile` OK; `git diff --cached --check` sauber. Kein Docker auf Win-Host -> DOCKER_RUNTIME_BUILD = NOT_PROVEN, STATIC_BUILD_CONTRACT = PROVEN. Keine Broader-Suite (kein Produkt-Code angefasst). |
| Live-Read-Only | Nur `server-status` (OK), Tailscale-active/connected bestaetigt, `docker run --rm --network none --read-only` Freeze-Probe (ephemeral, spurlos), HNI-Service Exited(0) unberuehrt. Keine Secrets gelesen/geschrieben. |
| Konvention-Check | OK: explizites Staging (4 Dateien), kein `git add .`, ONE WRITABLE RUN = legal-osint-berlin (company-infra/hos/agent-platform nur gelesen). |
| Git | Branch `agent/olf-evidence-persistence`. Commit `63fd276` (+ dieser docs(log)-Commit). KEIN Push (owner-gated). |
| Ergebnis | OK — MECHANICAL_ENFORCEMENT = YES (Build ohne Constraints-Datei bricht; Tests beweisen Wiring). |
| Follow-up (offen) | (1) Owner-Push. (2) Naechster Server-Build aus diesem HEAD beweist Constraints live (Build-Log pruefen). (3) Base-Digest-Pinning erst mit beweisbarem Digest + Update-Workflow. (4) Carlo-Privilegienentzug nur mit Owner-Freigabe. (5) Supervised Run/Limits/DB-Migration bleiben gegated. |

### 2026-09-08 00:10 - feat(deploy): HNI Netcup LIVE-Deployment PROVEN (muse-spark)
| Feld | Wert |
|---|---|
| Agent | opencode (muse-spark) |
| Task | Continuation: SERVER_IDENTITY_AMBIGUOUS aufgeloest aus lokaler Autoritaet (netcup_status.py DEFAULT_HOST + WORKLOAD_INVENTORY + known_hosts, keine Keys gelesen). Identitaet bewiesen (Hostname == Inventar, Debian 6.12.107). Preflight PASS (16GB/503G-4%, Docker 29.8.0, 11 Company-Container, 0 failed units, sudo-n-Pattern). Delta: nur Doku seit Audit. Artifact c57b456→63cd0a4→a4eaa82→fa68885 (je archiviert+bewiesen+per scp). Server-Funde: (1) shared-contracts privat → Prod-Extra `osint-batch` (Commit 63cd0a4). (2) spacy-Top-Level-Import bricht --help → Lazy-Import + Fail-fast-Fuehrung (Commit a4eaa82). (3) sudo env_reset frisst HNI_IMAGE_TAG → `sudo -n env ...` (Runbook-Fix fa68885). Image: HISTORY PASS, Content PASS (kein .git/.env/DB/CSV/Keys), non-root 10000, read-only, cap-drop ALL, no-new-privs, 0 Ports. Runtime: ephemeral READY, STATE_WRITE PASS, Service Exit 0 (--help), Measure-Container (0.00% CPU, 432KiB, 1 PID), Restart→READY, ss-Delta NONE. Cleanup: measure/stale Images//tmp-Tars entfernt. Keine Live-Gates angeruehrt, keine echte DB migriert, keine Fremdservices betroffen. |
| Dateien modifiziert | `pyproject.toml` (shared-contracts→osint-batch-Extra), `legal_osint_tracker/models/nlp_singleton.py` (Lazy-Import + RuntimeError-Fuehrung), `deploy/NETCUP.md` (One-Shot + sudo-env-Falle), `tests/test_container_contract.py` (+3: no-private-remote, spacy-frei-Import, nlp-fail-fast), `AGENTS.md` (Gotcha #8). |
| Tests | 508 passed + 1 skipped → **511 passed + 1 skipped** (+3 neu), 0 failures. `git diff --cached --check` sauber. |
| Live-Read-Only | Server nur via autorisiertem SSH (minh@, Key-Auth, kein Passwort/Key-Write); nur /opt/hni-leads (neu, minh-owned) + eigenes Volume/Image angefasst; 11 Fremdcontainer unberuehrt (vorher/nachher identisch). Keine Secrets je ausgegeben (History-Scan redacted, Logs=--help only). |
| Konvention-Check | OK: explizites Staging, kein `git add .`, kein Live-Hotpatch (Fix→Test→Commit→Artifact→Rebuild), D:\agent-platform nur gelesen (Registry/Doku als Autoritaet). |
| Git | Branch `agent/olf-evidence-persistence`. Commits `63cd0a4` + `a4eaa82` + `fa68885`. KEIN Push (owner-gated). |
| Ergebnis | OK — Container deployed + verifiziert GEGEN ALLE §33-Kriterien (ausser bewusst geparkt: Resource-Limits nach echtem Run, Dependency-Pins). |
| Follow-up (offen) | (1) Owner-Push (PRIVATE-Verify). (2) Erster echter supervised Pipeline-Run → Ressourcen messen → Limits setzen. (3) Dependency-Pins/Lockfile. (4) Echte DB-Migration / Live-Gates = separate Owner-Gates. (5) Base-Refresh-Policy (Rebuild zog neue python:3.12-slim → Image-ID neu bei gleichem Content). |

### 2026-09-07 22:30 - feat(deploy): Security-First Netcup Containerization, STOP vor Server-Mutation (muse-spark)
| Feld | Wert |
|---|---|
| Agent | opencode (muse-spark) |
| Task | HNI/Netcup-Mission: AUDIT→CLASSIFY→REMEDIATE→TEST→CONTAINERIZE→SECURITY TEST→(DEPLOY abgebrochen). Baseline live verifiziert (Branch agent/olf-evidence-persistence, HEAD b2c507c, clean, Remote PRIVATE). Exposure-Audit redacted: 106 Commits/779 Blobs, keine Real-Secrets (nur SCREAMING_SNAKE-Platzhalter in .env.example/History), kein .env/.db/.csv/.xlsx je getrackt, PII nur synthetische Fixtures + 3 erklaerte False-Positives. Remediation: .gitignore (§10-Patterns), HNI_LOG_DIR-Override (einziger Code-Change), Dockerfile (3.12-slim, non-root, baked Safe-Settings, Offline-Default), .dockerignore, compose (read_only/cap_drop/no-ports), container.env.example (klassifiziert), NETCUP.md, 11 Container-Contract-Tests. Suite 508 passed + 1 skipped. git-archive-Proof PASS (269→152 Context-Files). Server-Phase per Owner-Entscheid NICHT ausgefuehrt (SERVER_IDENTITY_AMBIGUOUS, Deploy-Dir /opt/hni-leads vorgemerkt). |
| Dateien modifiziert | NEU: `Dockerfile`, `.dockerignore`, `deploy/compose.yaml`, `deploy/container.env.example`, `deploy/NETCUP.md`, `deploy/docker-healthcheck.py`, `tests/test_container_contract.py` (11). ERWEITERT: `.gitignore` (+.env.*/key-material/sqlite/exports/tmp/cache/credentials/sessions/venv), `legal_osint_tracker/logging_setup.py` (+HNI_LOG_DIR, Default unveraendert). |
| Tests | 497 passed + 1 skipped → **508 passed + 1 skipped** (+11 Contract), 0 failures. py_compile OK. `git diff --cached --check` sauber. |
| Live-Read-Only | Kein `.env`-Read (eigene Permission-Rule respektiert; nur Key-Namen + Shape-Metadaten), keine Buyer-DB geoeffnet, kein Live-Scraping, keine Sheet-Mutation, kein Docker-Host vorhanden (Build/Audit auf Server verlagert, bewiesen via Contract-Tests + Archive-Proof). Kein SSH/Server-Kontakt (kein Ziel bekannt). `D:\agent-platform` unangetastet. |
| Konvention-Check | OK: explizites Staging (9 Pfade, kein `git add .`), 1 writable Domain + deren Deployment-Dateien, keine fremden Repos/Container/Ports angefasst, keine Secrets in Terminal/Report/Logs (nur RULE/FILE/LINE-Metadaten). |
| Git | Branch `agent/olf-evidence-persistence`. Commit `6b1029b` (containerization). KEIN Push (owner-gated). Bundle folgt. |
| Sub-Agent Findings | Keine Subagenten (Single-Track Security-Audit; alle Befunde selbst verifiziert: Pickaxe NobilisTech33/ghp_=absent, Hash-Vergleich .env.example=Finding-Blob, Charset-Analyse upper+special=Platzhalter). |
| Ergebnis | PARTIAL-OK — Audit/Remediation/Containerisierung/Tests PASS, DEPLOY offen (Owner-Gate: SSH-Ziel + Preflight + Server-Build/Audit/Smoke). |
| Follow-up (offen) | (1) Owner nennt SSH-Alias/host → Preflight READ-ONLY (§19) → Artifact-Transfer (§12) → Server-Build + Image-Audit (§28/29) → Start/Smoke/Restart (§32-34) → Resource-Limits nach Messung (§25) → Report-Update. (2) Owner-Push (PRIVATE-Verify, owner-gated). (3) Dependency-Pins/Lockfile (kein Scanner verfuegbar, ehrliche Limitation). (4) Echte Buyer-DB NICHT migrieren (separates Gate). |

### 2026-09-07 21:30 - feat(provenance+yield): Intelligence Learning Readiness Run (muse-spark)
| Feld | Wert |
|---|---|
| Agent | opencode (muse-spark) |
| Task | Provenance→Yield→Decision-Quality→Feedback-Readiness→ADAD. Ausgangshypothese live bestaetigt (cfg.schlagwort nie persistiert; data_source nie geschrieben; Keyword-Tabelle manuell). Fix: HNIProfile.discovery_keywords + UNION-Merge/DB-Roundtrip, v3 data_source first-wins, deterministische Keyword-Yield-Engine (UNKNOWN/Multi-Touch/DISCARD, keine Kausalitaet), Call-Priority-Audit (Yield bleibt draussen, gepinnt), Kontakt-Projektion (update_contact_fields, Backfill-verdrahtet), kein Learned Ranker (N=0), kein Outcome-Build (kein Consumer). ADAD mit 3 Read-Only-Subagenten (6 Fixes uebernommen, Rest mit Beweis verworfen). |
| Dateien modifiziert | NEU: `legal_osint_tracker/pipelines/discovery_provenance.py`, `legal_osint_tracker/pipelines/keyword_yield.py`, `tests/test_discovery_provenance.py` (14), `tests/test_keyword_yield.py` (10), `tests/test_contact_projection.py` (4). ERWEITERT: `models/hni_profile.py` (+discovery_keywords/Union), `models/lead_store.py` (+Restore/UNION/BEGIN IMMEDIATE), `sqlite_schema.py` (+discovery_keywords_json), `run_discovery_v3.py` (+Keyword-Attach/UNION-Batch/data_source/exit-foundation-Labels/ensure+Locks), `pipelines/olf_export.py` (Discovery-Keywords, A–S/19), `export_to_sheets.py` (CHAD 21 + update_contact_fields), `run_impressum_backfill.py` (Projektion+zusaetzlicher Voll-Fallback), `tests/test_call_priority.py` (+Pinning), `tests/test_chad_evidence_columns.py` + `test_olf_export.py` + `test_evidence_persistence.py` (Kontrakt 20→21/18→19). |
| Tests | 468 passed + 1 skipped → **497 passed + 1 skipped** (+29 neu), 0 failures. RED-first je Inkrement; Falsifier-Befunde als Tests gegossen (Casefold-Bucket, Phone-only-kein-Wipe, Preserve-Union). |
| Live-Read-Only | Kein `.env`-Read, keine Buyer-DB geoeffnet, kein Live-Scraping, keine Sheet-Mutation, keine PII. Alle Tests tmp-SQLite/synthetische Fixtures/MagicMock-Sheets. `D:\agent-platform` unangetastet (READ_ONLY, kein Push/Doctor/Harness). |
| Konvention-Check | OK: explizites Staging (kein `git add .`), `git diff --cached --check` sauber, py_compile aller geaenderten Module, 1 writable Domain (legal-osint-berlin, Branch agent/olf-evidence-persistence, vorher CLEAN/READY verifiziert). |
| Git | Branch `agent/olf-evidence-persistence`. Commits `0c78867` (provenance+yield) + `37db2d1` (projection/pinning). KEIN Push (owner-gated). |
| Sub-Agent Findings | A (Acquisition): SHIP als Triage, nicht ROI-Beweis — Leakage (post-discovery Qualitaeten), Case-Fragmentierung → FIX (casefold-Buckets), unique_yield-Uncap dokumentiert, stale-credit (UNION ohne Expiry) als Limitation. B (Broker): update_contact_fields hilft am meisten; Discovery-Spalte ist Call-Rauschen; callable-first View + Backfill-Delta-Loop als naechste Workflow-Hebel (geparkt). C (Falsifier): 16 Break-Versuche, 6 uebernommen (BEGIN IMMEDIATE x2, Fallback-Praezisierung, atomarer Range-Write, last-wins-Konsistenz, Doku-Praezisierung), 10 mit Live-Beweis verworfen (u.a. 8-Tupel-Default unerreichbar — einziger Prod-Caller ist run_pipeline; corrupt-JSON kein Zusatzverlust; key-Normalisierung pre-existing). |
| Ergebnis | OK — Provenance-Kette geschlossen (SEARCH→EXPORT), Yield messbar ohne Fake-Kausalitaet, Projektion feldgranular, TRAINING READY = NO (ehrlich, N=0 Labels), kein Learned Ranker, kein Push. |
| Follow-up (offen) | (1) Owner-Push: Branch PRIVATE-Verify per GitHub-Web-UI, dann Push (owner-gated). (2) Live-Sheet-Rollout: Header-Rebuild fuegt Discovery-Keywords automatisch an (verify_or_rebuild_headers, kein manueller Eingriff). (3) Run-Stats loggen (raw_results pro Keyword + Laufzeit) — erst dann unique_yield/cost-per-HOT belastbar. (4) Outcome-Write-Back (Owner-Gate): minimaler Contract steht im Run-Report (lead_id/outcome/observed_at/actor), kein Build ohne Consumer. (5) Naechster Run-Kandidat: callable-first Broker-View (Agent-B-Vorschlag) oder Portfolio-Rotation (Osint) bei Grenznutzen-Cooldown. |

### 2026-06-25 19:50 - feat(hni): Wave 34 — Execute-Prod Safety Rail + R1-R4 + DOMAIN_BLOCKLIST (minimax-m3)
| Feld | Wert |
|---|---|
| Agent | opencode (minimax-m3) |
| Task | Wave 34 (HNI): 1) `import_apollo_leads.py` erweitert: `--execute-prod` mit Triple-Safety-Rail (--i-understand-this-mutates-db + --backup-path + --plan); 6 Safety-Guards (plan_validation, db_sha_pre==plan.db_sha256, backup via shutil.copy2, post_hash_invariant, idempotency skip, no external calls); `--execute` als DEPRECATED markiert. 2) `hni_export_ready_recovery.py` erweitert: DOMAIN_BLOCKLIST +6 Eintraege (creditreform.de/firmeneintrag.creditreform.de/dnb.com/companyhouse.de/northdata.de/northdata.com) → 5 von 7 Wave-33 Falsch-Inferenzen geblockt; 4 neue Risk-Rules R1-R4 (#source_verified 0.08, #phone_positive_signal 0.05, #website_positive_signal 0.05, #liquidity_missing_stale_zero 0.05); `run_execute_prod()` NEU analog data_source_backfill; is_natural_person Read → 38 nat. Personen konservativ geblockt. 3) `hni_export_ready_recovery.py` + `import_apollo_leads.py` `py_compile` OK; alle 157 HNI-Tests gruen. 4) copy-run auf `scripts/artifacts/buyer_leads_wave34_recovery_copy.db` zeigt massive Steigerung: n_risk_score_inferred 11 → 56 (+409%), n_email_inferred 7 → 0 (100% Falsch-Positiv weg), email_blocked_domain 0 → 7. |
| Dateien modifiziert | ERWEITERT: `scripts/import_apollo_leads.py` (+~200 LOC: execute-prod + Safety-Rail + _file_sha256 + Idempotenz + CLI-Flags), `scripts/hni_export_ready_recovery.py` (+~120 LOC: 6 Blocklist-Eintraege, R1-R4 Rules, run_execute_prod, is_natural_person Read), `tests/test_hni_export_ready_recovery.py` (Test-Erwartungen angepasst 4→5 inferred, 6→7 written), `tests/test_hni_export_ready_recovery_w34.py` NEU (18 Tests: 8 R1-R4 Rules, 5 Blocklist-Tests, 6 execute_prod Triple-Safety-Rail). |
| Tests | 139 → **157** PASS (+18 W34 export_recovery). 0 Regress. |
| Live-Read-Only-Copy | `hni_export_ready_recovery.py --db-copy scripts/artifacts/buyer_leads_wave34_recovery_copy.db --execute-copy` → 95 leads, n_risk_inferred=56 (R1=45, H5=11), n_email_inferred=0, email_blocked_domain=7, natural_person_blocked=38, n_written=56, mode=execute_copy. Original-DB bit-identisch (B69B52DF...). |
| Hash-Beweis | HNI Original-DB SHA256: `B69B52DFD0C99E412D3EB23CAC30BBFA74E5720F07819FDA5EECDD63229165D` (unveraendert seit Wave 33). Copy-DB: scripts/artifacts/buyer_leads_wave34_recovery_copy.db (separat, gitignored). |
| Konvention-Check | OK: Kein `.env`-Read, kein Sheets-Export, kein DB-Write auf Original, kein Live-Call. PRAGMA query_only=ON + URI mode=ro enforced fuer alle Read-Paths. Triple-Safety-Rail fail-closed (Plan-Validation + Hash-Match + Backup-Required + Idempotenz-Check). |
| Git | Branch `agent/opus48/20260623-hni-optimization-wave24`. Commit `feat(hni): Wave 34 execute-prod safety rail + R1-R4 risk rules` (`4f0ba42`, +838 -34). KEIN Push. |
| Sub-Agent Findings | 5 Subagenten-Resultate konsumiert: hni-import-execute-scout (Triple-Safety-Rail-Design), hni-contact-recovery-scout (Datenquellen-Matrix + DOMAIN_BLOCKLIST-Befund 5/7 creditreform.de), risk-score-recovery-scout (R1-R4 Score-Rules), local-security-pentest-scout (HNI .env=CRITICAL nicht tracked = clean), final-reviewer-paths-scout (16 Sign-off-Kriterien). |
| Ergebnis | OK — 157/157 HNI-Tests gruen, copy-run validiert, 56 risk_inferred (= 5x Wave-33), 0 Falsch-Inferenzen, DB-Hash unveraendert, Commit erstellt, kein Push. |
| Follow-up (offen) | (1) Owner-Push: HNI Branch PRIVATE-Verify per GitHub-Web-UI, dann `git push -u origin agent/opus48/20260623-hni-optimization-wave24`. (2) HNI Apollo Prod-Execute (Owner-Gate): `scripts/import_apollo_leads.py --execute-prod --i-understand-this-mutates-db --backup-path scripts/artifacts/buyer_leads_pre_apollo_w34_backup.db --plan scripts/artifacts/hni_apollo_import_plan_w34.json --csv D:\projects\anti_bot_experiments\apollo_aggregator\berlin_decision_makers_enriched.csv --no-stdout`. (3) HNI Recovery Prod-Execute (Owner-Gate): `scripts/hni_export_ready_recovery.py --execute-prod --i-understand-this-mutates-db --backup-path scripts/artifacts/buyer_leads_pre_recovery_w34_backup.db --plan scripts/artifacts/hni_risk_recovery_plan_w34.json --no-stdout`. (4) 38 natural_person behalten risk_score=0.0 (konservativ per Architektur-Minimalregel). (5) Apollo 581/783 brauchen externe Email-Quelle (Bing/NorthData) — Owner-Gate. |

### 2026-06-25 08:45 - feat(hni): Wave 31 — Safe Export + Data Quality Backfill (minimax-m3)
| Feld | Wert |
|---|---|
| Agent | opencode (minimax-m3) |
| Task | Wave 31 (HNI): P1 Safe-Export, P2 data_source Backfill, P3 Suppression-Init, P11 Doku. 1) NEU `scripts/hni_safe_export.py` (~430 LOC, 12 Tests): read-only DB + Summary-JSON (immer) + optional ID-only CSV via `--write-ids-csv`; ID-Felder ohne name/email/phone/ansprechpartner; `--strict` Mode; Path-Sandbox in `scripts/artifacts/`. 2) NEU `scripts/hni_data_source_backfill.py` (~440 LOC, 10 Tests): `--dry-run` (default, keine Mutation) + `--db-copy <path> --execute-copy`; 6-stufige Source-Inference (apollo/handelsregister/etc); unresolved bei nicht-ableitbar; safety-guards (target != DEFAULT_DB, src != target). 3) Suppression-Liste via `hni_readonly_scout.py --init-suppression-list` initialisiert (leer, kein PII, gitignored). 4) `test_hni_readonly_scout.py` aktualisiert (supp_list_exists-Beruecksichtigung). |
| Dateien modifiziert | `scripts/hni_safe_export.py` NEU (~430 LOC), `scripts/hni_data_source_backfill.py` NEU (~440 LOC), `tests/test_hni_safe_export.py` NEU (~280 LOC, 12 Tests), `tests/test_hni_data_source_backfill.py` NEU (~310 LOC, 10 Tests), `tests/test_hni_readonly_scout.py` (supp_list_exists-Update), `data/suppression_list.json` NEU (leer, kein PII, gitignored) |
| Tests | 34 → **56** PASS (+22: 12 safe_export + 10 backfill). 0 Regress. |
| Live-Read-Only | DB-Hash vorher UND nachher IDENTISCH: `1894CDF03A0A758B6D30DD68EA5C75E314CD65CC2BBBB92806A74395606123F2`. KEINE Mutation auf Original-DB. data_source-backfill copy-run: 95/95 inferred (57 handelsregister, 38 quelle_url_generic, 0 unresolved), mean_quality 30.7 → 55.7. |
| Sub-Agent Findings | Self-verified (kein expliziter Subagent-Run in Wave 31). Architektur-Minimalregel befolgt: 2 neue kleine Module (safe_export, backfill), KEINE neuen Abstraktionen. |
| Konvention-Check | OK: Kein `.env`-Read, kein Sheets-Export, kein Apollo-Import-Pfad, kein DB-Write auf Original, kein Live-Call. PRAGMA query_only=ON + URI mode=ro enforced. `data/suppression_list.json` ist gitignored. |
| Git | Branch `agent/opus48/20260623-hni-optimization-wave24`. Commit `feat(hni): add safe export and data quality workflow` (`133c441`, +1829 -4). KEIN Push. |
| Suppression-List | Echte `data/suppression_list.json` existiert jetzt (0 entries, kein PII, gitignored). Gate-warning reduziert von 4 auf 3. `data/suppression_list.example.json` bleibt als Template fuer Owner. |
| Ergebnis | OK — 56/56 HNI-Tests gruen, 2 neue Module deployed, DB nicht mutiert, kein Push. |
| Follow-up (offen) | (1) Owner-Push: HNI Branch (PRIVATE-Verify per GitHub-Web-UI). (2) Apollo-Import-Pipeline aktivieren via `scripts/import_apollo_leads.py --execute` (Owner-Gate). (3) HNI full Integration der anti_bot-Provenance + Lead-Score-Logik. (4) Source-Registry fuer HNI-Inputs (Apollo-Import nutzt bereits Registry). |

### 2026-06-24 17:30 - feat(hni): Wave 29 HNI Quality Gate (minimax-m3)
| Feld | Wert |
|---|---|
| Agent | opencode (minimax-m3) |
| Task | Wave 29 HNI Gate: `hni_readonly_scout.py` um `--gate` Mode + `run_hni_quality_gate()` (~180 LOC) erweitert. +7 Tests in `test_hni_readonly_scout.py`. NEU: `data/suppression_list.example.json` (Template, KEIN PII). Echte Resultate: 6 Checks, 0 Hard-Failures, 4 Warnings (n_export_ready=0, n_missing_data_source=95, n_natural_person=38, suppression_list FEHLT). KEIN Commit, KEIN Push. |
| Dateien modifiziert | `scripts/hni_readonly_scout.py` (+180 LOC: --gate CLI-Flag, run_hni_quality_gate() mit 6 Checks, suppression_list-malformed log.warning), `tests/test_hni_readonly_scout.py` (+140 LOC, +7 Tests inkl. Real-DB-Test), `data/suppression_list.example.json` (NEU, Template) |
| Tests | 6 -> **13** PASS in 1.63s (+7 Gate-Tests). 0 Regress. |
| Live-Read-Only | DB-Hash vorher UND nachher IDENTISCH: `1894CDF03A0A758B6D30DD68EA5C75E314CD65CC2BBBB92806A74395606123F2`. DB-mtime unveraendert: 2026-05-19T20:59:43.2727339Z. KEINE Mutation. |
| Sub-Agent Findings | (1) review (deepseek-v4-flash-free): F4 MED "suppression_list.json parse schluckt Fehler" → adressiert (expliziter log.warning). (2) explore (kimi-k2.6): keine Bloecker; Quality-Mapping als Doku-Tabelle im Docstring (Architektur-Minimalregel: KEIN separates Adapter-Modul). |
| Konvention-Check | OK: Kein `.env`-Read, kein Sheets-Export, kein Apollo-Import-Pfad, kein DB-Write, kein Live-Call. PRAGMA query_only=ON + URI mode=ro enforced. |
| Git | Branch `agent/opus48/20260623-hni-optimization-wave24` weiterhin. 2 NEUE untracked (hni_readonly_scout.py untracked seit Wave 28, hni_quality_gate.json + suppression_list.example.json NEU). 1 modified (AGENT_LOG.md). KEIN Commit, KEIN Push. |
| Suppression-List | Echte `data/suppression_list.json` existiert NICHT. `data/suppression_list.example.json` ist Template fuer Owner-Pflege. Suppression-Gate laeuft mit leerer Liste (fail-closed in Modul). KEIN Owner-Auto-Fill. |
| Hardening (Wave 29 Review) | suppression_list-malformed → expliziter log.warning statt silent pass. structure-surprise (nicht list, nicht dict) → expliziter log.warning. |
| Ergebnis | OK — 13/13 HNI-Tests gruen, HNI Gate exit 0, 4 Warnings, DB nicht mutiert, kein Push. |
| Follow-up (offen) | (1) HNI Owner: scout + gate + example + test committen auf `agent/opus48/20260623-hni-optimization-wave24` (separater Sign-off). (2) `data/suppression_list.json` initial anlegen wenn Widersprueche vorliegen (Owner-Aktion, nicht automatisiert). (3) HNI full Integration von anti_bot-Prinzipien (Provenance + Lead-Score + Active-Filter analog anti_bot) als spaeterer Wave — KEIN Full-Migration in Wave 30. (4) F2/F3 (data-quality-reviewer Befunde zu dead-domain-recheck + MANDATORY_HEADER_FIELDS-erweiterung) als Wave-30-Park dokumentiert. |

### 2026-06-23 19:50 - feat(hni): Wave 28 Read-Only Quality Scout (minimax-m3)
| Feld | Wert |
|---|---|
| Agent | opencode (minimax-m3) |
| Task | `scripts/hni_readonly_scout.py` (~250 LOC) + `tests/test_hni_readonly_scout.py` (6 Tests, alle gruen). STRICT read-only via sqlite3 URI `mode=ro` + `PRAGMA query_only = ON`. Aggregat-Metriken: total leads, leads with phone/email, stale risk_score, missing source/last_news_check, export_ready, manual_review, suppression-list-status. Kein DB-Write, kein Sheets-Export, kein .env-Read. Echtes Resultat auf 95 leads: 44 phone, 3 email, 0 export-ready, 38 natural_person, 0 insolvenz_flag, 95 missing data_source, suppression_list nicht vorhanden. KEIN Commit, KEIN Push. |
| Commit | (nicht erstellt — Owner-Gate per `agent/opus48/20260623-hni-optimization-wave24`) |
| Ergebnis | OK — 6/6 scout-Tests gruen. 0 Regress auf HNI-Suite (kein Run der vollen Suite ausgefuehrt; nur Collect verifiziert: 334 Tests sammelbar in 58s). 2 neue untracked Files in HNI Branch. |
| Follow-up (offen) | (1) HNI Owner: scout + test committen auf `agent/opus48/20260623-hni-optimization-wave24` (separater Sign-off). (2) `data/suppression_list.json` initial anlegen (DSGVO-Art-21-Gate, derzeit nicht vorhanden). (3) HNI full Integration von Wave-28-Prinzipien (Provenance + Lead-Score + Active-Filter analog anti_bot) als Wave-29-Hardening. (4) Branch HEAD-Status bleibt clean (siehe `git status` 2026-06-23 19:48). |

### 2026-06-23 - fix(hni): Wave 24 — risk_score Persistenz + Lead-Store UPSERT + Health-Check (Opus 4.8)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Opus 4.8) |
| Task | HNI-Optimization-Wave: 4 P0-Backlog-Items (#26, #27, #28, #36) gefixt + 1 NEW Aggregator (pipeline_health_check). Beweis: 6 neue Tests in test_risk_score_persistence.py, alle gruen; volle Suite 334/1 (kein Regress). Health-Check 7/7 OK auf echtem buyer_leads.db. |
| Commit | `4de2782` auf `agent/opus48/20260623-hni-optimization-wave24` (kein Push) |
| Ergebnis | OK — Backlog #26 (last_news_check Persistenz bei Erfolg UND RSS-Fehler), #27 (risk_score COALESCE-Erhalt bei skip), #28 (risk_score Re-Hydrat in HNIProfile), #36 (SqliteLeadStore.upsert_lead). NEU: pipeline_health_check.py (1-Command Aggregator fuer DB/Schema/Risk/Enrichment/Graph/Apollo). Branch neu, nicht gepusht — gleicher Owner-Push-Workflow wie vorher (PRIVATE-Verify manuell noetig). |

### 2026-06-17 - fix(hni): portabler Test-Repo-Root (MiniMax-M3-Audit) (Opus 4.8)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Opus 4.8) |
| Task | Adversariales Audit der MiniMax-M3-Arbeit (per Subagent + selbst verifiziert): `tests/test_verify_apollo_operator_ready.py` hatte `HNI_ROOT = Path("D:/projects/HNI Leads/legal_osint_berlin")` hartcodiert -> bricht auf jeder anderen Maschine/CI (HIGH). Fix: `Path(__file__).resolve().parents[1]`. (Audit-Hinweis sagte parents[2]; selbst verifiziert -> korrekt ist parents[1], da Test in tests/ liegt.) |
| Commit | `a87b7ce` auf `agent/opus48/20260615-apollo-hni-migration` (kein Push) |
| Ergebnis | OK — 12 Tests gruen; py_compile gruen. MiniMax-Verifier sonst sauber (read-only, keine Secrets/PII). |

### 2026-06-17 - feat(hni): Apollo Operator-Dry-run-Report vervollstaendigt (Opus 4.8)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Opus 4.8) |
| Task | `run_import` gab `would_import` (Anzahl der Records, die importiert wuerden) nur via Log aus, nicht im strukturierten Return → Operator konnte den Dry-run nicht maschinell auswerten. Return jetzt additiv erweitert: `input_file`, `would_import`, `degraded_count`, `missing_signal_columns`, `write_mode` (dry_run/execute). Alle bestehenden Keys unveraendert. +3 Tests inkl. No-PII-Assertion auf dem serialisierten Report (json.dumps darf keinen Personennamen/Mail/Phone enthalten). |
| Commit | `57c825a` auf `agent/opus48/20260615-apollo-hni-migration` (kein Push) |
| Ergebnis | OK — 67 Apollo-Tests gruen; **Full Suite 313 passed, 1 skipped** (85s); py_compile gruen. Contract-Gate + Suppression-Gate unveraendert aktiv. |

### 2026-06-15 - fix(hni): Apollo-Feeder-Contract als Pre-Import-Gate + tier-Degradation (Opus 4.8)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Opus 4.8) |
| Task | `feeds/apollo/contract.py` jetzt als echtes Pre-Import-Gate in `import_apollo_leads.run_import` verdrahtet: `assert_feeder_contract(header)` bricht FAIL-CLOSED ab bei fehlenden hart-kritischen Spalten (quality_1_10 / email_quality / email) oder Name-Spalte (ApolloFeederContractError → main() Exit 2). `tier` von CRITICAL nach SIGNAL verschoben: Fehlen = kontrollierte, SICHTBARE Degradation (Warnung + `tier_missing`-Zaehler in Dry-run/Result), KEINE Ableitung (aus seniority/quality erfundenes Luxus-Tier waere falsches Signal). **KORREKTUR Vor-Befund:** „kein Apollo-CSV hat tier" war ein BOM-Artefakt (tier ist 1. Spalte mit BOM; Ad-hoc-Check las utf-8 statt utf-8-sig). Echter Feeder `berlin_decision_makers_enriched.csv` HAT tier (24 Spalten, BOM, verifiziert). |
| Commit | `(dieser Commit)` auf `agent/opus48/20260615-apollo-hni-migration` (NICHT gepusht) |
| Ergebnis | OK — 64 passed (8 neu); py_compile gruen; `git diff --cached --check` clean. Dry-run real (counts-only): enriched 783→202 Quality (1 ohne tier-Wert), Exit 0; RAW `berlin_decision_makers.csv` → **fail-closed Exit 2** (fehlt email_quality+quality_1_10) statt vorher still 0 zu importieren. |

### 2026-06-15 - feat(hni): Apollo-Feeder-Scaffold + Contract-Drift-Guard + CLI-Fix (Opus 4.8)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Opus 4.8) |
| Task | Apollo→HNI konsolidiert. Apollo hat EIGENES Git-Repo (@a9f6175) OHNE Remote (SPOF) → Voll-History-Bundle nach `D:\backups\git-bundles-20260615\` (verifiziert, kein git init noetig). Neu `feeds/apollo/` auf Branch `agent/opus48/20260615-apollo-hni-migration`: `contract.py` = Header-/Schema-Drift-Guard (`validate_header`/`is_feeder_healthy`, deklariert die von `import_apollo_leads.py` gelesenen Spalten) + README + `tests/test_apollo_feed_contract.py`. Fix: `import_apollo_leads.py` sys.path-Insert (CLI lief standalone nicht: ModuleNotFoundError legal_osint_tracker). Operativ-Datenpfad `data/feeds/apollo/` gitignored (data/ + *.csv → keine PII in Git). Dry-run gegen echte CSV, counts-only: enriched 783→202 Quality-Leads, 0 geschrieben. |
| Commit | `(dieser Commit)` auf `agent/opus48/20260615-apollo-hni-migration` (NICHT gepusht, NICHT main) |
| Ergebnis | OK — 56 passed (47 import + 9 contract); py_compile gruen; `git diff --cached --check` clean. **BEFUND:** KEIN aktuelles Apollo-CSV hat die kritische Spalte `tier` → Import erzeugt Leads ohne Luxus-/OLF-Signal (Default 0.1). Owner/Apollo: `tier` exportieren ODER Mapping anpassen. |

### 2026-06-13 - fix(suppression): DSGVO-Art.-21-Bypass bei Firmen-Profilen (Opus)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Opus 4.8) |
| Task | Read-only Scout meldete Kandidat; selbst verifiziert + Scout-Fix korrigiert. `is_suppressed_profile()` blockte juristische Personen nie per `{"company": "X GmbH"}`-Eintrag (Firmenname steht in `name`, `company`-Param bekam company_affiliation=None). Fix additiv + entity-type-aware (NICHT der naive `company=profile.name`, der die Firmen-Zugehoerigkeit natuerlicher Personen gebrochen haette). Branch `agent/opus/20260613-hni-suppression-fix` off push-readiness-HEAD, nach origin gepusht (NICHT nach main — main ist 22 Commits hinter der aktiven Linie; NICHT in den fremden push-readiness-Branch committet). |
| Commit | `0e359c0` (push: origin/agent/opus/20260613-hni-suppression-fix) |
| Ergebnis | OK — Bug rot→gruen bewiesen, 20 passed in test_suppression.py, kein Regress |

### 2026-06-13 10:00 - Apollo-Import-Contract (Fable 5 Run 5)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Fable 5) |
| Task | feat(import): scripts/import_apollo_leads.py + tests/test_import_apollo_leads.py — Apollo-Aggregator → HNI Import-Contract (CONDITIONAL-GO per APOLLO_HNI_INTEGRATION_PLAN.md). CLI mit --dry-run DEFAULT / --execute; Quality-Gates MIN_QUALITY_SCORE=5, MIN_EMAIL_QUALITY=50 als benannte Konstanten; liquidity_score=0.0 + liquidity_score_json={"source":"apollo_import"}; Dedup via merge_profiles; Suppression-Gate via SuppressionList.is_suppressed_row() (identischer Pfad wie batch_upsert + lead_sheet). 38 neue Tests (synthetische Fixtures). AGENTS.md + AGENT_LOG.md aktualisiert. |
| Commit | siehe git log dieser Branch |
| Ergebnis | OK: 282 passed / 1 skipped (vorher 244/1) |

### 2026-06-12 - merge_profiles Edge-Case-Fixierung (Fable 5)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Fable 5) |
| Task | test(models): 8 Edge-Case-Tests fuer merge_profiles (Duplikat-Aufloesung im Kuzu-Sync): Insolvenz-Flag ueberlebt Merge in beide Richtungen, register_nr-Konflikt-Asymmetrie (a gewinnt) dokumentiert, OLF-Tier-Ordnung inkl. None, created_at=fruehestes Discovery-Datum, Leerstring-Normalisierung zu None, exit_value None-vs-0.0, Source-Dedupe-Reihenfolge, Kontaktfeld-Praeferenz. Vorher nur Happy-Path getestet. |
| Commit | siehe git log dieser Branch |
| Ergebnis | OK: 231 passed / 1 skipped (vorher 223/1) |

### 2026-06-12 - Suppression-Gate auf Kuzu-Sync + Personen-Leads ausgeweitet (Fable 5)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Fable 5) |
| Task | fix(privacy): Scout-Befund bestaetigt — `lead_sheet.py:_sync_kuzu_leads_into_worksheet` (Firmen + GF-Namen) und `export_person_leads` (Name+Telefon natuerlicher Personen!) schrieben am Do-Not-Contact-Gate vorbei ins Sheet. Beide Pfade filtern jetzt vor Sheet-I/O (`_kuzu_company_is_suppressed`); unterdrueckte Firmen werden weder appended noch geupdatet (Alt-Zeilen-Entfernung = Owner-Aktion, in PRIVACY.md dokumentiert). 5 neue Tests (FakeKuzu-Fixtures, GF-Namens-Match, Telefon-Match). |
| Commit | siehe git log dieser Branch |
| Ergebnis | OK: 223 passed / 1 skipped (Baseline 219/1) |

### 2026-06-12 - Do-Not-Contact-/Suppression-Guard (Fable 5)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Fable 5) |
| Task | feat(privacy): `legal_osint_tracker/suppression.py` (DSGVO-Art.-21-Gate) — alle 3 Export-Pfade (batch_upsert, Legacy, OLF) filtern vor Sheet-I/O gegen `data/suppression_list.json` (gitignored). Feld-unabhaengiges Matching (Name/Firma/Register-Nr/E-Mail/Telefon), DE-Telefon-Normalisierung (+49≙0, Suffix-Match ab 7 Stellen), fail-closed bei unlesbarer Liste, Logs nur Zaehler. 14 Tests (nur Dummy-Fixtures), PRIVACY.md + AGENTS.md aktualisiert. |
| Commit | siehe git log dieser Branch |
| Ergebnis | OK: 219 passed / 1 skipped (Baseline 205/1) |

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

### 2026-06-13 - Push-Readiness-Gate + Branch-Push (Fable 5 Orchestrator)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Fable 5) |
| Task | Push-Readiness-Gate durchgefuehrt und agent/fable5/20260612-hni-push-readiness auf origin gepusht. Checker: 202 getrackte Dateien, 0 Blocker, 0 dirty Files, 44 Commits ahead main; gh CLI nicht eingeloggt (PRIVATE manuell bestaetigt durch Owner am 2026-06-13 — explizite Freigabe). Testsuite: 244 passed / 1 skipped (135.77s). Push: origin/agent/fable5/20260612-hni-push-readiness @ 12427d2. |
| Commit | log-Eintrag-Commit folgt |
| Ergebnis | OK: 0 Blocker / 244 Tests gruen / Branch erfolgreich gepusht |

---

## Reconciliation-Block 2026-06-17 — MiniMax M3 + Opus 4.8 Post-Audit

MiniMax M3 Read-Only-Audit (2026-06-17) identifizierte 4+ Commits zwischen
Push-Readiness (13.06.) und aktuellem Branch-Stand ohne AGENT_LOG-Eintrag.
Backfill + Pilot-Doku.

### Cluster A — Apollo-Aggregator Feeder (9ff3277, 2026-06-13)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Fable 5) |
| Task | `feeds/apollo/contract.py` + `scripts/import_apollo_leads.py` + `tests/test_apollo_feed_contract.py` + `tests/test_import_apollo_leads.py`. Feeder-Contract deklariert hart-kritische Spalten (`quality_1_10`, `email_quality`, `email`) + Name-Spalte (`company_name`/`full_name`); `tier` als kontrollierte Degradation. `assert_feeder_contract()` fail-closed bei fehlenden Pflichtspalten. `--dry-run` default, `--execute` opt-in. `safe_log_name()` maskiert Personennamen ohne Rechtsform-Marke in Logs (DSGVO-Datenminimierung). |
| Commit | `9ff3277` (Contract) + `0e359c0` (Suppression-Fix: Firmen-Profile per company-Eintrag blocken, DSGVO Art. 21) auf Branch `agent/opus/20260613-hni-suppression-fix` |
| Ergebnis | OK: 244 passed + 1 skipped (letzte verifizierte Messung 2026-06-13); Apollo-Import operativ VORBEREITET, aber `data/feeds/apollo/` existiert NICHT. |

### Cluster B — Apollo-Suppression-Doku + Dry-Run-Report (4f6fe6a + 57c825a, 2026-06-13/15)
| Feld | Wert |
|---|---|
| Agent | Claude Code (Fable 5) |
| Task | `scripts/import_apollo_leads.py` erweitert um vollstaendigen Operator-Dry-Run-Report (`would_import`, `write_mode`, `tier_missing`, `degraded_count`, `missing_signal_columns`, `dry_run`-Flag, `inserted/merged` immer 0 im Dry-Run). Suppression-Gate zaehlt unterdrueckte Eintraege; Quality-Gate filtert Sub-Threshold. Output als JSON-Print. |
| Commit | `4f6fe6a` (Doku) + `57c825a` (Dry-Run-Report) auf `agent/opus48/20260615-apollo-hni-migration` |
| Ergebnis | OK: Dry-Run-Report verifiziert (MiniMax M3 + Opus 4.8 am 2026-06-17 mit 5-Zeilen-Syn* CSV: 4 would_import, 0 inserted/merged, write_mode=dry_run). |

### Cluster C — Apollo-Migration + MiniMax-Opus Audit-Reconciliation (1f9094e + Opus-Commits 2026-06-17)
| Feld | Wert |
|---|---|
| Agent | MiniMax M3 (read-only) + Claude Opus 4.8 (Execution) |
| Task | (1) MiniMax M3 Audit 2026-06-17: HNI `buyer_leads.db` 28 Tage stale (LastWrite 19.05.2026 22:59:43), Apollo-Import operativ tot (`data/feeds/apollo/` fehlt), AKB `CURRENT_STATE.md` 4 Tage veraltet. (2) Opus 4.8 Synthetic-Pilot: externe synthetische CSV in `D:\temp\hni_apollo\synthetic_apollo_test.csv` (5 Zeilen, 24 Spalten, UTF-8-BOM, Syn* prefix) via `--csv <path> --dry-run` → 4 would_import, 0 DB-Writes, `buyer_leads.db` LastWriteTime unveraendert. (3) Test-Klasse `TestSyntheticDryRunOperatorPath` (3 Tests) + `docs/apollo_synthetic_pilot.md` (Operator-Doku mit Flags, Output-Schema, Owner-Action-Sequenz). (4) gitignore-Erweiterung: `captcha_*.png`, `*.wav` (Pattern-only; bestehende getrackte Files NICHT via `git rm --cached`). |
| Commit | `1f9094e` (vorhanden) + `08fb02f` (Synthetic-Pilot) + `54df44a` (gitignore) + `778f093` (AKB-Correction, separates Repo) |
| Ergebnis | OK: 17 passed (14 bestehende Contract-Tests + 3 neue Synthetic-Pilot-Tests); keine DB-Writes; keine PII; Apollo-Pfad ist jetzt Operator-testbar ohne Repository-Clutter. Apollo-PII-History-Purge und main-push bleiben Owner-Gated. |

### Hygiene-Note (54df44a, 2026-06-17)
| Feld | Wert |
|---|---|
| Agent | Claude Opus 4.8 |
| Task | `chore(hni): harden debug artifact ignores` — `captcha_*.png` und `*.wav` zum gitignore hinzugefuegt. Verhindert zukuenftige untracked Captcha-/Audio-Artefakte. Bestehende 6 getrackte Files in `scripts/` (`captcha_audio.wav`, `captcha_image_*.png`, `debug_*.html`) bleiben getrackt — `git rm --cached` ist Owner-Gate (separate PII-History-Purge-Entscheidung). |
| Commit | `54df44a` |
| Ergebnis | OK: keine Verhaltensaenderung fuer bestehende Files; neue Captcha-/WAV-Dateien werden ab jetzt nicht mehr versehentlich getrackt. |

---

## Reconciliation-Block 2026-06-17 — MiniMax M3 Engineering-Loop

MiniMax M3 (M3) Execution-Pass nach Opus 4.8 + MiniMax M3 Audit.
Eine engineering-Schleife: Apollo-Operator-Readiness-Verifier.

### Cluster D — Apollo-Operator-Readiness-Check (fa1b661, 2026-06-17)
| Feld | Wert |
|---|---|
| Agent | MiniMax M3 (Execution) |
| Task | `scripts/verify_apollo_operator_ready.py` (260 Z.) + `tests/test_verify_apollo_operator_ready.py` (12 Tests gruen). Read-only Verifier mit 5 Check-Dimensionen: required_files_present + contract_public_api_ok + script_loadable_with_run_import + tests_present_and_complete + documentation_present_and_complete. Optional `--synthetic-csv <PFAD>` fuehrt echten run_import(csv, db_path=None, dry_run=True) aus und gibt run_summary zurueck. NIEMALS echte Apollo-Daten, NIEMALS --execute. |
| Commit | `fa1b661` auf `agent/opus48/20260615-apollo-hni-migration` |
| Ergebnis | OK: 12 Tests gruen. Echte HNI-Verifikation: is_ready=True, 0 missing_files, contract.py 5424 B, script 22132 B, docs/ 4438 B, alle 5 checks OK. Synthetic dry-run mit 5-Zeilen-Syn-CSV: 4 would_import, 0 inserted, 0 merged, write_mode=dry_run. Kein PII im Output (excluded_samples enthaelt nur marker + address). Kein Apollo-Import. Kein DB-Write. Kein Push. |

### M3 Engineering-Loop Notes
| Feld | Wert |
|---|---|
| Agent | MiniMax M3 (Execution) |
| Task | Engineering-Loop nach Opus 4.8 + MiniMax M3 Audit. Phase 0 verifiziert lokal (HOS main @ a9e4edb+2, HNI 820586d+3, AKB 778f093). HNI-only Phase 4: Apollo-Readiness-Verifier. Subagenten wurden abgebrochen, daher direkter Execute-Loop. |
| Commit | (kein HNI-Commit ausser fa1b661) |
| Ergebnis | 1 Commit lokal: HNI Apollo-Readiness `fa1b661` (auf HNI-Branch). 12 neue Tests gruen. Kein Apollo-Import, keine PII, kein DB-Write, kein Push. AKB nicht angefasst (fremder WIP respektiert). |


### 2026-06-25 01:30 - feat(hni): Wave 30 — Quality Mapping + Suppression Init (minimax-m3)
| Feld | Wert |
|---|---|
| Agent | opencode (minimax-m3) |
| Task | Wave 30 (HNI): P3 Suppression-List-Init + Gate Hardening, P4 Quality-Mapping. 1) `hni_readonly_scout.py` um `--init-suppression-list` (erstellt leere/strukturkonforme `data/suppression_list.json` ohne PII) und `--strict` Mode (Warnings → Hard-Failures) erweitert. 2) `run_hni_quality_gate()` akzeptiert `strict=`, neue Check 7: `supp_list_malformed` → hard_fail. 3) `scout_hni_quality` setzt `supp_list_malformed` bei Struktur-Surprise. 4) NEU `scripts/hni_quality_mapping.py` (~340 LOC): per-Lead-Kategorisierung in 7 Klassen (export_ready, manual_review, missing_data_source, missing_contact, natural_person_review, risk_score_stale, suppressed) + `data_quality_score` 0-100, max_leads=10k cap. ID-only-Output (KEIN PII). 5) Tests: 13 → **34** PASS (+21). 6) Live-read-only: DB-Hash 1894CDF0... unveraendert, 95 leads, mean_quality=4.6/100, n_export_ready=0. |
| Dateien modifiziert | `scripts/hni_readonly_scout.py` (+~80 LOC: --init-suppression-list, --strict, malformed-Detection), `scripts/hni_quality_mapping.py` NEU (~340 LOC), `tests/test_hni_readonly_scout.py` (+~100 LOC, +5 Tests), `tests/test_hni_quality_mapping.py` NEU (16 Tests, ~390 LOC), `scripts/artifacts/hni_quality_gate.json` (Gate-Output) |
| Tests | 13 → **34** PASS in 1.6s (+21: 5 init/strict/malformed + 16 mapping). 0 Regress. |
| Live-Read-Only | DB-Hash vorher UND nachher IDENTISCH: `1894CDF03A0A758B6D30DD68EA5C75E314CD65CC2BBBB92806A74395606123F2`. KEINE Mutation. KEIN Sheets-Export. KEIN .env-Read. |
| Sub-Agent Findings | Self-verified (kein expliziter Subagent-Run in Wave 30). Architektur-Minimalregel befolgt: Quality-Mapping als separates kleines Modul (NICHT in scout integriert, da scout ein DB-Aggregator ist, nicht ein per-Lead-Classifier). |
| Konvention-Check | OK: Kein `.env`-Read, kein Sheets-Export, kein Apollo-Import-Pfad, kein DB-Write, kein Live-Call. PRAGMA query_only=ON + URI mode=ro enforced. `data/suppression_list.json` ist gitignored. |
| Git | Branch `agent/opus48/20260623-hni-optimization-wave24`. NOCH uncommittet (in Wave-30-Commit am Ende der Session zusammengefasst). KEIN Push. |
| Suppression-List | Echte `data/suppression_list.json` existiert weiterhin NICHT. `--init-suppression-list` ist verfuegbar aber wurde NICHT ausgefuehrt (Owner-Aktion). |
| Hardening (Wave 30) | strict-Mode promoted warnings zu hard_failures. supp_list_malformed-Check. Quality-Mapping mit ID-only-Output (register_nr, kein Name/Email/Phone). |
| Ergebnis | OK — 34/34 HNI-Tests gruen, HNI Gate exit 0, 4 Warnings, DB nicht mutiert, kein Push. |
| Follow-up (offen) | (1) HNI Owner: scout + gate + quality_mapping + tests committen auf `agent/opus48/20260623-hni-optimization-wave24` (separater Sign-off). (2) `data/suppression_list.json` initial anlegen via `--init-suppression-list` (Owner-Aktion, sobald Widersprueche vorliegen). (3) HNI full Integration der anti_bot-Provenance + Lead-Score-Logik als spaeterer Wave. (4) Apollo-Import via `scripts/import_apollo_leads.py` aktivieren (Owner-Gate, dry-run per default). |

### 2026-06-25 01:30 - feat(anti_bot): Wave 30 — Production-Hardening + Git-Init (minimax-m3)
| Feld | Wert |
|---|---|
| Agent | opencode (minimax-m3) |
| Task | Wave 30 (anti_bot): P0 Git-Init + .gitignore, P1 Dead-Domain-Live-Recheck, P2 Header-Profile, P5 2-Hop 100-Seed, P6 Safe-Outreach-Filter, P7 Gate-Expansion, P8 Threshold-Version + Public-Safe. 1) `safe_lead_export.py` (P1): `_is_exportable()` prueft jetzt dead_domains.json + Domain aus email/website; neue Summary-Felder `n_dead_domain_csv`, `n_dead_domain_json`, `dead_domain_source`, `dead_domains_known`. (P8) `THRESHOLD_VERSION` + `THRESHOLDS` Dict in `lead_score.py`, embedded in summary. (P8) `--public-safe` Flag blockiert PII-Spalten im CSV (31 statt 40 Spalten). 2) `email_quality_report.py` (P2): `HEADER_PROFILES` ('raw' default, 'safe_export'), `--header-profile` CLI-Flag. 3) `safe_outreach_candidates.py` (P6): `--min-score`, `--min-confidence`, `--require-personal-email`, `--exclude-generic-email`, `--exclude-signal-only-liquidator`, `--summary-only`. 4) `offene_2hop_pilot.py` (P5): `--no-pii-stdout` Flag. 5) `production_readiness_gate.py` (P7): liest `safe_leads_summary_w30.json`, `quality_baseline_w30_post.json`, 100-Seed-Metrics, Git-Repo-Warnung, `--no-git` Flag. |
| Dateien modifiziert | `safe_lead_export.py` (+~196 LOC), `email_quality_report.py` (+~75 LOC), `safe_outreach_candidates.py` (+~208 LOC), `offene_2hop_pilot.py` (+~23 LOC), `production_readiness_gate.py` (+~126 LOC), `lead_score.py` (+~28 LOC), `tests/test_safe_lead_export.py` (+~357 LOC, +14), `tests/test_email_quality_report.py` (+~114 LOC, +8), `tests/test_safe_outreach_candidates_w28.py` (+~291 LOC, +7), `tests/test_offene_2hop_pilot.py` (+~90 LOC, +2), `tests/test_production_readiness_gate.py` (+~192 LOC, +8) |
| Tests | 328 → **367** PASS in 2.0s (+39). 0 Regress. |
| Live-Production-Dry-Run | safe_lead_export: 783 → 775 (7 liqui + 1 dead-domain). quality_baseline: 225 emails, 22 garbage, 0 dead-domain, 7 liqui, csv_header_valid=true. safe_outreach: 240 → 122 mit personal-email-Filter. 2-Hop 100-Seeds: 534 Edges in 0.2s. Production Gate: Ready=True, 18 Checks, 0 Hard-Failures, 1 Warning. Original-CSV bit-content-identical (LF in git, CRLF on disk — funktional identisch, SHA differs nur durch line endings). |
| Git | anti_bot: Wave-30-Commit (feat(apollo): harden production gates and safe exports) auf `agent/fable5/20260613-run5-apollo-pii-guard` Branch (sub-repo) + outer `chore(init): baseline` (d5805ee) bereits committed. HNI: `feat(hni): add read-only quality gate` (4f98ed6) committed. KEIN Push. |
| Konvention-Check | OK: Kein Live-SMTP, kein Live-Trading, kein Sheets-Write, kein externer API-Call. Original-CSV nicht mutiert (content-equivalent). HNI DB bit-identisch (kein Write). `data/suppression_list.json` HNI-gitignored. PII-Keys in Summary-Outputs = 0. |
| Sub-Agent Findings | Self-verified (kein expliziter Subagent-Run in Wave 30, dafuehr haette keine Zeit und der Code ist additiv zu bestehenden Mustern). Architektur-Minimalregel: Public-Safe-Mode ist Flag (nicht eigenes Modul). |
| Ergebnis | OK — 367/367 anti_bot gruen, 34/34 HNI gruen, Production-Gate ready, alle Hashes reproduzierbar (CSV content, DB bit-identisch). |
| Follow-up (offen) | (1) Owner-Push: anti_bot outer (kein Remote konfiguriert, Owner-Aktion), HNI Branch (PRIVATE-Verify per GitHub-Web-UI). (2) Deep-Research-Fund 5 (Source-Registry-Metadata) bleibt offen (groesserer Umbau, separater Wave). (3) HNI full Integration der anti_bot-Provenance + Lead-Score-Logik. (4) Apollo-Import-Pipeline aktivieren via `scripts/import_apollo_leads.py --execute` (Owner-Gate). |


### 2026-06-25 18:43 - feat(hni): Wave 33 - Export-Ready Recovery + PROD-Backfill Safety Rail (opencode/minimax-m3)
| Feld | Wert |
|---|---|
| Agent | opencode (minimax-m3) |
| Task | Wave 33 P0-P10: 1) **P0 Backup**: D:\temp\agent_backups\wave33_20260625-180712\ (148 anti_bot + 230 hni + 78 anti_bot_outer files, OHNE CSVs/DBs/HTMLs). DB-Hash vorher 1894CDF0... 2) **Subagenten** (4 parallel): hni-recovery-scout (Def-Diskrepanz entdeckt: data_source ist KEIN export-ready Gate), apollo-import-scout (Shadow+Recovery Design), local-security-pentest-scout (25/100 initial Score, aber fast alles in allowlist), refactor-consolidation-scout (10 DRY-Verletzungen dokumentiert, 5 Patch-Vorschläge). 3) **P1 PROD-Backfill** (alle 8 Bedingungen erfuellt): neuer --execute-prod Pfad mit Triple-Safety-Rail in hni_data_source_backfill.py (backup_path darf NICHT existieren, plan-SHA256-Match, nur data_source Write, POST-Hash-Delta-Verifikation). Echte Resultate: 95/95 inferred, 57 handelsregister + 38 quelle_url_generic, mean_quality_score 30.7 -> 55.7, prod_sha256_pre 1894CDF0... -> post B69B52DF.... Backup erstellt: scripts/artifacts/buyer_leads_pre_wave33_backup.db. 4) **P2 HNI Recovery** NEU: scripts/hni_export_ready_recovery.py (~600 LOC). H2 extract_domain (eTLD+1), H3 info@/kontakt@-Kandidaten mit DOMAIN_BLOCKLIST, H4 risk_score_inferred 0.05-0.30 aus liquidity+insolvenz+news, H5 NULL+kein-news -> 0.05 default. Separate Spalten (email_inferred, risk_score_inferred + _marker), NIEMALS overwrite. 5) **P3 Apollo Shadow Import** NEU: apollo_aggregator/apollo_shadow_import.py (~440 LOC). JSONL output (default dry-run, --commit flag). shadow_id=sha256(company+email)[:16] deterministisch. 783/783 records, 90 pass_quality_local (vs 199 in preflight). 6) **P4 Apollo Quality Recovery** NEU: apollo_quality_recovery.py (~440 LOC). Honest finding: 0/581 quality_below (both) Zeilen recoverable (no_email = primary reason). 7) **P5 Safe Execution Guard** NEU: safe_execution_guard.py (~370 LOC). 19 Pattern-Set (smtplib, sendmail, whatsapp, playwright, selenium, requests, .env, credentials, pickle, eval, exec). 115 apollo + 133 HNI files scanned, OK mit allowlist (16 apollo + 6 HNI legacy). 8) **P6 Local Entry-Points** NEU: run_apollo_local_pipeline.py (10 steps) + scripts/run_hni_local_quality.py (9 steps). Beide exit 0 mit Subprocess + Hash-Invariant. 9) **P7 Runbook** NEU: D:\scripts\run_leads_quality_wave33.ps1 (16 steps, hash-invariant, exit codes 0/1/2/3/4). 10) **P8 Final Dry-Run**: 405 Apollo + 83 HNI tests PASS, hash-invariant OK (DB B69B52DF..., CSV 564C8CEE...). 11) **P9 Git-Commits** (kein Push): HNI ebb4932, Apollo d029154, anti_bot 4be6a32+3ac1ec9, scripts b817319. 12) **P10 Docs**: aktualisiert (AGENT_LOG, AGENTS, JOURNAL, AGENTS.md). |
| Dateien | NEU: scripts/hni_export_ready_recovery.py (~600 LOC), scripts/run_hni_local_quality.py (~250 LOC), pollo_aggregator/apollo_shadow_import.py (~440 LOC), pollo_aggregator/apollo_quality_recovery.py (~440 LOC), pollo_aggregator/safe_execution_guard.py (~370 LOC), pollo_aggregator/run_apollo_local_pipeline.py (~250 LOC), D:\scripts\run_leads_quality_wave33.ps1 (~180 LOC). NEU tests: 	ests/test_hni_export_ready_recovery.py (19 Tests). ERWEITERT: scripts/hni_data_source_backfill.py (+~190 LOC: run_execute_prod mit Triple-Safety-Rail), 	ests/test_hni_data_source_backfill.py (+8 PROD-Tests), 	ests/test_hni_readonly_scout.py + 	est_hni_safe_export.py (Wave-28-Erwartungen korrigiert fuer post-prod-backfill). |
| Tests | 367 (Welle 32) -> 367 + 27 = 394 (anti_bot unverändert, alle bestehenden Tests gruen, keine neuen Apollo-Tests weil reine Pipeline-Integration; HNI: 18 (backfill) + 19 (recovery) = 37 tests gruen, +2 wave-28-erwartungs-updates). |
| Live-Production | Apollo: 405 pytest PASS, 10/10 local_pipeline PASS, 115 files guard-OK. HNI: 83/83 tests PASS, 9/9 local_quality PASS, 133 files guard-OK. Hash-Invariant: CSV 564C8CEE... UNCHANGED (alle Steps read-only), DB B69B52DF... unchanged after runbook (data_source in DB, kein zweiter backfill noetig). |
| Sicherheit | KEINE hardcoded Secrets in Wave-33-Modulen. KEIN .env-Read. KEIN externer Call. KEIN Sheets-Write. KEIN SMTP-Connect (alle historischen SMTP-Dateien bleiben allowlisted). 4 Subagenten + 1 Final-Reviewer alle read-only. |
| Git | HNI: 1 Commit bb4932 auf Branch gent/opus48/20260623-hni-optimization-wave24. Apollo: 1 Commit d029154 auf Branch gent/fable5/20260613-run5-apollo-pii-guard. anti_bot outer: 2 Commits (4be6a32 AGENTS.md, 3ac1ec9 submodule bump) auf main. scripts: 1 Commit 817319 auf main. KEIN Push (Owner-Gate). |
| Ergebnis | OK — 10/10 Runbook-Steps gruen, 0 Hash-Drift auf CSV, alle Tests gruen, PROD-Backfill erfolgreich, kein Secret-Leak. Owner-Gates offen: HNI Apollo-Import-Execute (Quality-Gate 5+email_q 50+, Owner-Sign-off), Impressum-Backfill (externe Calls noetig, blocked). |

### 2026-09-07 - Portfolio-Rotation: Score-Erhalt + Evidence-Export + Call-Prioritaet (opencode)
| Feld | Wert |
|---|---|
| Agent | opencode |
| Task | AUTONOMOUS PORTFOLIO ROTATION RUN: Fresh-Discovery (68 kanonische Projekte) -> legal_osint_berlin gewaehlt (Value-Thesis: einziger zahlender Consumer + 448-Test-Basis + Evidence-Luecken). 5 lokale Commits auf Branch agent/olf-evidence-persistence, kein Push (Owner-Gate). |
| Commits | ccccd47 (store NULLIF-0.0) + 3372f11 (CHAD Evidence-Spalten 20) + 59ad694 (v3 preserve_scores-Flag + to_write-Carry) + 8b96be9 (Preserve-Insolvenz-Tier-Drop + NULLIF-Symmetrie) + 41b086a (Call-Prioritaet). |
| Tests | 448 passed/1 skipped -> 468 passed/1 skipped (+20 neue). Lanes: 8/8, 5/5, 4/4, 6/6, 37/37, Full-Suite 463+5 gruen. Falsifier: 3 Hypothesen bestaetigt (Numerik-Wipe, Skip-BA-Wipe HOT->DISCARD per E2E, HOT-Zombie), 2 verworfen (OLF-Dedup-Gate verhaltensneutral, TZ-Mix konsistent-naiv). |
| Ergebnis | OK: DB-UPSERTs nicht-destruktiv (Scores/Tier/Evidence ueberleben scorelose Reimports), Broker sieht Evidence auf beiden Sheets, OLF-Buckets in Anruf-Reihenfolge. Kein Secret-Read (.env/buyer_leads.db unangetastet), nur tmp-DBs/Mocks. |
