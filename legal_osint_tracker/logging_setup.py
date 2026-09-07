"""Zentrale Datei-Logs (RotatingFileHandler + JSON). Default ``logs/`` im Paket-Root, via ``HNI_LOG_DIR`` umleitbar (Container)."""

from __future__ import annotations

import json
import logging
import os
import uuid
from collections.abc import MutableMapping
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import local
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_LOG_FLAG = "_legal_osint_rotating_file_installed"
_JSON_FLAG = "_legal_osint_json_file_installed"

_tl = local()


def set_correlation_id(cid: str | None = None) -> str:
    c = cid or str(uuid.uuid4())
    _tl.correlation_id = c
    return c


def get_correlation_id() -> str:
    return getattr(_tl, "correlation_id", None) or set_correlation_id()


class CompanyContextAdapter(logging.LoggerAdapter):
    """
    Logger-Adapter der ``extra``-Dict in den Log-Record injected (company, register_nr).
    ``_JsonFormatter`` merged diese Felder in die JSON-Zeile.
    """

    def process(
        self, msg: str, kwargs: MutableMapping[str, Any]
    ) -> tuple[str, MutableMapping[str, Any]]:
        extra_src = kwargs.get("extra", {}) if isinstance(kwargs.get("extra"), dict) else {}
        merged = {
            "correlation_id": get_correlation_id(),
            "company": self.extra.get("company", "") if self.extra else "",
            "register_nr": self.extra.get("register_nr", "") if self.extra else "",
            **extra_src,
        }
        kwargs["extra"] = merged
        return msg, kwargs


class _JsonFormatter(logging.Formatter):
    """Formatiert Log-Records als JSON-Zeilen (eine pro Record)."""

    def format(self, record: logging.LogRecord) -> str:
        obj: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", get_correlation_id()),
        }
        for key in ("company", "register_nr"):
            val = getattr(record, key, None)
            if val:
                obj[key] = val
        if record.exc_info and record.exc_info[1]:
            obj["exception"] = str(record.exc_info[1])
        return json.dumps(obj, ensure_ascii=False, default=str)


def _resolve_log_dir() -> Path:
    """Log-Verzeichnis: ``HNI_LOG_DIR`` (Container/Volume) oder Default ``logs/`` im Paket-Root."""
    override = os.environ.get("HNI_LOG_DIR", "").strip()
    if override:
        return Path(override)
    return _PROJECT_ROOT / "logs"


def ensure_project_file_logging() -> None:
    """
    Legt das Log-Verzeichnis an und hängt einen RotatingFileHandler (5 MB, 3 Backups)
    PLUS einen JSON-RotatingFileHandler (5 MB, 3 Backups) am Root-Logger.
    Idempotent: wiederholte Aufrufe fügen keine zweiten Handler hinzu.
    """
    root = logging.getLogger()

    if not getattr(root, _LOG_FLAG, False):
        log_dir = _resolve_log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)

        path = log_dir / "legal_osint.log"
        fh = RotatingFileHandler(
            path,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(fh)
        setattr(root, _LOG_FLAG, True)

    if not getattr(root, _JSON_FLAG, False):
        log_dir = _resolve_log_dir()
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
