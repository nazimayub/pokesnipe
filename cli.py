"""Headless runner: python cli.py "ポケモンカード リザードン" [--within 24] [--max 30] [--factor 0.85]

Verifies the full pipeline (scrape active + comps -> recommend) and prints a table.
"""
from __future__ import annotations

import argparse
import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from app.core import run_watch
from app.store import DEFAULTS


def yen(v):
    return f"¥{v:,}" if isinstance(v, (int, float)) and v is not None else "—"


def fmt_time(secs):
    if secs is None:
        return "?"
    if secs <= 0:
        return "ended"
    d, r = divmod(secs, 86400)
    h, r = divmod(r, 3600)
    m, _ = divmod(r, 60)
    parts = [f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m" if (m and not d) else ""]
    return " ".join(p for p in parts if p) or "<1m"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--comps", default="", help="separate comps query (default: query)")
    ap.add_argument("--within", type=float, default=None, help="only ending within N hours")
    ap.add_argument("--max", type=int, default=30)
    ap.add_argument("--factor", type=float, default=None, help="target factor, e.g. 0.85")
    ap.add_argument("--sort", default="end_soon")
    ap.add_argument("--exclude", default="", help="comma-separated words to drop")
    ap.add_argument("--require", default="", help="comma-separated words that must all appear")
    args = ap.parse_args()
    excl = [w.strip() for w in args.exclude.split(",") if w.strip()]
    req = [w.strip() for w in args.require.split(",") if w.strip()]

    watch = {
        "query": args.query,
        "comps_query": args.comps,
        "max_results": args.max,
        "within_hours": args.within,
        "ends_within_hours": args.within,
        "sort": args.sort,
        "target_factor": args.factor,
        "exclude_keywords": excl,
        "require_keywords": req,
        "enabled": True,
    }
    res = run_watch(watch, DEFAULTS["settings"])

    if res["error"]:
        print("ERROR:", res["error"])
        return

    s = res["stats"]
    print(f"\nQuery: {res['query']!r}   comps: {res['comps_query']!r}")
    if s and s["market_value"]:
        print(f"Comps: market ¥{s['market_value']:,}  "
              f"(p25 ¥{s['p25']:,} / p75 ¥{s['p75']:,}, "
              f"range ¥{s['low']:,}–¥{s['high']:,})  "
              f"n={s['n_used']}/{s['n_total']}  confidence={s['confidence']}  "
              f"spread={s['spread_ratio']}")
    else:
        print("Comps: no usable sold data")
    print(f"Active listings (after filters): {res['count']}\n")

    hdr = f"{'score':>5} {'decision':<6} {'current':>9} {'max bid':>9} {'all-in':>9} {'ends':>7}  title"
    print(hdr)
    print("-" * len(hdr))
    for row in res["listings"][:25]:
        r = row["rec"]
        allin = r["all_in"]["total_jpy"] if r.get("all_in") else None
        print(f"{r['deal_score']:>5} {r['decision']:<6} {yen(row['current_price']):>9} "
              f"{yen(r['max_bid']):>9} {yen(allin):>9} {fmt_time(row['ends_in_seconds']):>7}  "
              f"{row['title'][:48]}")
    print("\nTop pick Buyee link:")
    if res["listings"]:
        top = res["listings"][0]
        print(" ", top["title"][:70])
        print(" ", top["buyee_url"])


if __name__ == "__main__":
    main()
