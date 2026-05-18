"""Zentrale Datei-Logs unter ``legal_osint_berlin/logs/`` (RotatingFileHandler + JSON)."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import local

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_LOG_FLAG = "_legal_osint_rotating_file_installed"
_JSON_FLAG = "_legal_osint_json_file_installed"

# Thread-local correlation_id für Cross-Cutting (Sheet-Export, Pipeline, Crawler).
_tl = local()


def set_correlation_id(cid: str | None = None) -> str:
    """Setzt eine thread-lokale correlation_id. Gibt die ID zurück (neu oder existierend)."""
    c = cid or str(uuid.uuid4())
    _tl.correlation_id = c
    return c


def get_correlation_id() -> str:
    """Liefert die aktuelle correlation_id (oder neue UUID, falls keine gesetzt)."""
    return getattr(_tl, "correlation_id", None) or set_correlation_id()


class _JsonFormatter(logging.Formatter):
    """Formatiert Log-Records als JSON-Zeilen (eine pro Record)."""

    def format(self, record: logging.LogRecord) -> str:
        obj = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": get_correlation_id(),
        }
        if record.exc_info and record.exc_info[1]:
            obj["exception"] = str(record.exc_info[1])
        return json.dumps(obj, ensure_ascii=False, default=str)


def ensure_project_file_logging() -> None:
    """
    Legt ``logs/`` an und hängt einen RotatingFileHandler (5 MB, 3 Backups)
    PLUS einen JSON-RotatingFileHandler (5 MB, 3 Backups) am Root-Logger.
    Idempotent: wiederholte Aufrufe fügen keine zweiten Handler hinzu.
    """
    root = logging.getLogger()

    if not getattr(root, _LOG_FLAG, False):
        log_dir = _PROJECT_ROOT / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)

        path = log_dir / "legal_osint.log"
        fh = RotatingFileHandler(
            path,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        fh.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        root.addHandler(fh)
        setattr(root, _LOG_FLAG, True)

    if not getattr(root, _JSON_FLAG, False):
        log_dir = _PROJECT_ROOT / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)

        json_path = log_dir / "legal_osint.jsonl"
        jh = RotatingFileHandler(
            json_path,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        jh.setFormatter(_JsonFormatter())
        root.addHandler(jh)
        setattr(root, _JSON_FLAG, True)
