# HNI Leads — Production-Image (Batch-CLI, keine Ports, keine Daemons).
# Rolle: on-demand `run_discovery_v3.py` / `export_to_sheets.py` / Backfills.
# Ausdruecklich NICHT enthaltene Rollen: scripts/api_server.py (Dev-only, CORS *,
# PII-Volldump, fastapi nicht in Prod-Dependencies), Streamlit (nur lokal/SSH-Tunnel).
# Build laeuft auf dem Zielserver aus `git archive <verified-HEAD>` (kein .git/.env/DB im Context).

ARG PYTHON_BASE=python:3.12-slim-bookworm

# ---------- Builder: Prod-Dependencies (credential-frei: NUR default-Deps aus
# pyproject.toml, gepinnt via deploy/constraints-prod.txt; das opt-in Extra
# `osint-batch` (privates shared-contracts-Repo) wird NICHT installiert) ----------
FROM ${PYTHON_BASE} AS builder
ENV PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY pyproject.toml README.md ./
COPY deploy/constraints-prod.txt ./constraints-prod.txt
COPY legal_osint_tracker ./legal_osint_tracker
COPY feeds ./feeds
RUN python -m pip install --constraint /src/constraints-prod.txt --prefix=/install --no-cache-dir .

# ---------- Runtime: minimal, non-root ----------
FROM ${PYTHON_BASE} AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/install/lib/python3.12/site-packages \
    PATH=/install/bin:$PATH \
    HF_HUB_CACHE=/app/state/hf/hub \
    WHISPER_CACHE_ROOT=/app/state/hf/whisper \
    FASTER_WHISPER_DOWNLOAD_ROOT=/app/state/hf/faster-whisper \
    DISCOVERY_STATE_PATH=/app/state/discovery_v3_state.json \
    HNI_LOG_DIR=/app/state/logs
# KUZU_RESET_GRAPH bewusst NICHT gesetzt (Default False = kein Graph-Wipe).
# GOOGLE_*/NORTHDATA_*/PROXY_* kommen ausschliesslich aus der Server-Env-Datei (0600),
# nie aus diesem Image.

RUN groupadd --gid 10000 appuser \
    && useradd --uid 10000 --gid 10000 --create-home --home-dir /home/appuser appuser \
    && mkdir -p /app/state /app/state/logs \
    && chown -R 10000:10000 /app /home/appuser

COPY --from=builder /install /install
COPY --chown=10000:10000 . /app

# Produktions-Settings (NUR safe config, KEINE Secrets): Pfade auf das State-Volume,
# Sheets/Proxy deaktiviert (Aktivierung nur via Server-Env). Partiell — Rest faellt auf
# _DEFAULT_FALLBACK in config_loader.py zurueck.
RUN printf '%s\n' \
    'paths:' \
    '  buyer_leads_db: /app/state/buyer_leads.db' \
    'kuzu:' \
    '  db_path: /app/state/kuzu' \
    '  reset_graph: false' \
    'google_sheets:' \
    '  spreadsheet_id: null' \
    '  credentials_path: null' \
    'proxy:' \
    '  enabled: false' \
    > /app/legal_osint_tracker/config/settings.yaml \
    && chown 10000:10000 /app/legal_osint_tracker/config/settings.yaml \
    && chmod 0644 /app/legal_osint_tracker/config/settings.yaml

USER 10000:10000
WORKDIR /app/state
VOLUME /app/state

HEALTHCHECK --interval=5m --timeout=30s --retries=2 \
    CMD python /app/deploy/docker-healthcheck.py

# Sicherer Default: zeigt Hilfe, startet keine Acquisition, schreibt weder Sheets noch DB.
CMD ["python", "/app/run_discovery_v3.py", "--help"]
