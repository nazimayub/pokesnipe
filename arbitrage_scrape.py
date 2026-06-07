"""Arbitrage report — live Yahoo auctions vs TCGplayer market value.

Per live auction: card QUALITY (read from each auction's condition + description), the
TCGplayer US market value, and the GROSS spread — PRE tax, PRE fees, PRE shipping. Live FX.
Cards with NO arbitrage are dropped. (No eBay valuation; no "best steals".)

Add cards in PRODUCTS: name, Yahoo query (yq), require (req), TCG query (tq), number (e.g. "114/081").
"""
import io, sys, csv, html
from concurrent.futures import ThreadPoolExecutor
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import httpx
from app import core, store, fx, tcg
from app.quality import quality
from app.tcg import HEADERS as TCG_HEADERS
from app.bidlogic import _round_to

e = html.escape
FACTOR = 0.85
ROWS_PER_CARD = 10

PRODUCTS = [
    {"name": "Mega Darkrai ex 118/081 (Abyss Eye)", "yq": "メガダークライex 118/081",
     "req": ["118"], "exc": ["PSA", "BGS", "鑑定", "CGC"], "tq": "mega darkrai ex 118", "num": "118/081"},
    {"name": "Mega Darkrai ex SAR 114/081 (Abyss Eye)", "yq": "メガダークライex 114/081",
     "req": ["114"], "exc": ["PSA", "BGS", "鑑定", "CGC"], "tq": "mega darkrai ex 114", "num": "114/081"},
    {"name": "Mega Gengar ex 240/193 (Mega Dream ex)", "yq": "メガゲンガーex 240/193",
     "req": ["240"], "exc": ["PSA", "BGS", "鑑定", "CGC"], "tq": "mega gengar ex 240", "num": "240/193"},
]


def main():
    rate, fx_src = fx.usd_to_jpy()
    print(f"Live FX: 1 USD = ¥{rate:.2f}\n")
    settings = store.DEFAULTS["settings"]
    kept, csv_rows, skipped = [], [], []

    with httpx.Client(headers=TCG_HEADERS, timeout=20, follow_redirects=True) as tc:
        for p in PRODUCTS:
            tv = tcg.market_value(p["tq"], p["num"], tc)
            value = tv.get("price")
            res = core.run_watch(
                {"query": p["yq"], "require_keywords": p["req"], "exclude_keywords": p["exc"],
                 "max_results": 40, "sort": "end_soon"}, settings)
            market = (res.get("stats") or {}).get("market_value")
            print(f"{p['name']}: TCG ${value} ({tv.get('basis')}, {tv.get('listings')} listings) "
                  f"| JP ¥{market or 0:,} | live={len(res['listings'])}")
            if not value:
                # thin market: no real sales-based price -> exclude, but record why
                skipped.append({"name": p["name"], "lowest": tv.get("lowest"),
                                "median_asking": tv.get("median_asking"),
                                "listings": tv.get("listings"), "url": tv.get("url")})
                continue
            if not market:
                continue
            rec_bid = _round_to(market * FACTOR, 100)
            if value <= rec_bid / rate:
                continue  # no arbitrage at the recommended bid -> drop card

            listings = res["listings"][:ROWS_PER_CARD]
            # read quality (condition + description) for the displayed auctions, concurrently
            with ThreadPoolExecutor(max_workers=6) as ex:
                quals = list(ex.map(lambda L: quality(L["yahoo_url"]), listings))

            rows = []
            for L, q in zip(listings, quals):
                cur = L["current_price"] or 0
                cur_usd = cur / rate if cur else None
                qlabel = q["grade"] + (f" · {q['note']}" if q["note"] else "")
                row = {"title": L["title"], "quality": qlabel,
                       "current_jpy": cur, "rec_bid_jpy": rec_bid, "tcg_usd": value,
                       "spread_now": round(value - cur_usd, 2) if cur_usd else "",
                       "ends_h": round(L["ends_in_seconds"]/3600) if L["ends_in_seconds"] else "",
                       "bids": L["bids"], "buyee": L["buyee_url"]}
                rows.append(row)
                csv_rows.append({"product": p["name"], "tcg_basis": tv.get("basis"),
                                 "tcg_url": tv.get("url"), **row})
            rows.sort(key=lambda r: (r["spread_now"] if r["spread_now"] != "" else -1), reverse=True)
            kept.append({"p": p, "tv": tv, "value": value, "market": market,
                         "rec_bid": rec_bid, "rows": rows})

    write_outputs(kept, csv_rows, rate, fx_src, skipped)


def write_outputs(kept, csv_rows, rate, fx_src, skipped=None):
    cols = ["product", "title", "quality", "current_jpy", "rec_bid_jpy", "tcg_usd",
            "spread_now", "ends_h", "bids", "tcg_basis", "tcg_url", "buyee"]
    with open("data/arbitrage_scrape.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(csv_rows)

    if not kept:
        sections = "<p class='verdict bad'>No arbitrage found across the tracked cards.</p>"
    else:
        sections = ""
        for k in kept:
            p, tv = k["p"], k["tv"]
            sections += f"""<h2>{e(p['name'])}</h2>
<p class="meta">TCGplayer value <b>${k['value']:,.2f}</b> <span class="cite">(market price ·
{tv.get('listings')} live listings · <a href="{e(tv.get('url',''))}">{e(tv.get('set',''))}</a>)</span>
· JP market <b>¥{k['market']:,}</b>
(~${k['market']/rate:,.0f}) · recommended bid <b>¥{k['rec_bid']:,}</b> (${k['rec_bid']/rate:,.0f})</p>
<table><tr><th>live Yahoo auction</th><th>quality (from description)</th><th class="n">current ¥</th>
<th class="n">rec. bid ¥</th><th class="n">TCG $</th><th class="n">spread @ current $</th>
<th class="n">bids</th><th class="n">ends</th><th>link</th></tr>"""
            for r in k["rows"]:
                sn = f"+${r['spread_now']:,.0f}" if (r["spread_now"] != "" and r["spread_now"] > 0) else \
                     (f"-${abs(r['spread_now']):,.0f}" if r["spread_now"] != "" else "—")
                sncls = "good" if (r["spread_now"] != "" and r["spread_now"] > 0) else "bad"
                ql = r["quality"]; qcls = "bad" if "⚠" in ql else ""
                sections += (f"<tr><td>{e(r['title'][:34])}</td><td class='{qcls}'>{e(ql)}</td>"
                             f"<td class='n'>¥{r['current_jpy']:,}</td><td class='n'>¥{r['rec_bid_jpy']:,}</td>"
                             f"<td class='n'>${r['tcg_usd']:,.0f}</td>"
                             f"<td class='n {sncls}'>{sn}</td><td class='n'>{r['bids']}</td>"
                             f"<td class='n'>{r['ends_h']}h</td>"
                             f"<td><a href='{e(r['buyee'])}'>bid ↗</a></td></tr>")
            sections += "</table>"

    thin = ""
    if skipped:
        thin = ("<h2>Excluded — no reliable TCGplayer market price (thin)</h2>"
                "<p class='meta'>These cards have no sales-based market price yet, only seller "
                "<i>asking</i> prices — which overstate value (e.g. Darkrai 118's real eBay auction "
                "cleared near $540 despite ~$1,250 asks). Excluded so they don't show phantom arbitrage.</p>"
                "<table><tr><th>card</th><th class='n'>asking median</th><th class='n'>lowest listing</th>"
                "<th class='n'># listings</th></tr>")
        for s in skipped:
            ma = f"${s['median_asking']:,.0f}" if s.get("median_asking") else "—"
            lo = f"${s['lowest']:,.0f}" if s.get("lowest") else "—"
            thin += (f"<tr><td>{e(s['name'])}</td><td class='n'>{ma}</td>"
                     f"<td class='n'>{lo}</td><td class='n'>{s.get('listings')}</td></tr>")
        thin += "</table>"

    doc = f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><title>PokeSnipe — Arbitrage vs TCGplayer</title><style>
@page{{size:A4;margin:15mm 12mm}}body{{font-family:"Segoe UI",system-ui,sans-serif;color:#1c2430;font-size:10px;line-height:1.4;margin:0}}
h1{{font-size:22px;color:#1a2740;margin:0 0 2px}}h2{{font-size:13.5px;color:#1a2740;border-bottom:2px solid #5b8cff;padding-bottom:3px;margin:14px 0 4px}}
.sub{{color:#5a6678;font-size:12px;margin-bottom:8px}}
table{{border-collapse:collapse;width:100%;margin:6px 0;font-size:9px}}th,td{{border:1px solid #d3dae6;padding:4px 5px;text-align:left;vertical-align:top}}
th{{background:#eef2fb}}td.n,th.n{{text-align:right;white-space:nowrap}}tr:nth-child(even) td{{background:#f8fafc}}
a{{color:#2b59d6;text-decoration:none}}.good{{color:#1a8a4f;font-weight:700}}.bad{{color:#c0392b;font-weight:700}}
.meta{{font-size:10px;color:#333;margin:3px 0}}.cite{{color:#8893a4}}.verdict{{font-size:12px}}
.lede{{background:#f2f6ff;border-left:3px solid #5b8cff;padding:8px 11px;border-radius:0 6px 6px 0;color:#44505f;font-size:10px}}
.small{{color:#8893a4;font-size:9px;margin-top:14px;border-top:1px solid #d3dae6;padding-top:6px}}
</style></head><body>
<h1>◆ PokeSnipe — Arbitrage vs TCGplayer (pre fees / shipping / tax)</h1>
<div class="sub">Live Yahoo auctions · TCGplayer US market value · quality read from each auction's description · 2026-06-07</div>
<div class="lede"><b>Value = TCGplayer market price</b> (US). <b>Quality</b> is read per auction from its Yahoo
condition + seller description. <b>Spread @ current</b> = TCG value − the auction's current price, with
<b>no fees, shipping, or tax</b>. Currency at the live rate <b>1 USD = ¥{rate:.2f}</b>
(<a href="{e(fx_src)}">source</a>). Cards without arbitrage at the recommended bid are omitted.</div>
{sections}
{thin}
<p class="small">Value = TCGplayer <b>market price</b> only (real sales). Cards with no sales-based price are
excluded as thin/unreliable (asking prices are never used as value). Quality reflects the seller's stated
condition/description — verify before bidding. Spread is the raw price gap PRE fees/shipping/tax/grading,
not net profit. Full data in data/arbitrage_scrape.csv. Generated 2026-06-07.</p>
</body></html>"""
    open("ARBITRAGE_SCRAPE.html", "w", encoding="utf-8").write(doc)
    print(f"\nwrote report — {len(kept)} cards with arbitrage")


if __name__ == "__main__":
    main()
