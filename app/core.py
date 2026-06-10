"""Orchestrator: run a watch end-to-end and attach bid recommendations."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import httpx

from . import scraper, scraper_buynow, store
from .bidlogic import (
    FeeSettings,
    RecSettings,
    compute_markets,
    filter_comps,
    recommend,
    recommend_buynow,
)
from .cards import looks_like_number, number_matches
from .scraper import HEADERS, JST


def _passes_require(title: str, req: list[str]) -> bool:
    """All require keywords must be in the title; collector-number tokens are
    matched fuzzily so formatting variants (114-081, 114 081, full-width) pass."""
    low = title.lower()
    for k in req:
        if looks_like_number(k):
            if not number_matches(k, title):
                return False
        elif k.lower() not in low:
            return False
    return True


def _rec_settings(cfg_rec: dict, watch: dict) -> RecSettings:
    rs = RecSettings(
        target_factor=cfg_rec.get("target_factor", 0.85),
        bid_increment=cfg_rec.get("bid_increment", 100),
        exclude_fixed_price=cfg_rec.get("exclude_fixed_price", True),
        exclude_fleamarket=cfg_rec.get("exclude_fleamarket", True),
        min_comps=cfg_rec.get("min_comps", 4),
        exclude_keywords=tuple(watch.get("exclude_keywords") or ()),
        require_keywords=tuple(watch.get("require_keywords") or ()),
        include_types=tuple(watch.get("include_types") or ()),
    )
    if watch.get("target_factor"):
        rs.target_factor = float(watch["target_factor"])
    return rs


def _ref_terms(watch: dict) -> list[str]:
    """Reference terms for relevance scoring: query words + required keywords."""
    terms = list((watch.get("query") or "").split())
    terms += [k for k in (watch.get("require_keywords") or []) if k.strip()]
    return terms


def _fee_settings(cfg_fees: dict) -> FeeSettings:
    return FeeSettings(**{k: cfg_fees[k] for k in FeeSettings().__dict__ if k in cfg_fees})


def run_watch(watch: dict, settings: dict) -> dict:
    """Scrape active + comps for one watch, return listings with recommendations."""
    rec_cfg = _rec_settings(settings.get("rec", {}), watch)
    fee_cfg = _fee_settings(settings.get("fees", {}))
    query = watch["query"]
    comps_query = (watch.get("comps_query") or "").strip() or query

    result = {
        "watch_id": watch.get("id"),
        "name": watch.get("name") or query,
        "query": query,
        "comps_query": comps_query,
        "fetched_at": datetime.now(JST).isoformat(),
        "error": None,
        "comps_error": None,
        "stats": None,
        "markets": None,
        "listings": [],
        "count": 0,
    }

    # Active listings are essential; comps are best-effort (a failure there just
    # means NO_DATA recs, not a dead watch).
    try:
        with httpx.Client(headers=HEADERS, timeout=25, follow_redirects=True) as client:
            with ThreadPoolExecutor(max_workers=2) as ex:
                f_comps = ex.submit(scraper.fetch_comps, comps_query, client=client)
                f_active = ex.submit(
                    scraper.fetch_active,
                    query,
                    max_results=watch.get("max_results", 40),
                    sort=watch.get("sort", "end_soon"),
                    price_min=watch.get("price_min"),
                    price_max=watch.get("price_max"),
                    client=client,
                )
                try:
                    comps = f_comps.result()
                except Exception as e:  # noqa: BLE001
                    comps = []
                    result["comps_error"] = f"{type(e).__name__}: {e}"
                actives = f_active.result()
    except Exception as e:  # noqa: BLE001 - active fetch failed -> nothing to show
        result["error"] = f"{type(e).__name__}: {e}"
        return result

    markets = compute_markets(comps, rec_cfg)
    filtered = filter_comps(comps, rec_cfg)
    result["markets"] = markets
    result["stats"] = markets["all"]  # back-compat: blended cohort

    within = watch.get("ends_within_hours")
    excl = [k.lower() for k in (watch.get("exclude_keywords") or []) if k.strip()]
    req = [k for k in (watch.get("require_keywords") or []) if k.strip()]
    types = set(watch.get("include_types") or ())
    ref_terms = _ref_terms(watch)
    listings = []
    for a in actives:
        title = a.title.lower()
        if within is not None and a.ends_in_seconds is not None:
            if a.ends_in_seconds > within * 3600:
                continue
        if types and a.item_type not in types:
            continue
        if excl and any(k in title for k in excl):
            continue
        if req and not _passes_require(a.title, req):
            continue
        row = a.to_dict()
        row["rec"] = recommend(a, filtered, rec_cfg, fee_cfg, ref_terms).to_dict()
        listings.append(row)

    listings.sort(key=lambda r: r["rec"]["deal_score"], reverse=True)
    result["listings"] = listings
    result["count"] = len(listings)
    _record_history(watch, result)
    return result


def _record_history(watch: dict, result: dict) -> None:
    """Snapshot the market for saved watches so the UI can chart the trend."""
    wid = watch.get("id")
    if not wid:
        return
    m = result.get("markets") or {}
    raw, graded, allm = m.get("raw"), m.get("graded"), m.get("all")
    top = max((r["rec"]["deal_score"] for r in result["listings"]), default=0)
    snap = {
        "ts": result["fetched_at"],
        "raw": (raw or {}).get("market_value"),
        "graded": (graded or {}).get("market_value"),
        "market": (allm or {}).get("market_value"),
        "n": (allm or {}).get("n_used", 0),
        "confidence": (allm or {}).get("confidence"),
        "active": result["count"],
        "top_score": top,
    }
    try:
        store.append_history(wid, snap)
    except Exception:  # noqa: BLE001 - history is best-effort
        pass


def run_buynow_watch(watch: dict, settings: dict) -> dict:
    """Scrape buy-now (fixed-price) listings for one watch + price them vs Yahoo
    sold comps. Same filtering/cohort logic as auctions, instant-buy economics."""
    rec_cfg = _rec_settings(settings.get("rec", {}), watch)
    fee_cfg = _fee_settings(settings.get("fees", {}))
    query = watch["query"]
    comps_query = (watch.get("comps_query") or "").strip() or query

    result = {
        "watch_id": watch.get("id"), "name": watch.get("name") or query,
        "query": query, "comps_query": comps_query,
        "fetched_at": datetime.now(JST).isoformat(),
        "error": None, "comps_error": None, "stats": None,
        "listings": [], "count": 0, "kind": "buynow",
    }

    # Buy-now listings need Chromium (Buyee anti-bot); comps come from Yahoo (httpx).
    try:
        actives = scraper_buynow.fetch_buynow(query, max_results=watch.get("max_results", 40))
    except Exception as e:  # noqa: BLE001
        result["error"] = f"{type(e).__name__}: {e}"
        return result
    try:
        comps = scraper.fetch_comps(comps_query)
    except Exception as e:  # noqa: BLE001
        comps = []
        result["comps_error"] = f"{type(e).__name__}: {e}"

    markets = compute_markets(comps, rec_cfg)
    filtered = filter_comps(comps, rec_cfg)
    result["stats"] = markets["all"]

    excl = [k.lower() for k in (watch.get("exclude_keywords") or []) if k.strip()]
    req = [k for k in (watch.get("require_keywords") or []) if k.strip()]
    types = set(watch.get("include_types") or ())
    ref_terms = _ref_terms(watch)
    listings = []
    for a in actives:
        title = a.title.lower()
        if types and a.item_type not in types:
            continue
        if excl and any(k in title for k in excl):
            continue
        if req and not _passes_require(a.title, req):
            continue
        row = a.to_dict()
        row["rec"] = recommend_buynow(a, filtered, rec_cfg, fee_cfg, ref_terms)
        listings.append(row)

    listings.sort(key=lambda r: r["rec"]["deal_score"], reverse=True)
    result["listings"] = listings
    result["count"] = len(listings)
    return result


def run_watches(watches: list[dict], settings: dict, max_workers: int = 4) -> list[dict]:
    """Run several enabled watches concurrently."""
    active = [w for w in watches if w.get("enabled", True) and w.get("query")]
    if not active:
        return []
    with ThreadPoolExecutor(max_workers=min(max_workers, len(active))) as ex:
        return list(ex.map(lambda w: run_watch(w, settings), active))
