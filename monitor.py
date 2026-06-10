"""PokeSnipe monitor — watch cards and alert on profitable auctions.

For each tracked card it compares live Yahoo auctions to the TCGplayer market value and
fires an alert when an auction is (a) NEWLY listed and underpriced, or (b) ENDING SOON and
still underpriced. Alerts go to: a push notification (ntfy.sh -> your phone, even when away),
a local log + CSV, and a best-effort Windows toast. State is de-duped so you aren't spammed.

Run once:   .venv\\Scripts\\python.exe monitor.py
Loop:       .venv\\Scripts\\python.exe monitor.py --loop
(Schedule it with register_monitor_task.ps1 to run automatically.)
"""
from __future__ import annotations

import io, os, sys, json, csv, time, subprocess
from datetime import datetime, timedelta
from pathlib import Path

# Under pythonw.exe (scheduled task, no console) sys.stdout is None — redirect run output
# to a log file so prints don't crash and runs are traceable.
_DATADIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
os.makedirs(_DATADIR, exist_ok=True)
if sys.stdout is None:
    sys.stdout = sys.stderr = open(os.path.join(_DATADIR, "monitor_run.log"),
                                   "a", encoding="utf-8", buffering=1)
else:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import httpx
from app import core, store, fx, tcg, scraper, scraper_buynow
from app.core import _passes_require
from app.quality import quality
from app.tcg import HEADERS as TCG_HEADERS
from app.bidlogic import _round_to, RecSettings, compute_markets
from app.scraper import JST

DATA = Path(__file__).resolve().parent / "data"
CONFIG = DATA / "monitor_config.json"
STATE = DATA / "monitor_state.json"
ALERTS_LOG = DATA / "alerts.log"
ALERTS_CSV = DATA / "alerts.csv"

DEFAULT_CONFIG = {
    "interval_minutes": 20,
    "ntfy_topic": "",            # set to a private topic (e.g. "pokesnipe-karee-7h3k"); blank = no push
    "alert": {
        "min_spread_usd": 50,    # alert when (TCG value - current price) >= this
        "min_spread_pct": 25,    # and the spread is at least this % over current price
        "ending_within_h": 12,   # "ending soon" window
        "final_call_h": 2,       # re-alert window just before close
        "require_market_price": True,  # skip thin cards with no real TCG market price
        "max_alerts_per_card": 5,      # cap per scan so you aren't flooded
    },
    "watch": [
        {"name": "Mega Darkrai ex SAR 114/081", "yq": "メガダークライex 114/081",
         "req": ["114"], "exc": ["PSA", "BGS", "鑑定", "CGC"], "tq": "mega darkrai ex 114", "num": "114/081"},
        {"name": "Mega Gengar ex 240/193", "yq": "メガゲンガーex 240/193",
         "req": ["240"], "exc": ["PSA", "BGS", "鑑定", "CGC"], "tq": "mega gengar ex 240", "num": "240/193"},
        {"name": "Mega Darkrai ex 118/081", "yq": "メガダークライex 118/081",
         "req": ["118"], "exc": ["PSA", "BGS", "鑑定", "CGC"], "tq": "mega darkrai ex 118", "num": "118/081"},
    ],
}


def load_json(path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return default


def save_json(path, obj):
    DATA.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def get_config():
    if not CONFIG.exists():
        save_json(CONFIG, DEFAULT_CONFIG)
        return DEFAULT_CONFIG
    return load_json(CONFIG, DEFAULT_CONFIG)


# --- alert channels -------------------------------------------------------- #
def push_ntfy(topic, title, body, click):
    if not topic:
        return False
    try:
        httpx.post(f"https://ntfy.sh/{topic}", data=body.encode("utf-8"),
                   headers={"Title": title.encode("ascii", "replace").decode(),
                            "Click": click or "", "Tags": "fire,moneybag", "Priority": "high"},
                   timeout=10)
        return True
    except Exception:  # noqa: BLE001
        return False


def toast(title, body):
    """Best-effort Windows toast via BurntToast; silently no-ops if unavailable."""
    try:
        ps = (f"if (Get-Module -ListAvailable -Name BurntToast) {{ "
              f"Import-Module BurntToast; New-BurntToastNotification -Text "
              f"'{title}','{body[:120]}' }}")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       timeout=10, capture_output=True)
    except Exception:  # noqa: BLE001
        pass


def log_alert(row):
    DATA.mkdir(parents=True, exist_ok=True)
    with ALERTS_LOG.open("a", encoding="utf-8") as f:
        f.write(f"[{row['ts']}] {row['reason']} | {row['card']} | "
                f"¥{row['current']:,} ~${row['current_usd']} | TCG ${row['tcg']} | "
                f"+${row['spread']} (+{row['pct']}%) | {row['quality']} | ends {row['ends_h']}h | {row['buyee']}\n")
    new = not ALERTS_CSV.exists()
    with ALERTS_CSV.open("a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(row.keys()))
        if new:
            w.writeheader()
        w.writerow(row)


# --- core scan ------------------------------------------------------------- #
def _emit(row, reason, on_alert, config):
    """Fire one alert to every sink (log, CSV, ntfy push, toast, Discord)."""
    if row.get("ends_h") in ("", None):
        tail = row["quality"]
    else:
        tail = f"{row['quality']} · {row['bids']} bids · ends {row['ends_h']}h"
    title = f"\U0001F525 {row['card']} +${row['spread']} ({reason})"
    body = (f"{row['title']}\n¥{row['current']:,} (~${row['current_usd']:.0f}) vs TCG "
            f"${row['tcg']:.0f}  →  +${row['spread']:.0f} ({row['pct']}%)\n{tail}")
    print("  ALERT:", title)
    log_alert(row)
    push_ntfy(config.get("ntfy_topic"), title, body, row["buyee"])
    toast(title, body)
    if on_alert is not None:
        try:
            on_alert(row, reason, title, body)
        except Exception as e:  # noqa: BLE001 - a sink failure must not abort the scan
            print("  on_alert sink error:", e)


def scan(config, state, tc, rate, on_alert=None):
    a = config["alert"]
    settings = store.DEFAULTS["settings"]
    now = datetime.now(JST)
    fired = 0
    cap = a.get("max_alerts_per_card", 5)
    for p in config["watch"]:
        tv = tcg.market_value(p["tq"], p["num"], tc) if p.get("tq") else {}
        value = tv.get("price")  # USD, from TCGplayer (preferred cross-market value)
        if not value:
            # Fallback: value from Yahoo SOLD comps (trimmed median -> USD), so cards
            # with no TCG price (e.g. number-only watches) still get auto-alerts.
            try:
                comps = scraper.fetch_comps(p.get("comps_query") or p["yq"])
                rc = RecSettings(require_keywords=tuple(p.get("req", [])),
                                 exclude_keywords=tuple(p.get("exc", [])))
                mv = compute_markets(comps, rc)["all"].get("market_value")
                if mv:
                    value = mv / rate
            except Exception as e:  # noqa: BLE001 - fallback must not abort the scan
                print(f"  comps-value fallback failed for {p['name']}: {e}")
        if not value:
            if a.get("require_market_price", True):
                print(f"  skip {p['name']}: no TCG or comps value (thin)")
                continue
        types = p.get("types", "auctions")

        # --- auctions (Yahoo) ------------------------------------------------ #
        if types in ("auctions", "both"):
            res = core.run_watch(
                {"query": p["yq"], "require_keywords": p["req"], "exclude_keywords": p["exc"],
                 "max_results": 40, "sort": "end_soon"}, settings)
            per_card = 0
            for L in res["listings"]:
                cur = L["current_price"] or 0
                if not cur or not value:
                    continue
                cur_usd = cur / rate
                spread = value - cur_usd
                pct = spread / cur_usd * 100 if cur_usd else 0
                if spread < a["min_spread_usd"] or pct < a["min_spread_pct"]:
                    continue
                ends_h = L["ends_in_seconds"] / 3600 if L["ends_in_seconds"] else None
                aid = L["auction_id"]
                st = state.get(aid, {})
                reason = None
                if "new" not in st:
                    reason = "NEW underpriced"
                elif ends_h is not None and ends_h <= a["final_call_h"] and "final" not in st:
                    reason = "FINAL CALL — ending soon"
                elif ends_h is not None and ends_h <= a["ending_within_h"] and "ending" not in st:
                    reason = "ending soon"
                if not reason:
                    continue

                # Notify up to the per-card cap; mark state for ALL matches either way so the
                # same auction never re-pings as the same reason on the next scan.
                if per_card < cap:
                    q = quality(L["yahoo_url"])
                    qlabel = q["grade"] + (f" {q['note']}" if q["note"] else "")
                    row = {"ts": now.isoformat(timespec="minutes"), "reason": reason, "card": p["name"],
                           "title": L["title"][:60], "current": cur, "current_usd": round(cur_usd, 0),
                           "tcg": round(value, 0), "spread": round(spread, 0), "pct": round(pct),
                           "quality": qlabel, "ends_h": round(ends_h) if ends_h is not None else "",
                           "bids": L["bids"], "buyee": L["buyee_url"]}
                    _emit(row, reason, on_alert, config)
                    fired += 1
                    per_card += 1

                st["new"] = True
                if ends_h is not None and ends_h <= a["final_call_h"]:
                    st["final"] = True
                if ends_h is not None and ends_h <= a["ending_within_h"]:
                    st["ending"] = True
                st["last"] = now.isoformat(timespec="minutes")
                state[aid] = st

        # --- buy-now (Mercari / PayPay / Rakuma) ----------------------------- #
        if types in ("listings", "both") and value:
            try:
                buynow = scraper_buynow.fetch_buynow(p["yq"], max_results=40)
            except Exception as e:  # noqa: BLE001 - a buy-now fetch failure mustn't abort the scan
                print(f"  buy-now fetch failed for {p['name']}: {e}")
                buynow = []
            req = [k for k in (p.get("req") or []) if str(k).strip()]
            excl = [k.lower() for k in (p.get("exc") or []) if str(k).strip()]
            per_card = 0
            for L in buynow:
                title = L.title or ""
                if req and not _passes_require(title, req):
                    continue
                if excl and any(k in title.lower() for k in excl):
                    continue
                cur = L.price_jpy or 0
                if not cur:
                    continue
                cur_usd = cur / rate
                spread = value - cur_usd
                pct = spread / cur_usd * 100 if cur_usd else 0
                if spread < a["min_spread_usd"] or pct < a["min_spread_pct"]:
                    continue
                bid = "bn:" + L.item_id  # state key, namespaced so it can't clash with auctions
                st = state.get(bid, {})
                if "new" in st:
                    continue  # buy-now has no ending phases — alert once per listing
                reason = "NEW buy-now underpriced"
                if per_card < cap:
                    row = {"ts": now.isoformat(timespec="minutes"), "reason": reason, "card": p["name"],
                           "title": title[:60], "current": cur, "current_usd": round(cur_usd, 0),
                           "tcg": round(value, 0), "spread": round(spread, 0), "pct": round(pct),
                           "quality": f"buy-now · {L.marketplace}", "ends_h": "", "bids": 0,
                           "buyee": L.buyee_url}
                    _emit(row, reason, on_alert, config)
                    fired += 1
                    per_card += 1
                st["new"] = True
                st["last"] = now.isoformat(timespec="minutes")
                state[bid] = st
    return fired


def prune_state(state):
    cutoff = (datetime.now(JST) - timedelta(days=7)).isoformat()
    return {k: v for k, v in state.items() if v.get("last", "9999") >= cutoff}


def run_once(on_alert=None):
    config = get_config()
    state = load_json(STATE, {})
    try:
        rate, _ = fx.usd_to_jpy()
    except Exception as e:  # noqa: BLE001
        print("FX fetch failed:", e); return
    print(f"[{datetime.now(JST):%Y-%m-%d %H:%M}] scanning {len(config['watch'])} cards "
          f"(FX ¥{rate:.1f}/$, push={'on' if config.get('ntfy_topic') else 'OFF'})")
    try:
        with httpx.Client(headers=TCG_HEADERS, timeout=20, follow_redirects=True) as tc:
            fired = scan(config, state, tc, rate, on_alert=on_alert)
    finally:
        # Release the headless Chromium (only launched if a buy-now watch ran).
        try:
            scraper_buynow.fetch_browser.shutdown()
        except Exception:  # noqa: BLE001
            pass
    save_json(STATE, prune_state(state))
    print(f"  done — {fired} new alert(s). Log: {ALERTS_LOG}")
    return fired


def main():
    if "--loop" in sys.argv:
        config = get_config()
        interval = config.get("interval_minutes", 20) * 60
        print(f"Looping every {interval//60} min. Ctrl+C to stop.")
        while True:
            try:
                run_once()
            except Exception as e:  # noqa: BLE001
                print("scan error:", e)
            time.sleep(interval)
    else:
        run_once()


if __name__ == "__main__":
    main()
