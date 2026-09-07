# HNI Leads — Netcup Deployment (Security-First, Platzhalter `<HOST>` / `<DEPLOY_DIR>`)

> Es stehen keine Hostnamen, IPs, User oder Ports in dieser Datei. Der konkrete
> Zielhost/-alias kommt ausschliesslich vom Owner (autorisierter Netcup-Host).
> Kein Push, kein History-Rewrite, keine echte Lead-DB-Migration in diesem Run.

## 0. Rollenfestlegung (Inspect-First-Ergebnis)

- Production-Rolle: **Batch-CLI** (`run_discovery_v3.py`, `export_to_sheets.py`, Backfills).
- Kein HTTP-Service im Container: `scripts/api_server.py` ist Dev-only (CORS `*`,
  PII-Volldump, `fastapi` nicht in Prod-Dependencies) und wird NICHT gestartet.
- Streamlit nur lokal oder via SSH-Tunnel, nie oeffentlich.
- Keine Ports, kein Daemon, kein Scheduler im Repo (verifiziert: keine
  apscheduler/celery/uvicorn/while-True-Pfade im Prod-Code).

## 1. Preflight (Server, READ-ONLY, keine Fremdcontainer anfassen)

```bash
hostname; uname -a; df -h /; free -m
docker version; docker compose version
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
docker network ls; ss -tlnp 2>/dev/null | head -30
systemctl --failed --no-pager | head -20
ls -la <DEPLOY_DIR> 2>/dev/null || echo "DEPLOY_DIR fehlt"
```

Konvention pruefen: existiert `/opt/hni-leads` oder `/srv/hni-leads`? Vorhandenen
Standard nutzen, keinen neuen erfinden. Abbruch mit `SERVER_IDENTITY_AMBIGUOUS`,
wenn Host/Alias/Pfad nicht eindeutig vom Owner bestaetigt sind.

## 2. Transfer (explizites Source-Artifact, kein Workspace-SCP)

Lokal (Windows, Repo-Root):

```powershell
git rev-parse HEAD  # = verified-HEAD, z.B. <COMMIT>
git archive <COMMIT> -o D:\temp\opencode\hni-leads-<COMMIT-12>.tar
```

Auf den Server (bestehenden autorisierten Zugang nutzen, keine neuen Keys):

```bash
mkdir -p <DEPLOY_DIR>/source && tar -tf hni-leads-<COMMIT-12>.tar | head
tar -xf hni-leads-<COMMIT-12>.tar -C <DEPLOY_DIR>/source
```

Erwartung: kein `.git`, kein `.env`, keine `.db`, keine `*.csv/*.xlsx`, keine `logs/`,
keine `AGENT_LOG.md` im Artifact (`.dockerignore`-Vertrag, lokal per
`tests/test_container_contract.py` bewiesen).

## 3. Server-Env (einmalig, 0600, ausserhalb von Git)

```bash
cp <DEPLOY_DIR>/source/deploy/container.env.example <DEPLOY_DIR>/container.env
chmod 0600 <DEPLOY_DIR>/container.env
# echte Werte eintragen (Secrets nie ins Image, nie in compose.yaml)
```

## 4. Build auf dem Server

```bash
cd <DEPLOY_DIR>/source
docker build -t hni-leads:<COMMIT-12> .
docker history --no-trunc hni-leads:<COMMIT-12> | grep -iE 'key|token|secret|pass|AWS|BEGIN' \
  && echo "IMAGE_SECRET_HIT" || echo "IMAGE_HISTORY_CLEAN"
docker run --rm hni-leads:<COMMIT-12> \
  python -c "import legal_osint_tracker, sys; print(legal_osint_tracker.__file__)"
# Erwartung: /app/legal_osint_tracker/__init__.py (Source shadowt site-packages)
```

## 5. Start (gehärtet, keine Ports) + Smoke

```bash
cd <DEPLOY_DIR>
HNI_IMAGE_TAG=<COMMIT-12> docker compose -f source/deploy/compose.yaml up -d --build hni-run
docker inspect hni-leads-run --format '{{.Config.User}} {{.HostConfig.ReadonlyRootfs}} {{.HostConfig.CapDrop}} {{.HostConfig.SecurityOpt}} {{.HostConfig.Ports}}'
docker logs hni-leads-run  # --help-Output, keine Secrets/PII erwartet
docker exec hni-leads-run python /app/deploy/docker-healthcheck.py  # READY erwartet
docker exec hni-leads-run whoami  # appuser erwartet
```

## 6. Restart-Test (keine Live-Acquisition)

```bash
docker restart hni-leads-run
docker exec hni-leads-run python /app/deploy/docker-healthcheck.py
ls -la /var/lib/docker/volumes/... # State-Volume pruefen (Pfad via docker volume inspect)
```

## 7. Rollback (Code/Image zurueck, Daten bleiben)

```bash
# Vorheriges Image/Commit ist dokumentiert (FINAL REPORT §J). Zurueck:
HNI_IMAGE_TAG=<VORIGES-TAG> docker compose -f source/deploy/compose.yaml up -d hni-run
# Volume hni-state wird NICHT geloescht (kein `docker volume rm`, kein destructive cleanup).
```

## 8. Klare No-Gos in diesem Run

- Keine lokale `buyer_leads.db` auf den Server kopieren (nur leere/synthetische DB).
- Kein Live-Scraping, keine Sheet-Writes, kein Scheduler, kein Outreach aktivieren.
- Keine anderen Container restarten, keine fremden Ports/Netze anfassen.
- `KUZU_RESET_GRAPH` nie setzen (Wipe-Gate).
