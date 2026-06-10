"""Send a TEST alert to the bound Discord channel — using a REAL current listing
from your watch list, so the Buyee link actually opens that item.

Posts via Discord's REST API using the bot token in data/bot_config.json, so it
doesn't need the gateway / won't disturb the running bot.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

from app import core, fx, store

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent
CFG = ROOT / "data" / "bot_config.json"
MCONFIG = ROOT / "data" / "monitor_config.json"


def stars(score: int) -> str:
    n = round(max(0, min(100, score)) / 20)
    return "★" * n + "☆" * (5 - n)


def top_real_listing():
    """Scan watch-card auctions (fast) and return the best-scored live listing, or None."""
    try:
        watches = json.loads(MCONFIG.read_text(encoding="utf-8")).get("watch", [])
    except Exception:  # noqa: BLE001
        watches = []
    s = store.load()["settings"]
    best = None
    for wc in watches:
        base = {"query": wc["yq"], "require_keywords": wc.get("req", []),
                "exclude_keywords": wc.get("exc", []), "max_results": 40, "sort": "end_soon"}
        try:
            for r in core.run_watch(base, s).get("listings", []):
                r["_card"] = wc["name"]
                if best is None or (r.get("rec") or {}).get("deal_score", 0) > (best.get("rec") or {}).get("deal_score", 0):
                    best = r
        except Exception:  # noqa: BLE001
            continue
    return best


def main() -> None:
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    token = (cfg.get("token") or "").strip()
    channel = cfg.get("alert_channel_id")
    if not token or not channel:
        raise SystemExit("Missing token or alert_channel_id in data/bot_config.json.")

    try:
        rate, _ = fx.usd_to_jpy()
    except Exception:  # noqa: BLE001
        rate = None

    def usd(j):
        return (f"${j / rate:,.0f}" if (j and rate) else (f"¥{j:,.0f}" if j else "—"))

    print("Finding a real current listing from your watch list…")
    row = top_real_listing()
    if row:
        rec = row.get("rec") or {}
        cur = row.get("current_price")
        mv = rec.get("market_value")
        url = row.get("buyee_url") or row.get("yahoo_url") or "https://buyee.jp/"
        embed = {
            "title": f"🔥 TEST — {row.get('_card', '')}",
            "description": (row.get("title", "")[:180]) + "\n✅ Alerts are working — this link opens the real item.",
            "url": url,
            "color": 0x2ECC71,
            "fields": [
                {"name": "Current", "value": usd(cur), "inline": True},
                {"name": "Market (JP comps)", "value": usd(mv), "inline": True},
                {"name": "Max bid", "value": usd(rec.get("max_bid")), "inline": True},
                {"name": "Rating", "value": f"{stars(rec.get('deal_score', 0))} {rec.get('deal_score',0)/20:.1f}/5", "inline": True},
                {"name": "Bids", "value": str(row.get("bids", 0)), "inline": True},
                {"name": "Place bid", "value": f"[Open this item on Buyee]({url})", "inline": False},
            ],
            "footer": {"text": "PokeSnipe · test alert · real listing · cadence every 24h"},
        }
        note = "🔔 **PokeSnipe test alert** (real listing — the link opens the item)"
    else:
        embed = {
            "title": "🔥 TEST ALERT",
            "description": "✅ Alerts are working. (No live watch-list listing right now, so this "
                           "one has no item link — real alerts always link to the actual item.)",
            "color": 0x2ECC71,
            "footer": {"text": "PokeSnipe · test alert · cadence every 24h"},
        }
        note = "🔔 **PokeSnipe test alert**"

    r = httpx.post(
        f"https://discord.com/api/v10/channels/{channel}/messages",
        headers={"Authorization": f"Bot {token}", "Content-Type": "application/json"},
        json={"content": note, "embeds": [embed]},
        timeout=20,
    )
    print(f"✅ Sent (HTTP {r.status_code})." if r.status_code in (200, 204)
          else f"❌ HTTP {r.status_code}: {r.text[:300]}")


if __name__ == "__main__":
    main()
