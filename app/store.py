"""JSON-backed persistence for watches and settings."""
from __future__ import annotations

import json
import uuid
from copy import deepcopy
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CONFIG_PATH = DATA_DIR / "config.json"

DEFAULTS: dict = {
    "settings": {
        "rec": {
            "target_factor": 0.85,
            "bid_increment": 100,
            "exclude_fixed_price": True,
            "exclude_fleamarket": True,
            "min_comps": 4,
        },
        "fees": {
            "service_fee_jpy": 300,
            "service_fee_pct": 0.0,
            "domestic_shipping_jpy": 700,
            "intl_shipping_jpy": 0,
            "payment_fee_pct": 0.0,
            "jpy_per_usd": 0.0,
        },
    },
    "watches": [],
}

WATCH_DEFAULTS: dict = {
    "name": "",
    "query": "",
    "comps_query": "",        # blank -> use query
    "sort": "end_soon",
    "price_min": None,
    "price_max": None,
    "max_results": 40,
    "ends_within_hours": None,  # None -> no time filter
    "exclude_keywords": [],
    "require_keywords": [],
    "include_types": [],        # [] -> all item types
    "target_factor": None,      # None -> use global
    "enabled": True,
}

HISTORY_PATH = DATA_DIR / "history.json"
HISTORY_CAP = 250


def _merge(base: dict, override: dict) -> dict:
    out = deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_PATH.exists():
        save(DEFAULTS)
        return deepcopy(DEFAULTS)
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return deepcopy(DEFAULTS)
    cfg = _merge(DEFAULTS, raw)
    cfg["watches"] = [_merge(WATCH_DEFAULTS, w) for w in cfg.get("watches", [])]
    return cfg


def save(cfg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )


# --- watch CRUD ------------------------------------------------------------ #
def add_watch(cfg: dict, watch: dict) -> dict:
    w = _merge(WATCH_DEFAULTS, watch)
    w["id"] = uuid.uuid4().hex[:10]
    cfg.setdefault("watches", []).append(w)
    save(cfg)
    return w


def update_watch(cfg: dict, watch_id: str, patch: dict) -> dict | None:
    for i, w in enumerate(cfg.get("watches", [])):
        if w.get("id") == watch_id:
            patch.pop("id", None)
            cfg["watches"][i] = _merge(w, patch)
            save(cfg)
            return cfg["watches"][i]
    return None


def delete_watch(cfg: dict, watch_id: str) -> bool:
    before = len(cfg.get("watches", []))
    cfg["watches"] = [w for w in cfg.get("watches", []) if w.get("id") != watch_id]
    save(cfg)
    delete_history(watch_id)
    return len(cfg["watches"]) < before


def update_settings(cfg: dict, patch: dict) -> dict:
    cfg["settings"] = _merge(cfg.get("settings", {}), patch)
    save(cfg)
    return cfg["settings"]


# --- price history --------------------------------------------------------- #
def _load_history() -> dict:
    if not HISTORY_PATH.exists():
        return {}
    try:
        return json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def append_history(watch_id: str, snapshot: dict) -> None:
    if not watch_id:
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    hist = _load_history()
    series = hist.get(watch_id, [])
    series.append(snapshot)
    hist[watch_id] = series[-HISTORY_CAP:]
    HISTORY_PATH.write_text(json.dumps(hist, ensure_ascii=False), encoding="utf-8")


def get_history(watch_id: str) -> list:
    return _load_history().get(watch_id, [])


def delete_history(watch_id: str) -> None:
    hist = _load_history()
    if watch_id in hist:
        hist.pop(watch_id)
        HISTORY_PATH.write_text(json.dumps(hist, ensure_ascii=False), encoding="utf-8")
