"""Backtest of PokeSnipe's bid recommendations against real sold-auction outcomes.

Method (leave-one-out, no leakage):
  For each closed/sold auction in a query, value it against the OTHER sold comps
  using the exact engine cohort logic, compute the recommended max bid at several
  target factors, and check whether that ceiling would have won the auction.

A snipe wins when max_bid >= the actual final price; you then pay ~the final price.
"Discount" = how far below the leave-one-out market value you'd have bought.
ROI assumes you resell at the market median. Fees are ignored (sourcing = bid).
"""
import io, sys, statistics
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from app import scraper
from app.bidlogic import RecSettings, filter_comps, _cohort_stats, _round_to
from app.scraper import ActiveListing

# Pin each query to ONE homogeneous product (require/exclude) so comps are apples-to-apples
# — that's how you'd actually configure a watch for sourcing.
QUERIES = [
    {"q": "リザードンVMAX SSR 308", "require": ["308", "SSR"], "exclude": ["PSA", "BGS", "鑑定", "CGC"]},
    {"q": "ミュウex SAR 205",       "require": ["205", "SAR"], "exclude": ["PSA", "BGS", "鑑定"]},
    {"q": "ナンジャモ SAR",          "require": ["SAR"],        "exclude": ["PSA", "BGS", "鑑定"]},
    {"q": "リザードンVMAX SSR 308 PSA10", "require": ["PSA10", "308"], "exclude": []},  # graded
    {"q": "黒炎の支配者 BOX 未開封",  "require": ["BOX"],        "exclude": ["パック", "スリーブ", "プロモ"]},
]
FACTORS = [0.70, 0.80, 0.85, 0.90, 0.95]


def cfg_for(spec):
    return RecSettings(require_keywords=tuple(spec["require"]),
                       exclude_keywords=tuple(spec["exclude"]))


def sold_to_active(s):
    return ActiveListing(
        auction_id=s.auction_id, title=s.title, current_price=s.price,
        buyout_price=None, bids=s.bids, postage="", ends_in_seconds=0,
        ends_at=None, grade=s.grade, item_type=s.item_type, image_url=None,
        yahoo_url="", buyee_url="")


def pct(x):
    return f"{x*100:.0f}%"


def main():
    # rows: (factor, won, paid, market, confidence, item_type)
    rows = []
    per_query = []
    print("Fetching sold data + running leave-one-out backtest…\n")
    for spec in QUERIES:
        q = spec["q"]
        cfg = cfg_for(spec)
        comps = scraper.fetch_comps(q)
        filtered = filter_comps(comps, cfg)
        if len(filtered) < 8:
            per_query.append((q, len(filtered), None, None))
            continue
        prices = sorted(c.price for c in filtered)
        spread = (prices[int(len(prices)*0.75)] - prices[int(len(prices)*0.25)]) / statistics.median(prices)
        q_eval = 0
        for item in filtered:
            others = [c for c in filtered if c.auction_id != item.auction_id]
            stats, cohort = _cohort_stats(sold_to_active(item), others, cfg)
            mv = stats.market_value
            if not mv:
                continue
            q_eval += 1
            for f in FACTORS:
                max_bid = _round_to(mv * f, cfg.bid_increment)
                won = max_bid >= item.price
                rows.append((f, won, item.price, mv, stats.confidence, item.item_type))
        per_query.append((q, len(filtered), q_eval, spread))

    # ---- aggregate ----
    def summarize(subset, label):
        print(f"\n=== {label} ===")
        print(f"{'factor':>6} {'evals':>6} {'win%':>6} {'med discount':>13} "
              f"{'med ROI(resell)':>16} {'med paid/mv':>12}")
        for f in FACTORS:
            ev = [r for r in subset if r[0] == f]
            if not ev:
                continue
            wins = [r for r in ev if r[1]]
            wr = len(wins) / len(ev)
            disc = [ (r[3]-r[2]) / r[3] for r in wins ] if wins else [0]
            roi = [ (r[3]-r[2]) / r[2] for r in wins if r[2] > 0 ] if wins else [0]
            paidmv = [ r[2]/r[3] for r in wins ] if wins else [0]
            print(f"{f:>6.2f} {len(ev):>6} {pct(wr):>6} {pct(statistics.median(disc)):>13} "
                  f"{pct(statistics.median(roi)):>16} {pct(statistics.median(paidmv)):>12}")

    print("\n" + "="*70)
    print("PER-QUERY SOLD-DATA COVERAGE (spread = p25-p75 / median; lower = cleaner cohort)")
    for q, n, ev, spread in per_query:
        sp = f"spread {spread:.2f}" if spread is not None else ""
        tail = (f"{ev:>3} evaluated  {sp}") if ev else "skipped (<8 comps)"
        print(f"  {n:>3} comps  {tail:<24}  {q}")

    summarize(rows, "ALL cohorts")
    summarize([r for r in rows if r[4] in ("high", "medium")],
              "CONFIDENT cohorts only (what the engine acts on)")

    # by item type at default factor 0.85
    print("\n=== By item type @ factor 0.85 ===")
    print(f"{'type':>10} {'evals':>6} {'win%':>6} {'avg discount':>13}")
    base = [r for r in rows if r[0] == 0.85]
    for t in ("single", "sealed", "lot", "accessory"):
        ev = [r for r in base if r[5] == t]
        if not ev:
            continue
        wins = [r for r in ev if r[1]]
        wr = len(wins)/len(ev)
        disc = [ (r[3]-r[2])/r[3] for r in wins ] if wins else [0]
        print(f"{t:>10} {len(ev):>6} {pct(wr):>6} {pct(statistics.mean(disc)):>13}")


if __name__ == "__main__":
    main()
