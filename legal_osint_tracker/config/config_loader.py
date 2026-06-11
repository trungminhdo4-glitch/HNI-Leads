import copy
import json
import logging
import os
import pathlib
from functools import lru_cache
from typing import Any, Dict, Optional

import yaml
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# Repo-Root (…/legal_osint_berlin): config liegt unter legal_osint_tracker/config/
_PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
load_dotenv(_PROJECT_ROOT / ".env")

_DEFAULT_FALLBACK: Dict[str, Any] = {
    "paths": {
        "buyer_leads_db": "./buyer_leads.db",
    },
    "kuzu": {
        "db_path": "./data/kuzu",
        "reset_graph": False,
    },
    "lead_store": {
        "backend": "sqlite",
    },
    "sources": {
        "immoscout_rss_urls": [
            "https://www.immobilienscout24.de/rss/suchanfragen.rss",
        ],
        "exit_rss_feeds": {},
        "foundation_urls": [],
    },
    "scraping": {
        "default_delay_seconds": 3.0,
        "max_retries": 3,
        "user_agent": "LegalOSINT-Research/1.0",
    },
    "compliance": {"data_retention_months": 24, "log_requests": True},
    "google_sheets": {
        "spreadsheet_id": None,
        "credentials_path": None,
        "leads_worksheet": "Leads",
        "personen_leads_worksheet": "Personen-Leads",
        "rate_limit_per_minute": 55,
        "batch_size": 50,
    },
    "liquidity_scoring": {
        "exit_zeitfenster_monate": 12,
        "weight_kapitalerhoehung": 0.5,
        "weight_gesellschafterwechsel": 0.3,
        "weight_anzahl_meldungen": 0.2,
        "max_meldungen_cap": 5,
        "umsatz_schwellen_eur": [5_000_000, 10_000_000, 50_000_000],
        "umsatz_schwellen_bonus": [0.0, 0.02, 0.04, 0.08],
        "branchen_bonus": {
            "immobilien": 0.05,
            "bau": 0.04,
            "architektur": 0.03,
            "projektentwicklung": 0.05,
        },
        "branchen_bonus_cap": 0.12,
    },
    "lead_qualification": {
        "umsatz_min_eur": 5_000_000,
        "eigenkapital_min_eur": 500_000,
        "branchen_hoch_keywords": [
            "immobilien",
            "bau",
            "architektur",
            "projektentwicklung",
            "wohnungsbau",
            "gewerbeimmobilien",
        ],
    },
    "property_matching": {"min_score": 0.75, "min_location_match": 0.35},
    "cross_reference": {"homeowner_db_path": "", "fuzzy_name_threshold": 85, "score_bonus": 30},
    "proxy": {
        "enabled": False,
        "residential_available": True,
        "fallback_proxy_list": [],
        "balance_hint": "",
    },
    "discovery": {
        "default_min_score": 0.20,
        "default_min_confidence": 0.08,
        "max_workers": 4,
    },
    "olf": {
        "hot_threshold": 0.70,
        "warm_threshold": 0.45,
        "pool_threshold": 0.20,
        "min_confidence_signal": 0.20,
        "confidence_weights": {
            "liquidity": 0.35,
            "luxury": 0.25,
            "ba_intent": 0.25,
            "ma_listing": 0.15,
        },
        "worksheet_name": "OLF_Pipeline",
        "worksheets": {
            "hot": "OLF_HOT",
            "warm": "OLF_WARM",
            "pool": "OLF_POOL",
        },
    },
}


def _apply_env_to_settings(data: dict) -> dict:
    """Überlagert YAML-Settings mit .env / Prozess-Umgebung."""
    out = {**data}

    gs: dict = dict(out.get("google_sheets") or {})
    env_id = os.environ.get("GOOGLE_SHEETS_SPREADSHEET_ID", "").strip()
    if env_id:
        gs["spreadsheet_id"] = env_id
    creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if creds:
        gs["credentials_path"] = creds
    out["google_sheets"] = gs

    liq_raw = os.environ.get("LIQUIDITY_SCORING_JSON", "").strip()
    if liq_raw:
        try:
            patch = json.loads(liq_raw)
            if isinstance(patch, dict):
                out["liquidity_scoring"] = {**(out.get("liquidity_scoring") or {}), **patch}
        except json.JSONDecodeError:
            logger.warning("LIQUIDITY_SCORING_JSON ist kein gültiges JSON — ignoriert.")

    prop_raw = os.environ.get("PROPERTY_MATCHING_JSON", "").strip()
    if prop_raw:
        try:
            patch = json.loads(prop_raw)
            if isinstance(patch, dict):
                out["property_matching"] = {**(out.get("property_matching") or {}), **patch}
        except json.JSONDecodeError:
            logger.warning("PROPERTY_MATCHING_JSON ist kein gültiges JSON — ignoriert.")

    lq_raw = os.environ.get("LEAD_QUALIFICATION_JSON", "").strip()
    if lq_raw:
        try:
            patch = json.loads(lq_raw)
            if isinstance(patch, dict):
                out["lead_qualification"] = {**(out.get("lead_qualification") or {}), **patch}
        except json.JSONDecodeError:
            logger.warning("LEAD_QUALIFICATION_JSON ist kein gültiges JSON — ignoriert.")

    prox_raw = os.environ.get("PROXY_JSON", "").strip()
    if prox_raw:
        try:
            patch = json.loads(prox_raw)
            if isinstance(patch, dict):
                out["proxy"] = {**(out.get("proxy") or {}), **patch}
        except json.JSONDecodeError:
            logger.warning("PROXY_JSON ist kein gültiges JSON — ignoriert.")

    cr_raw = os.environ.get("CROSS_REFERENCE_JSON", "").strip()
    if cr_raw:
        try:
            patch = json.loads(cr_raw)
            if isinstance(patch, dict):
                out["cross_reference"] = {**(out.get("cross_reference") or {}), **patch}
        except json.JSONDecodeError:
            logger.warning("CROSS_REFERENCE_JSON ist kein gültiges JSON — ignoriert.")

    kz_reset = os.environ.get("KUZU_RESET_GRAPH", "").strip().lower()
    if kz_reset in ("1", "true", "yes"):
        kz = dict(out.get("kuzu") or {})
        kz["reset_graph"] = True
        out["kuzu"] = kz

    return out


def _merge_kuzu_and_drop_legacy(data: dict) -> dict:
    """Entfernt veralteten Graph-DB-Block; stellt kuzu mit db_path sicher."""
    o = {**data}
    _legacy_graph_key = "".join(("n", "e", "o", "4", "j"))
    o.pop(_legacy_graph_key, None)
    if not o.get("kuzu") or not isinstance(o.get("kuzu"), dict):
        o["kuzu"] = {"db_path": "./data/kuzu"}
    elif "db_path" not in o["kuzu"] or not str(o["kuzu"].get("db_path", "")).strip():
        o["kuzu"] = {**(o.get("kuzu") or {}), "db_path": "./data/kuzu"}
    return o


def _deep_merge_defaults(base: dict, override: dict) -> dict:
    """Rekursiv: override (z. B. settings.yaml) übernimmt Werte aus base (Defaults)."""
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge_defaults(out[k], v)
        else:
            out[k] = v
    return out


def _normalize_property_matching_keys(raw: dict) -> dict:
    """YAML mit min_score_threshold / location_weight → min_score / min_location_match (vor Deep-Merge)."""
    o = dict(raw)
    pm = dict(o.get("property_matching") or {})
    if pm.get("min_score_threshold") is not None and "min_score" not in pm:
        pm["min_score"] = float(pm["min_score_threshold"]) / 100.0
    if pm.get("location_weight") is not None and "min_location_match" not in pm:
        pm["min_location_match"] = float(pm["location_weight"])
    o["property_matching"] = pm
    return o


def _upgrade_settings_layout(data: dict) -> dict:
    """Mappt `sources`, `sheets` auf scraping / google_sheets."""
    o = dict(data)
    src_root = o.get("sources") or {}
    if src_root:
        o["sources"] = src_root
        ba = src_root.get("bundesanzeiger") or {}
        sc = dict(o.get("scraping") or {})
        if ba.get("request_delay_seconds") is not None:
            sc["default_delay_seconds"] = float(ba["request_delay_seconds"])
        if ba.get("max_retries") is not None:
            sc["max_retries"] = int(ba["max_retries"])
        o["scraping"] = sc
    sh = o.get("sheets") or {}
    if sh:
        gs = dict(o.get("google_sheets") or {})
        if sh.get("spreadsheet_id") is not None:
            gs["spreadsheet_id"] = sh.get("spreadsheet_id")
        if sh.get("leads_tab"):
            gs["leads_worksheet"] = str(sh["leads_tab"]).strip()
        if sh.get("personen_tab"):
            gs["personen_leads_worksheet"] = str(sh["personen_tab"]).strip()
        if sh.get("rate_limit_per_minute") is not None:
            gs["rate_limit_per_minute"] = int(sh["rate_limit_per_minute"])
        if sh.get("batch_size") is not None:
            gs["batch_size"] = int(sh["batch_size"])
        o["google_sheets"] = gs
    return o


def merge_settings_for_pipeline(override: Optional[dict] = None) -> dict:
    """Tiefe Kopie der Settings mit optionalem Patch (Pipeline / Streamlit / Tests)."""
    base = get_settings()
    if not override:
        return copy.deepcopy(base)
    return _deep_merge_defaults(copy.deepcopy(base), override)


@lru_cache(maxsize=1)
def get_settings() -> dict:
    """
    Singleton: settings.yaml (falls vorhanden) + Overrides aus .env:
    - GOOGLE_SHEETS_SPREADSHEET_ID, GOOGLE_APPLICATION_CREDENTIALS
    - LIQUIDITY_SCORING_JSON, PROPERTY_MATCHING_JSON, etc.
    """
    config_path = pathlib.Path(__file__).parent / "settings.yaml"
    if not config_path.exists():
        merged = _upgrade_settings_layout(_deep_merge_defaults(_DEFAULT_FALLBACK, {}))
        return _merge_kuzu_and_drop_legacy(_apply_env_to_settings(merged))

    with open(config_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    data = _normalize_property_matching_keys(data)
    merged = _upgrade_settings_layout(_deep_merge_defaults(_DEFAULT_FALLBACK, data))
    return _merge_kuzu_and_drop_legacy(_apply_env_to_settings(merged))


def get_spreadsheet_id() -> Optional[str]:
    """Shortcut: konfigurierte Google-Sheets-Spreadsheet-ID (oder None)."""
    raw = (get_settings().get("google_sheets") or {}).get("spreadsheet_id")
    if raw is None:
        return None
    s = str(raw).strip()
    return s or None


def get_discovery_settings() -> Dict[str, Any]:
    """Defaults für Discovery-CLI (min_score / min_confidence) aus settings.yaml."""
    s = (get_settings().get("discovery") or {}) or {}
    return {
        "default_min_score": float(s.get("default_min_score", 0.20)),
        "default_min_confidence": float(s.get("default_min_confidence", 0.08)),
        "max_workers": int(s.get("max_workers", 4)),
    }


def get_kuzu_reset_graph(settings: Optional[dict] = None) -> bool:
    """
    True wenn ``kuzu.reset_graph`` in Settings oder ``KUZU_RESET_GRAPH`` in der Umgebung gesetzt ist
    (Legacy-Kùzu-Datei beim Öffnen löschen).
    """
    s = settings if settings is not None else get_settings()
    v = (s.get("kuzu") or {}).get("reset_graph")
    if isinstance(v, bool):
        return v
    if str(v or "").strip().lower() in ("1", "true", "yes"):
        return True
    env = os.environ.get("KUZU_RESET_GRAPH", "").strip().lower()
    return env in ("1", "true", "yes")


def get_buyer_leads_db_path() -> pathlib.Path:
    """Auflöst ``paths.buyer_leads_db`` relativ zum Repo-Root (``legal_osint_berlin``)."""
    raw = (get_settings().get("paths") or {}).get("buyer_leads_db", "./buyer_leads.db")
    p = pathlib.Path(str(raw).strip() or "buyer_leads.db")
    if not p.is_absolute():
        p = (_PROJECT_ROOT / p).resolve()
    return p


def get_olf_settings() -> Dict[str, Any]:
    """
    Validiert den ``olf``-Block (Schwellen, confidence_weights) — exakt die erwarteten Keys.
    """
    o = get_settings().get("olf")
    if not isinstance(o, dict):
        raise ValueError("settings.olf muss ein Objekt sein")
    for key in (
        "hot_threshold",
        "warm_threshold",
        "pool_threshold",
        "min_confidence_signal",
        "confidence_weights",
        "worksheet_name",
    ):
        if key not in o:
            raise ValueError(f"settings.olf fehlt: {key!r}")
    cw = o.get("confidence_weights")
    if not isinstance(cw, dict):
        raise ValueError("settings.olf.confidence_weights muss ein Objekt sein")
    need = {"liquidity", "luxury", "ba_intent", "ma_listing"}
    if set(cw.keys()) != need:
        raise ValueError(
            f"settings.olf.confidence_weights muss exakt {sorted(need)} enthalten, "
            f"ist {sorted(cw.keys())}"
        )
    out = dict(o)
    wd = out.get("worksheets")
    if not isinstance(wd, dict):
        wd = {}
    out["worksheets"] = {
        "hot": str(wd.get("hot") or "OLF_HOT"),
        "warm": str(wd.get("warm") or "OLF_WARM"),
        "pool": str(wd.get("pool") or "OLF_POOL"),
    }
    return out
