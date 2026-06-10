"""Bid lifecycle store — the spine of the approve-then-snipe flow.

A *bid* moves through these states:

    pending   -> a deal cleared your thresholds; waiting for your tap
    approved  -> you tapped "Bid up to ¥X"; queued for the sniper
    placing   -> the sniper is in the bid form right now
    placed    -> bid submitted on Buyee (or dry-run logged it)
    skipped   -> you declined, or it no longer qualified at snipe time
    failed    -> the bidder hit an error (logged out, selector, price moved)
    expired   -> the auction ended before we acted

Everything is persisted to data/bids.json so a reboot never loses an approval.
Safety caps live in data/bid_safety.json (see DEFAULT_SAFETY) and are enforced
here at approve time AND again in the bidder right before submit — belt and braces.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .scraper import JST

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
BIDS_PATH = DATA_DIR / "bids.json"
SAFETY_PATH = DATA_DIR / "bid_safety.json"

# Master safety rails. dry_run + enabled together gate every real bid:
# a live bid requires enabled=True AND dry_run=False. Defaults are deliberately
# the safe corner (off + dry-run) so a fresh install can never spend money.
DEFAULT_SAFETY: dict = {
    "enabled": False,          # master switch for placing real bids
    "dry_run": True,           # True -> log the bid, never click final submit
    "max_bid_jpy": 30000,      # hard ceiling per single auction
    "daily_cap_jpy": 100000,   # total placed across a JST day
    "snipe_lead_seconds": 12,  # fire the bid this many seconds before close
    "min_lead_seconds": 5,     # too close to close -> skip (Buyee cutoff is early)
}

OPEN_STATES = {"pending", "approved", "placing"}
TERMINAL_STATES = {"placed", "skipped", "failed", "expired"}


# --------------------------------------------------------------------------- #
# persistence
# --------------------------------------------------------------------------- #
def _now() -> str:
    return datetime.now(JST).isoformat()


def load_safety() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not SAFETY_PATH.exists():
        SAFETY_PATH.write_text(json.dumps(DEFAULT_SAFETY, indent=2), encoding="utf-8")
        return dict(DEFAULT_SAFETY)
    try:
        raw = json.loads(SAFETY_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return dict(DEFAULT_SAFETY)
    return {**DEFAULT_SAFETY, **raw}


def save_safety(patch: dict) -> dict:
    cur = load_safety()
    cur.update(patch)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SAFETY_PATH.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    return cur


def _load() -> list[dict]:
    if not BIDS_PATH.exists():
        return []
    try:
        return json.loads(BIDS_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []


def _save(bids: list[dict]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BIDS_PATH.write_text(json.dumps(bids, ensure_ascii=False, indent=2), encoding="utf-8")


def all_bids() -> list[dict]:
    return _load()


def get(bid_id: str) -> dict | None:
    return next((b for b in _load() if b["id"] == bid_id), None)


def _put(bid: dict) -> None:
    bids = _load()
    for i, b in enumerate(bids):
        if b["id"] == bid["id"]:
            bids[i] = bid
            _save(bids)
            return
    bids.append(bid)
    _save(bids)


# --------------------------------------------------------------------------- #
# lifecycle
# --------------------------------------------------------------------------- #
def _ends_at_iso(listing: dict) -> str | None:
    """Best end-time we have: explicit ends_at, else now + ends_in_seconds."""
    if listing.get("ends_at"):
        return listing["ends_at"]
    secs = listing.get("ends_in_seconds")
    if secs is None:
        return None
    return (datetime.now(JST) + timedelta(seconds=int(secs))).isoformat()


def create_pending(listing: dict, watch_name: str = "") -> dict:
    """Turn a scored listing (row from core.run_watch) into a pending bid.

    De-dupes on auction_id: if an open bid already exists for this auction we
    return it untouched, so repeated scans don't spam duplicate approvals.
    """
    aid = listing.get("auction_id")
    if aid:
        existing = next(
            (b for b in _load() if b.get("auction_id") == aid and b["status"] in OPEN_STATES),
            None,
        )
        if existing:
            return existing

    rec = listing.get("rec") or {}
    bid = {
        "id": uuid.uuid4().hex[:10],
        "auction_id": aid,
        "title": listing.get("title"),
        "buyee_url": listing.get("buyee_url"),
        "yahoo_url": listing.get("yahoo_url"),
        "watch_name": watch_name,
        "recommended_max": rec.get("max_bid"),
        "decision": rec.get("decision"),
        "deal_score": rec.get("deal_score"),
        "max_bid_jpy": None,                       # set when you approve
        "current_price_at_alert": listing.get("current_price"),
        "ends_at": _ends_at_iso(listing),
        "status": "pending",
        "created_at": _now(),
        "approved_at": None,
        "placed_at": None,
        "result": None,
        "note": "",
    }
    _put(bid)
    return bid


def _spent_today() -> int:
    """Sum of placed (non-dry-run) bids for the current JST day."""
    today = datetime.now(JST).date().isoformat()
    total = 0
    for b in _load():
        if b["status"] != "placed":
            continue
        res = b.get("result") or {}
        if res.get("dry_run"):
            continue
        if (b.get("placed_at") or "")[:10] == today:
            total += int(b.get("max_bid_jpy") or 0)
    return total


def approve(bid_id: str, max_bid_jpy: int) -> tuple[dict | None, str | None]:
    """Approve a pending bid with a ceiling. Enforces the safety caps here and
    returns (bid, error). error is a human string if the cap was hit."""
    bid = get(bid_id)
    if not bid:
        return None, "Bid not found."
    if bid["status"] not in ("pending", "skipped"):
        return bid, f"Already {bid['status']}."
    safety = load_safety()
    max_bid_jpy = int(max_bid_jpy)
    if max_bid_jpy <= 0:
        return bid, "Max bid must be positive."
    if max_bid_jpy > safety["max_bid_jpy"]:
        return bid, (f"¥{max_bid_jpy:,} exceeds the per-bid cap "
                     f"(¥{safety['max_bid_jpy']:,}). Raise it in bid_safety.json if intended.")
    if _spent_today() + max_bid_jpy > safety["daily_cap_jpy"]:
        return bid, (f"Would exceed today's daily cap (¥{safety['daily_cap_jpy']:,}). "
                     f"Already committed ¥{_spent_today():,}.")
    bid["max_bid_jpy"] = max_bid_jpy
    bid["status"] = "approved"
    bid["approved_at"] = _now()
    _put(bid)
    return bid, None


def skip(bid_id: str, note: str = "declined") -> dict | None:
    bid = get(bid_id)
    if not bid:
        return None
    bid["status"] = "skipped"
    bid["note"] = note
    _put(bid)
    return bid


def mark(bid_id: str, status: str, result: dict | None = None, note: str = "") -> dict | None:
    bid = get(bid_id)
    if not bid:
        return None
    bid["status"] = status
    if result is not None:
        bid["result"] = result
    if note:
        bid["note"] = note
    if status == "placed":
        bid["placed_at"] = _now()
    _put(bid)
    return bid


def due_for_snipe(now: datetime | None = None) -> list[dict]:
    """Approved bids whose close time is within the snipe lead window — i.e. it's
    time to go place them. Also flips long-past auctions to 'expired'."""
    now = now or datetime.now(JST)
    safety = load_safety()
    lead = safety["snipe_lead_seconds"]
    due = []
    for b in _load():
        if b["status"] != "approved":
            continue
        ends_at = b.get("ends_at")
        if not ends_at:
            continue
        try:
            end = datetime.fromisoformat(ends_at)
        except ValueError:
            continue
        if end.tzinfo is None:
            end = end.replace(tzinfo=JST)
        secs_left = (end - now).total_seconds()
        if secs_left <= -120:
            mark(b["id"], "expired", note="auction closed before snipe")
            continue
        if secs_left <= lead:
            due.append(b)
    return due


def seconds_to_end(bid: dict, now: datetime | None = None) -> float | None:
    now = now or datetime.now(JST)
    if not bid.get("ends_at"):
        return None
    try:
        end = datetime.fromisoformat(bid["ends_at"])
    except ValueError:
        return None
    if end.tzinfo is None:
        end = end.replace(tzinfo=JST)
    return (end - now).total_seconds()
