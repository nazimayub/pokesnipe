"""Always-on sniper — fires approved bids in the final seconds before close.

Run alongside the monitor:
    .venv\\Scripts\\python.exe sniper.py            # loop forever
    .venv\\Scripts\\python.exe sniper.py --once     # one pass (for testing)

It only ever touches bids you've already APPROVED (status == 'approved').
Until you set bid_safety.json -> {"enabled": true, "dry_run": false}, every
"placement" is a dry run that fills the form and stops before submit, logged to
data/snipe.log. So it's safe to leave running today while we test the timing.

Adaptive sleep: it naps ~15s when nothing is close, but as an approved auction
nears its end it tightens up so the bid lands inside the snipe-lead window.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

from app import bids as bidstore
from app.bidder import BidError, NotLoggedIn, execute
from app.scraper import JST

# The sniper logs ¥ / ⚠ / → ; a Windows console in cp932/cp1252 would raise
# UnicodeEncodeError on print and kill the loop. Force UTF-8 on our streams.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

LOG = Path(__file__).resolve().parent / "data" / "snipe.log"
IDLE_SLEEP = 15.0      # seconds between polls when nothing is imminent
TIGHT_SLEEP = 1.0      # seconds between polls when a snipe is near


def log(msg: str) -> None:
    line = f"{datetime.now(JST).isoformat(timespec='seconds')}  {msg}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        print(line.encode("ascii", "replace").decode("ascii"), flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def _alert_logged_out() -> None:
    # Hook point: the Discord bot tails this state; for now a loud log line.
    log("⚠ LOGGED OUT — Buyee session expired. Run connect_account.py to reconnect. "
        "Approved bids will NOT be placed until then.")


def run_due() -> int:
    """Place every bid that's due. Returns how many we acted on."""
    due = bidstore.due_for_snipe()
    for bid in due:
        aid = bid.get("auction_id")
        ceil = bid.get("max_bid_jpy")
        secs = bidstore.seconds_to_end(bid)
        safety = bidstore.load_safety()
        if secs is not None and secs < safety["min_lead_seconds"]:
            bidstore.mark(bid["id"], "skipped",
                          note=f"too close to close ({secs:.0f}s) — Buyee cutoff risk")
            log(f"SKIP {aid} — only {secs:.0f}s left, under min lead.")
            continue
        mode = "DRY-RUN" if (safety["dry_run"] or not safety["enabled"]) else "LIVE"
        log(f"SNIPE [{mode}] {aid} up to ¥{ceil:,} ({secs:.0f}s left) — {bid.get('title','')[:50]}")
        try:
            outcome = execute(bid)
            log(f"  → {outcome.stage}: {outcome.message}")
            for s in outcome.steps:
                log(f"      · {s}")
        except NotLoggedIn as e:
            _alert_logged_out()
            log(f"  → FAILED {aid}: {e}")
        except BidError as e:
            log(f"  → FAILED {aid}: {e}")
        except Exception as e:  # noqa: BLE001 — never let one bid kill the loop
            log(f"  → ERROR {aid}: {type(e).__name__}: {e}")
    return len(due)


def _next_sleep() -> float:
    """Tighten the poll interval as the soonest approved auction approaches."""
    safety = bidstore.load_safety()
    lead = safety["snipe_lead_seconds"]
    soonest = None
    for b in bidstore.all_bids():
        if b["status"] != "approved":
            continue
        s = bidstore.seconds_to_end(b)
        if s is None:
            continue
        soonest = s if soonest is None else min(soonest, s)
    if soonest is None:
        return IDLE_SLEEP
    # Wake a touch before the lead window opens, but never spin faster than TIGHT.
    margin = soonest - lead - 2
    if margin <= 5:
        return TIGHT_SLEEP
    return min(IDLE_SLEEP, margin)


def main() -> int:
    ap = argparse.ArgumentParser(description="PokeSnipe end-of-auction sniper")
    ap.add_argument("--once", action="store_true", help="run one pass and exit")
    args = ap.parse_args()

    safety = bidstore.load_safety()
    mode = "DRY-RUN" if (safety["dry_run"] or not safety["enabled"]) else "LIVE"
    log(f"Sniper starting [{mode}] — per-bid cap ¥{safety['max_bid_jpy']:,}, "
        f"daily cap ¥{safety['daily_cap_jpy']:,}, lead {safety['snipe_lead_seconds']}s.")

    if args.once:
        n = run_due()
        log(f"Single pass done — acted on {n} bid(s).")
        return 0

    while True:
        try:
            run_due()
            time.sleep(_next_sleep())
        except KeyboardInterrupt:
            log("Sniper stopped (keyboard interrupt).")
            return 0
        except Exception as e:  # noqa: BLE001
            log(f"loop error: {type(e).__name__}: {e}")
            time.sleep(IDLE_SLEEP)


if __name__ == "__main__":
    sys.exit(main())
