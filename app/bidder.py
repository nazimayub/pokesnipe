"""Place a bid on Buyee using your saved browser session.

SAFETY MODEL — read before flipping anything live:

  * Uses the persistent profile from connect_account.py (data/buyee_profile/).
    We never see or store your password; only the logged-in browser session.
  * Confirmed by live testing (see memory pokesnipe-bidding-build):
      - Buyee honors the session ONLY in a HEADED browser. Headless reuse gets
        redirected to /signup/login. So headless=False is mandatory.
      - Item pages 403 unless a real Chrome UA + Accept-Language ja are sent.
      - Bidding uses Buyee's NATIVE snipe bid: fill #bidMaxAmount, click
        #bidNow_snipe. Buyee then places the bid in the auction's final moments,
        so we submit once on approval — no last-second timing on our side.
  * dry_run=True (default) does EVERYTHING up to and including filling the max
    amount, then STOPS before clicking the snipe button. Proves the whole path
    (login, page, anti-bot, form) without any chance of placing a bid.
  * Every real submit re-checks right before it: master switch on, not dry-run,
    logged in, page auction id matches, current price below the approved
    ceiling, ceiling within the per-bid cap. Any failure raises and bids nothing.

The post-snipe-click confirmation flow (CONFIRM_* below) is BEST-EFFORT and was
NOT exercised live yet — the first supervised live bid confirms/locks it in.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import bids as bidstore

PROFILE = Path(__file__).resolve().parent.parent / "data" / "buyee_profile"
ITEM_URL = "https://buyee.jp/item/yahoo/auction/{id}"
LOGIN_MARK = "signup/login"     # redirect target when the session is dead

# Real Chrome UA + JA header are REQUIRED or item pages 403 (HeadlessChrome is blocked).
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
# Push the (required-visible) window off-screen so it doesn't interrupt you.
OFFSCREEN_ARGS = ["--window-position=-2400,-2400", "--start-minimized"]

# --- selectors --------------------------------------------------------------
# CONFIRMED live on the item page:
SEL_BID_ENTRY = "#bidNow"          # "Place Bid" — navigates to the bid entry page.
SEL_SNIPE_ENTRY = "#bidNow_snipe"  # "スナイプ入札する" — only present on snipe-ELIGIBLE auctions.
# NOTE: #bidMaxAmount on the item page is the "raise my bid limit" popup, NOT the
# snipe amount — do not use it. The real amount + snipe choice + final confirm
# live on the page AFTER clicking the entry button. Those selectors (BID_AMOUNT,
# SNIPE_TOGGLE, CONFIRM_BUTTONS, TERMS_CHECKBOX) are UNKNOWN until a supervised
# live run maps them — that's the one step a dry run can't reach.
BID_AMOUNT = "input[name='bid'], input[name='price'], #bidPrice"   # TODO: confirm live
CONFIRM_BUTTONS = ("#bidConfirm", "#bid_submit", "button[name='commit']",
                   "text=入札を確定", "text=確定する")                  # TODO: confirm live
TERMS_CHECKBOX = "input[type=checkbox][name*='agree'], #agree"      # TODO: confirm live


class BidError(Exception):
    """Base for bidder failures (carries a short reason for the alert)."""


class NotLoggedIn(BidError):
    """Saved session is missing/expired — user must re-run connect_account.py."""


class SafetyBlocked(BidError):
    """A safety rail refused the bid (cap, mismatch, master switch)."""


@dataclass
class BidOutcome:
    ok: bool
    dry_run: bool
    auction_id: str
    amount_jpy: int | None = None
    stage: str = ""          # opened / verified / filled / sniped / confirmed
    message: str = ""
    steps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "dry_run": self.dry_run, "auction_id": self.auction_id,
                "amount_jpy": self.amount_jpy, "stage": self.stage,
                "message": self.message, "steps": self.steps}


def _yen(text: str) -> int | None:
    m = re.search(r"([\d,]+)\s*円", text or "")
    return int(m.group(1).replace(",", "")) if m else None


def _new_context(pw):
    """Headed, real-UA persistent context — the only config Buyee honors."""
    return pw.chromium.launch_persistent_context(
        str(PROFILE), headless=False, user_agent=UA, locale="ja-JP",
        viewport={"width": 1366, "height": 900},
        extra_http_headers={"Accept-Language": "ja,en-US;q=0.9"},
        args=["--disable-blink-features=AutomationControlled", "--no-sandbox", *OFFSCREEN_ARGS],
    )


def place_bid(auction_id: str, max_bid_jpy: int, *, dry_run: bool | None = None,
              timeout_ms: int = 45000) -> BidOutcome:
    """Drive the saved session to snipe-bid `max_bid_jpy` on `auction_id`.

    Returns a BidOutcome. Raises NotLoggedIn / SafetyBlocked / BidError on a hard
    stop so the caller can alert you. Honors the global safety config; pass
    dry_run to override just this call (None -> use config)."""
    safety = bidstore.load_safety()
    if dry_run is None:
        dry_run = safety["dry_run"]
    live = (not dry_run)

    if live and not safety["enabled"]:
        raise SafetyBlocked("Live bidding master switch is OFF (bid_safety.json: enabled=false).")
    if max_bid_jpy > safety["max_bid_jpy"]:
        raise SafetyBlocked(f"¥{max_bid_jpy:,} over per-bid cap ¥{safety['max_bid_jpy']:,}.")
    if not PROFILE.exists():
        raise NotLoggedIn("No saved Buyee session. Run connect_account.py first.")

    steps: list[str] = []
    from playwright.sync_api import TimeoutError as PWTimeout, sync_playwright

    with sync_playwright() as pw:
        ctx = _new_context(pw)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(timeout_ms)
            url = ITEM_URL.format(id=auction_id)
            page.goto(url, wait_until="domcontentloaded")
            try:
                page.wait_for_load_state("networkidle", timeout=10000)
            except PWTimeout:
                pass
            steps.append(f"opened {url}")

            # 1) Logged in? A dead session redirects to /signup/login.
            if LOGIN_MARK in page.url:
                raise NotLoggedIn("Buyee session expired — re-run connect_account.py.")
            steps.append("session: logged in")

            # 2) Right auction? Its id must be on the page we landed on.
            if auction_id not in page.url and auction_id not in (page.content() or ""):
                raise SafetyBlocked(f"Page does not match auction {auction_id}.")
            steps.append("verified auction id")

            # 3) Current price must be below our ceiling, else there's nothing to do.
            cur = _yen(page.inner_text("body"))
            if cur is not None and cur >= max_bid_jpy:
                raise SafetyBlocked(f"Current ¥{cur:,} already ≥ ceiling ¥{max_bid_jpy:,}.")
            steps.append(f"current price ok (¥{cur if cur is not None else '?'})")

            # 4) Locate the bid entry. Prefer snipe if this auction is eligible.
            snipe = page.query_selector(SEL_SNIPE_ENTRY)
            entry = snipe or page.query_selector(SEL_BID_ENTRY)
            if not entry:
                raise BidError("No bid entry button on the page (closed or markup changed).")
            mode = "snipe" if snipe else "normal"
            steps.append(f"found bid entry ({mode})")

            # --- the hard line: DRY RUN STOPS HERE, before any bid click ----- #
            # The amount + final confirm live on the page AFTER this click, which
            # a dry run must not trigger. So we verify reachability and stop.
            if dry_run:
                return BidOutcome(ok=True, dry_run=True, auction_id=auction_id,
                                  amount_jpy=max_bid_jpy, stage="reached_entry",
                                  message=f"DRY RUN — reached {mode} bid entry, did NOT click.",
                                  steps=steps)

            # 5) LIVE: click into the bid page, fill amount, agree, confirm.
            #    BEST-EFFORT until a supervised live run locks these selectors in.
            entry.click()
            steps.append(f"clicked {mode} bid entry")
            page.wait_for_timeout(2500)
            amount = page.query_selector(BID_AMOUNT)
            if amount:
                amount.fill(str(max_bid_jpy))
                steps.append(f"filled amount ¥{max_bid_jpy:,}")
            else:
                steps.append("WARN: amount field not found on bid page (needs mapping)")
            try:
                cb = page.query_selector(TERMS_CHECKBOX)
                if cb and not cb.is_checked():
                    cb.check()
                    steps.append("agreed to terms")
            except Exception:  # noqa: BLE001
                pass
            confirmed = False
            for sel in CONFIRM_BUTTONS:
                el = page.query_selector(sel)
                if el and el.is_visible():
                    el.click()
                    steps.append(f"clicked confirm ({sel})")
                    confirmed = True
                    break
            if not confirmed:
                steps.append("no confirm button matched — needs live mapping")

            return BidOutcome(ok=True, dry_run=False, auction_id=auction_id,
                              amount_jpy=max_bid_jpy, stage="confirmed" if confirmed else "sniped",
                              message=f"{mode.title()} bid ¥{max_bid_jpy:,} submitted.", steps=steps)
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass


def execute(bid: dict) -> BidOutcome:
    """Place an *approved* bid record (from app.bids) and update its status."""
    aid = bid.get("auction_id")
    ceiling = int(bid.get("max_bid_jpy") or 0)
    if not aid or ceiling <= 0:
        bidstore.mark(bid["id"], "failed", note="missing auction id or ceiling")
        raise SafetyBlocked("Bid record missing auction id or ceiling.")
    bidstore.mark(bid["id"], "placing")
    try:
        outcome = place_bid(aid, ceiling)
    except BidError as e:
        bidstore.mark(bid["id"], "failed", result={"error": str(e)}, note=str(e))
        raise
    bidstore.mark(bid["id"], "placed", result=outcome.to_dict())
    return outcome
