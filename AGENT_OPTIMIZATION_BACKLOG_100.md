# Agent Optimization Backlog 100 - HNI / Nobilis Lead System

Status: research-only handoff for implementation agents.
Date: 2026-05-18.

This file turns the deep codebase research into 100 automatable tasks.
It is intentionally not a feature plan. It is an agent handoff backlog with
clear safety boundaries, evidence pointers, and validation expectations.

## Safety Rules For All Agents

- Do not read, print, copy, summarize, or modify `.env`, `.env.example`, credential, token, key, or private config files.
- Do not call live scrapers, Google Sheets, paid APIs, Docker, OpenAI/Gemini/Ollama, or long-running services without explicit approval.
- Prefer offline fixtures, temp SQLite DBs, fake Sheets clients, fake HTTP responses, and mocked crawlers.
- Do not introduce new dependencies without explicit approval.
- Keep changes small, focused, and separately testable.
- If a task needs live access, stop and document the offline alternative first.

## Research Evidence Snapshot

Commands used were local/static or read-only. No forbidden secret files were read.

| Evidence | Result |
|---|---|
| `python -m compileall legal_osint_tracker scripts run_discovery_v3.py run_osint_batch.py run_hni_discovery.py run_discovery_v2.py export_to_sheets.py` | Passed |
| AST scan | 86 Python files, 16,501 lines, no parse errors |
| Test scan | 47 test files, 214 test functions |
| Static risk scan | 150 broad exception handlers, 35 silent `pass` handlers |
| Local SQLite read-only scan | `buyer_leads` exists with 50 rows |
| SQLite field visibility | phone=3, email=3, `risk_score`=0, `last_news_check`=0, `impressum_url`=0, `olf_tier`=40 |
| Local Kuzu read-only scan | Company=1, Person=1, HNIProfile=0, MAListing=0 |

## Agent Routing

| Agent | Item Range | Mission |
|---|---:|---|
| `cli-packaging-agent` | 1-7 | Make CLI entrypoints, parser, docs, and package scripts reliable. |
| `safety-config-agent` | 8, 15-19, 21 | Make dry-run, config, env, and state handling safe. |
| `batch-reliability-agent` | 9-14 | Make batch queue, DLQ, and logging behavior robust. |
| `sqlite-persistence-agent` | 20-36 | Make SQLite schema, risk/contact persistence, and backfills auditable. |
| `graph-kuzu-agent` | 37-53 | Make Kuzu schema, graph traversal, and fallback visibility correct. |
| `crawler-http-agent` | 54-60, 73 | Centralize retry, rate-limit, TLS, and URL redaction behavior. |
| `hr-ba-agent` | 61-75 | Harden Handelsregister and Bundesanzeiger offline-testable behavior. |
| `enrichment-agent` | 76-88 | Harden Impressum, RSS, low-compute sources, NorthData, and property matching. |
| `sheets-dashboard-agent` | 89-94 | Make Sheets and dashboard paths fakeable, visible, and read-only by default. |
| `pytest-observability-agent` | 95-100 | Add network guards, shared fakes, audit modes, and artifact hygiene. |

## 100 Automatable Optimizations

| # | Priority | Owner Agent | Optimization | Evidence | Automated Validation |
|---:|---|---|---|---|---|
| 1 | P0 | `cli-packaging-agent` | Add `main(argv=None) -> int` to `run_osint_batch.py` or fix the package script target. | `pyproject.toml:42` points to `run_osint_batch:main`; `run_osint_batch.py:600` only has `if __name__`. | Unit test imports entrypoint and calls `main(["--dry-run"])` with fake queue. |
| 2 | P0 | `cli-packaging-agent` | Fix the `streamlit-app` script target. | `pyproject.toml:44` points to `streamlit_app:main`; `streamlit_app.py` has top-level Streamlit code and no `main`. | Packaging/import test verifies no accidental Streamlit side effects. |
| 3 | P0 | `cli-packaging-agent` | Package top-level CLI modules intentionally. | `pyproject.toml:37` includes only `legal_osint_tracker*`, while script targets top-level modules. | Build metadata/import smoke test for console script modules. |
| 4 | P0 | `cli-packaging-agent` | Add conservative defaults to `DiscoveryV3Config`. | Required fields span `run_discovery_v3.py:113-140`; tests instantiate older shapes. | Existing v3 tests instantiate config without drift failures. |
| 5 | P0 | `cli-packaging-agent` | Add central `make_discovery_v3_config()` test factory. | Repeated partial config construction in `tests/test_run_discovery_v3.py`. | All v3 tests use factory; one test asserts default field set. |
| 6 | P1 | `cli-packaging-agent` | Add CLI parser mapping tests for all v3 flags. | Parser maps many flags at `run_discovery_v3.py:912-938`. | Monkeypatch `sys.argv`, assert every flag lands in `DiscoveryV3Config`. |
| 7 | P1 | `cli-packaging-agent` | Fix docs that combine `--dry-run` and `--real-time-sheet`. | README quickstart conflicts with parser guard at `run_discovery_v3.py:939-943`. | Docs smoke command uses safe dry-run-only example; parser regression test covers rejection. |
| 8 | P0 | `safety-config-agent` | Enforce true dry-run for optional external sources. | Exits/foundations/NorthData blocks run before dry-run return at `run_discovery_v3.py:668-724`. | Test `--dry-run --include-*` with fake crawlers asserts no external fetch methods called. |
| 9 | P0 | `batch-reliability-agent` | Avoid crawler/browser construction in `run_osint_batch --dry-run`. | `run_batch()` creates BA/HR crawlers at `run_osint_batch.py:498-501` even though processing dry-run skips calls. | Fake constructors raise if called under dry-run; test passes. |
| 10 | P0 | `batch-reliability-agent` | Prevent rate-limit break from archiving unprocessed events. | Rate-limit breaks loop at `run_osint_batch.py:556-560`; file archived at `run_osint_batch.py:562`. | Queue fixture with 3 events and rate-limit on #2 preserves #3 for retry. |
| 11 | P1 | `batch-reliability-agent` | Persist JSONL parse errors to DLQ. | Parse errors only increment stats at `run_osint_batch.py:505-508`. | Malformed event fixture creates DLQ entry with line number. |
| 12 | P1 | `batch-reliability-agent` | Purge stale DLQ entries after a later success. | DLQ cache loaded at `run_osint_batch.py:475`; success writes result at `run_osint_batch.py:521` but no purge. | Test recovered event is removed from retryable DLQ. |
| 13 | P2 | `batch-reliability-agent` | Remove or use `newly_written_dlq_event_ids`. | Variable is created/appended at `run_osint_batch.py:477` and `run_osint_batch.py:551` but unused. | Static grep test or lint-style assertion no unused tracking remains. |
| 14 | P1 | `batch-reliability-agent` | Move batch file logging into project logging setup. | `FileHandler("osint_batch.log")` at `run_osint_batch.py:76` depends on current working directory. | Test configures temp project log dir and asserts log path is inside project/logs. |
| 15 | P0 | `safety-config-agent` | Stop loading `.env` at config module import time. | `load_dotenv(_PROJECT_ROOT / ".env")` runs at `config_loader.py:16`. | Import `config_loader` with monkeypatched `load_dotenv` asserting it is not called on import. |
| 16 | P1 | `safety-config-agent` | Factor repeated JSON env override parsing. | Five similar `json.loads` blocks in `config_loader.py:125-168`. | Unit tests cover valid dict, invalid JSON, non-dict JSON once via helper. |
| 17 | P1 | `safety-config-agent` | Return copies or immutable mappings from cached settings. | `get_settings()` is `lru_cache` and returns mutable dict at `config_loader.py:252-268`. | Mutation of one returned settings object cannot affect the next call. |
| 18 | P1 | `safety-config-agent` | Add config schema/type validation beyond OLF. | Strict validation mainly exists in `get_olf_settings()` at `config_loader.py:314-349`. | Tests reject bad `paths`, `google_sheets`, `sources`, and `discovery` shapes. |
| 19 | P2 | `safety-config-agent` | Either implement or remove `discovery.max_workers`. | Default exposed at `config_loader.py:89` and returned at `config_loader.py:286`, but not used by v3 loop. | Config test documents implemented worker limit or removes dead setting. |
| 20 | P0 | `sqlite-persistence-agent` | Clarify `--output sheets` semantics so current run is not lost. | `out_sql` controls DB writes at `run_discovery_v3.py:741`; sheet export reads DB at `run_discovery_v3.py:793`. | Test `--output sheets` uses current profiles directly or clearly refuses stale export. |
| 21 | P0 | `safety-config-agent` | Bound or validate `DISCOVERY_STATE_PATH`. | Env path accepted at `run_discovery_v3.py:143-150`. | Absolute external path test fails unless explicit allow flag is set. |
| 22 | P1 | `sqlite-persistence-agent` | Make discovery resume state writes atomic. | Direct `write_text` at `run_discovery_v3.py:665`. | Temp-file plus `replace()` test survives interrupted write simulation. |
| 23 | P1 | `sqlite-persistence-agent` | Replace done-state unlink/rename with atomic replace. | Existing dest unlinked at `run_discovery_v3.py:825`, then renamed at `run_discovery_v3.py:826`. | Existing done file is atomically replaced without intermediate missing file. |
| 24 | P1 | `sqlite-persistence-agent` | Add versioned SQLite migrations using `PRAGMA user_version`. | Schema logic split across `sqlite_schema.py`, `run_hni_discovery.py`, and `run_discovery_v2.py`. | Temp DB migrates from version 0 to latest and records version. |
| 25 | P0 | `sqlite-persistence-agent` | Centralize base `buyer_leads` table creation before additive columns. | `ensure_buyer_leads_hni_profile_columns()` assumes table exists at `sqlite_schema.py:36-65`. | Virgin temp DB can run the full schema ensure function successfully. |
| 26 | P0 | `sqlite-persistence-agent` | Persist `last_news_check` during negative-news scans. | Column exists at `sqlite_schema.py:61`; local DB scan found 0 non-empty values. | Fake risk scan writes timestamp on success and safe failure state. |
| 27 | P0 | `sqlite-persistence-agent` | Prevent skipped risk scans from overwriting existing risk with `0.0`. | `risk_score = 0.0` at `run_discovery_v3.py:604`; inserted at `run_discovery_v3.py:330`. | Existing nonzero risk remains when `include_negative_news=False`. |
| 28 | P0 | `sqlite-persistence-agent` | Rehydrate `risk_score` from SQLite rows into `HNIProfile`. | `_sqlite_row_to_hni()` maps many fields but not `risk_score` in `lead_store.py:55-77`. | Temp row with risk score returns profile with same score. |
| 29 | P1 | `sqlite-persistence-agent` | Read dedicated `impressum_url`, not `quelle_url`, when rebuilding leads. | `_sqlite_row_to_hni()` uses `quelle_url` for `impressum_url` at `lead_store.py:63`. | Temp row with both URLs preserves the Impressum URL. |
| 30 | P1 | `sqlite-persistence-agent` | Wire or remove migrated but unused fields. | `data_source`, `northdata_shareholders`, `lobby_interests`, `baukultur_involved` migrated in `sqlite_schema.py:55-59`. | Tests either assert persistence paths or schema no longer promises unused columns. |
| 31 | P1 | `sqlite-persistence-agent` | Use configured DB path in Impressum backfill. | `run_impressum_backfill.py` hardcodes `buyer_leads.db`. | Monkeypatch settings DB path; backfill reads/writes temp DB only. |
| 32 | P1 | `sqlite-persistence-agent` | Backfill contact metadata completely. | Backfill updates phone/email but not `zuletzt_aktualisiert`, `impressum_url`, or hash metadata. | Fake scraper result updates all expected columns in temp DB. |
| 33 | P2 | `sqlite-persistence-agent` | Reuse one SQLite connection and batch commits in backfill. | Backfill opens connection per row. | Test verifies one connection path and batched commit behavior with fake connection. |
| 34 | P1 | `sqlite-persistence-agent` | Add composite indexes for dashboard/export queries. | Existing indexes at `sqlite_schema.py:70-79`; local use filters/sorts by score/tier/confidence/news timestamp. | PRAGMA index list includes composite indexes; query plans use them. |
| 35 | P1 | `sqlite-persistence-agent` | Replace dashboard/export `SELECT *` with explicit columns. | Streamlit dashboard uses wildcard around `streamlit_app.py:380`; lead store uses wildcard for OLF rows. | Tests assert expected selected columns and no accidental PII columns. |
| 36 | P0 | `sqlite-persistence-agent` | Implement `SqliteLeadStore.upsert_lead`. | `lead_store.py:102-104` raises `NotImplementedError`. | Temp DB upsert inserts and updates an `HNIProfile`. |
| 37 | P1 | `graph-kuzu-agent` | Preserve exact configured custom Kuzu file path. | `KuzuLeadStore` resolves file then passes parent dir at `lead_store.py:171-176`. | Custom `mygraph.kuzu` test writes to that file, not `graph.kuzu`. |
| 38 | P1 | `graph-kuzu-agent` | Extend Kuzu `HNIProfile` schema with risk, OLF, BA intent, and contact fields. | HNI node DDL begins at `kuzu_connector.py:217`; missing SQLite-equivalent fields. | Kuzu profile roundtrip includes risk/contact/OLF fields. |
| 39 | P1 | `graph-kuzu-agent` | Link `Company` to `HNIProfile` using existing `HAT_PROFIL`. | Relation exists in schema, but profile upsert only writes node. | Graph query can traverse company -> profile after upsert. |
| 40 | P1 | `graph-kuzu-agent` | Add versioned graph schema migration instead of detect-or-reset only. | Legacy handling at `kuzu_connector.py:101-149` resets when allowed. | Old additive schema fixture migrates without deletion. |
| 41 | P1 | `graph-kuzu-agent` | Add `open_existing` or read-only Kuzu mode that does not create dirs/files. | `resolve_kuzu_database_path()` creates parents at `kuzu_connector.py:35`. | Missing graph read path returns empty status without creating artifacts. |
| 42 | P0 | `graph-kuzu-agent` | Prevent Streamlit read paths from honoring destructive reset flags. | Dashboard read calls pass `get_kuzu_reset_graph()` into connector. | Dashboard test with reset flag never deletes or recreates graph. |
| 43 | P0 | `graph-kuzu-agent` | Manage `_get_company_graph()` connector lifetime. | `run_discovery_v3.py:105` manually calls `__enter__()` and never closes. | Test closes connector at pipeline end or uses context-managed graph factory. |
| 44 | P1 | `graph-kuzu-agent` | Upsert full company node before GF edges in graph mode. | Graph block at `run_discovery_v3.py:621-637` extracts GF edges only. | Kuzu company node has name, sitz, score, URL after graph-enabled run. |
| 45 | P0 | `graph-kuzu-agent` | Rewrite `CompanyGraph` traversal without Neo4j `type(r)`. | `company_graph.py:137-140` uses `type(r)` while connector comments say Kuzu does not support it. | Kuzu unit test proves 1-hop and 2-hop queries work. |
| 46 | P1 | `graph-kuzu-agent` | Make `max_depth` actually control graph traversal. | `find_connected_companies(register_nr, max_depth=2)` always queries depth 1 and 2. | Depth=1 test excludes depth=2 results. |
| 47 | P1 | `graph-kuzu-agent` | Use configured SQLite DB path in graph fallback. | `company_graph.py:180` hardcodes project `buyer_leads.db`. | Monkeypatched DB path is used by fallback test. |
| 48 | P1 | `graph-kuzu-agent` | Use normalized person identity for Person IDs. | Person ID hashes raw names at `company_graph.py:68`; normalization helper exists elsewhere. | Variants of the same name resolve to one Person node. |
| 49 | P2 | `graph-kuzu-agent` | Make SQLite->Kuzu sync return matched/updated counts, not attempts. | `sync_company_lead_columns_from_buyer_leads_sqlite()` loops all rows around `kuzu_connector.py:343`. | Test distinguishes rows scanned, matched, and updated. |
| 50 | P1 | `graph-kuzu-agent` | Canonicalize `liquiditaet_score` vs `liquidity_score` in Kuzu. | Graph schema and sync paths use both names. | One canonical property is read/written consistently or mirrored by test. |
| 51 | P1 | `graph-kuzu-agent` | Add offline graph status command. | Local read-only scan showed Company=1, Person=1, HNIProfile=0. | `python scripts/_audit/graph_status.py` prints node/relation counts only. |
| 52 | P1 | `graph-kuzu-agent` | Add optional offline seed from SQLite to Kuzu for visibility. | SQLite has 50 leads; Kuzu has only 1 company locally. | Dry-run seed prints plan; approved local seed fills graph from SQLite temp fixture. |
| 53 | P0 | `graph-kuzu-agent` | Add regression tests for graph init, traversal, and SQLite fallback. | Gap guardrails require these proof points. | Tests cover empty graph, seeded graph, and fallback path. |
| 54 | P0 | `crawler-http-agent` | Make `with_retry` inspect returned HTTP statuses. | `http_retry.py:31-33` catches exceptions but not returned 429/5xx responses. | Fake response status 500/429 triggers retry. |
| 55 | P0 | `crawler-http-agent` | Retry only retryable exceptions/statuses. | `http_retry.py:33` retries every exception. | Parser `ValueError` is not retried; timeout is retried. |
| 56 | P1 | `crawler-http-agent` | Inject sleeper/random into retry helpers. | `http_retry.py:48` uses direct `time.sleep`. | Tests run with no real sleeping and deterministic jitter. |
| 57 | P1 | `crawler-http-agent` | Update BaseScraper throttle timestamp in `finally` or before attempts. | `_last_request_ts` updates only after response. | Timeout fake still advances throttle state. |
| 58 | P1 | `crawler-http-agent` | Honor `Retry-After` for 429/503. | Base scraper retry path ignores `Retry-After`. | Fake response header controls backoff duration. |
| 59 | P1 | `crawler-http-agent` | Make TLS verification behavior explicit for proxies. | Base scraper disables SSL verify when proxy is configured. | Config test requires explicit setting for insecure proxy mode. |
| 60 | P0 | `crawler-http-agent` | Add URL/query redaction helper for crawler logs. | Base scraper errors include full URLs. | Redaction test removes query parameters and credential-like tokens. |
| 61 | P1 | `hr-ba-agent` | Reset Handelsregister retry state per search. | `_retry_count` is instance-wide around `handelsregister_client.py:658`. | Two searches do not share retry counters. |
| 62 | P1 | `hr-ba-agent` | Replace HR 429 recursion/fixed sleep with loop and injectable backoff. | HR 429 path sleeps 120s and recurses around `handelsregister_client.py:817`. | Test simulates 429 without real sleep or stack growth. |
| 63 | P1 | `hr-ba-agent` | Add timeout to SI POST request. | `br.open(post_url, data=data)` lacks timeout around `handelsregister_client.py:929`. | Fake browser asserts timeout argument is passed. |
| 64 | P1 | `hr-ba-agent` | Apply configured proxy to HR detail GET path. | Detail GET uses a fresh browser around `handelsregister_client.py:968`. | Proxy config is used in both search and detail paths. |
| 65 | P1 | `hr-ba-agent` | Sanitize raw HTML snippets in HR logs. | Debug/error snippets are logged around HR parsing paths. | Log capture test redacts emails/phones/long HTML. |
| 66 | P2 | `hr-ba-agent` | Do not default missing HR state to Berlin. | Missing state defaults to Berlin in parsing logic. | Parser fixture with missing state returns unknown or requested filter context. |
| 67 | P1 | `hr-ba-agent` | Lazy-import Playwright in Bundesanzeiger live methods. | `bundesanzeiger.py:13` imports Playwright at module import time. | Offline parser import works when Playwright is absent/mocked. |
| 68 | P0 | `hr-ba-agent` | Return empty immediately on CAPTCHA failure. | `search_by_company()` logs CAPTCHA failure around `bundesanzeiger.py:903` then still parses page. | CAPTCHA fixture returns no records. |
| 69 | P1 | `hr-ba-agent` | Add CAPTCHA time and attempt budget. | CAPTCHA solving can reload multiple times and wait long audio fetches. | Configured budget stops attempts deterministically in tests. |
| 70 | P1 | `hr-ba-agent` | Make BA broad scan respect `tage` and `max_pages`. | Broad scan ignores those controls around `bundesanzeiger.py:632`. | Fixture with 3 pages/date range returns bounded results. |
| 71 | P1 | `hr-ba-agent` | Do not use today as missing BA publication date. | Missing date falls back to today around `bundesanzeiger.py:612`. | Missing-date fixture stores `None` or separate scrape timestamp. |
| 72 | P1 | `hr-ba-agent` | Do not use today as synthetic BA client fallback date. | BA client fallback records use `date.today()` around `bundesanzeiger_client.py:301`. | Fallback fixture has unknown publication date. |
| 73 | P1 | `crawler-http-agent` | Use shared session/retry policy in BA HTTP fallback. | BA client creates raw `requests.Session()` around `bundesanzeiger_client.py:254`. | Fake shared session is called and retry policy is applied. |
| 74 | P1 | `hr-ba-agent` | Add offline BA parser fixtures for result links, detail pages, and CAPTCHA pages. | BA class is 969 lines and has many parser/captcha branches. | Fixture tests cover no-network extraction paths. |
| 75 | P0 | `hr-ba-agent` | Guard live HR/BA diagnostic scripts with explicit approval flags. | `scripts/test_hr_live.py`, BA diagnostics, and captcha diagnostics can start live flows. | Running script without `--live-approved` exits before network/browser work. |
| 76 | P1 | `enrichment-agent` | Add retry/backoff to Impressum `_get`. | Impressum scraper has timeout but no retry around `_get`. | Fake transient failure succeeds on second attempt without real sleep. |
| 77 | P1 | `enrichment-agent` | Add TTL cache for DuckDuckGo discovery in Impressum scraper. | DDG discovery can repeat per company. | Same company lookup hits cache in offline test. |
| 78 | P1 | `enrichment-agent` | Make Impressum blocklist parse netloc/suffix, not full URL substring. | Blocklist checks can false-match lookalike URLs. | URL fixtures verify blocked and allowed domains. |
| 79 | P0 | `enrichment-agent` | Make `run_impressum_backfill --dry-run` truly offline. | Scraper still runs under dry-run. | Dry-run test asserts no scraper/network method called. |
| 80 | P0 | `enrichment-agent` | Gate backfill Sheets writes under `not dry_run`. | Sheet upsert can run independently of dry-run. | Dry-run with fake sheet client writes nothing. |
| 81 | P1 | `enrichment-agent` | Make `negative_news.days` filter articles, not just cache key. | `days` used in cache key but not date filtering. | RSS fixture with old article is excluded. |
| 82 | P1 | `enrichment-agent` | URL-encode Google News company queries with `quote_plus`. | Query currently replaces spaces only. | Company names with `&`, `/`, umlauts produce valid encoded URL. |
| 83 | P0 | `enrichment-agent` | Persist `last_news_check` on negative-news success and handled failure. | Column exists and local DB has 0 non-empty values. | Fake RSS failure still records check timestamp plus safe status. |
| 84 | P1 | `enrichment-agent` | Add empty-company guard to Baukultur matching. | Empty company name can match cached text. | Empty string returns no Baukultur match. |
| 85 | P1 | `enrichment-agent` | Parse Lobbyregister result items, not whole-response keyword blobs. | Whole-response matching can attach unrelated interests. | Fixture with two result items maps only the matching company. |
| 86 | P1 | `enrichment-agent` | Parse Startup Monitor item-level records. | Whole-page name/Berlin matching can create false Berlin records. | Fixture with one Berlin and one non-Berlin item filters correctly. |
| 87 | P1 | `enrichment-agent` | Persist NorthData results or log that they are intentionally skipped. | v3 and main pipeline ignore `nd.search()` results. | Fake NorthData record updates configured fields or emits explicit skipped metric. |
| 88 | P2 | `enrichment-agent` | Give PropertyMatcher an offline mode/shared retry session. | `PropertyMatcher.find_matches()` directly calls `requests.get`. | Offline fixture parses HTML without live request. |
| 89 | P1 | `sheets-dashboard-agent` | Consolidate Google Sheets auth logic. | `google_sheets.py` and `export_to_sheets.py` duplicate credential setup. | One adapter is used by both paths with fake client tests. |
| 90 | P0 | `sheets-dashboard-agent` | Gate and redact Sheets connection test. | `test_connection()` writes Y1 and logs credential path context. | Live-only marker required; logs redact credential path. |
| 91 | P1 | `sheets-dashboard-agent` | Wire config rate limit into SheetRateLimiter. | Settings include rate limit; limiter hard-codes default behavior. | Fake-clock test uses configured limit. |
| 92 | P1 | `sheets-dashboard-agent` | Add dashboard read-only/service-injection mode. | Streamlit import/session can trigger sync and buttons run pipelines. | Dashboard unit test renders status using fake services only. |
| 93 | P2 | `sheets-dashboard-agent` | Replace or remove remote dashboard asset. | Sidebar loads a remote image. | Offline dashboard test performs no remote asset request. |
| 94 | P1 | `sheets-dashboard-agent` | Add visibility status panel for source errors. | Dashboard broad catches log exceptions but UI hides details. | Fake failures show source, exception class, and timestamp. |
| 95 | P0 | `pytest-observability-agent` | Add log redaction filter and tests. | JSON formatter emits raw message/exception; proxy URL can include password. | Log capture redacts proxy passwords, tokens, keys, emails, and query secrets. |
| 96 | P0 | `pytest-observability-agent` | Add global offline network guard for tests. | Pytest config lacks socket/request guard. | Any unmarked test attempting network fails with clear error. |
| 97 | P1 | `pytest-observability-agent` | Add shared test fakes in `tests/conftest.py`. | Fakes are repeated across test files. | Tests import FakeSheet/FakeKuzu/FakeCrawler fixtures from one place. |
| 98 | P1 | `pytest-observability-agent` | Repair batch test import/skip behavior with offline contract stubs. | Tests may skip around `shared_contracts`; dependency is declared in `pyproject.toml`. | Batch tests run offline without silent coverage loss. |
| 99 | P1 | `pytest-observability-agent` | Split `verify_pipeline_3` into offline report and explicit live runner. | Script can clear Sheets and run pipeline by default. | `--offline` is default; live mode requires `--live-approved`. |
| 100 | P1 | `pytest-observability-agent` | Add repo artifact hygiene check. | Tracked runtime artifacts include e2e outputs/captcha media despite ignore intent. | Check script lists tracked/generated artifacts and fails CI or audit if new ones appear. |

## First Implementation Wave

Recommended first 12 tasks:

1. Items 1, 2, 3: console/package entrypoint correctness.
2. Items 8, 9, 15, 21: dry-run and secret-safe config behavior.
3. Items 10, 11, 12: queue/DLQ data-loss prevention.
4. Items 26, 27, 28: risk-score and last-news persistence proof.
5. Item 96: offline network guard before broad test expansion.

## Handoff Prompt For The Next Agent

```text
Use AGENT_OPTIMIZATION_BACKLOG_100.md as the source of truth.
Pick one owner-agent slice only. Do not mix unrelated slices.
Before editing, read AGENTS.md and this file's Safety Rules.
Implement small changes, add offline tests, run safe validation only.
Do not read .env/.env.example/credentials/tokens/keys/private config.
Do not call live scrapers, Sheets, APIs, Docker, or long-running services without explicit approval.
After work, report changed files, validation output, risks, and next recommended task.
```
