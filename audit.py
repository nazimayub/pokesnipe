"""Auditable backtest: emit every evaluated sold auction with a verifiable link.

Produces:
  data/backtest_audit.csv   — one row per evaluated auction (open in Excel, click links)
  AUDIT.html                — same data as a report with clickable citations (-> PDF)

Each row links to the real Yahoo auction page (still shows the winning price) so every
number can be checked by hand. Each product also cites its sold-search (closedsearch) URL.
"""
import io, sys, csv, statistics, html
from urllib.parse import quote
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from app import scraper
from app.bidlogic import RecSettings, filter_comps, _cohort_stats, _round_to
from app.scraper import ActiveListing

QUERIES = [
    {"q": "リザードンVMAX SSR 308", "require": ["308", "SSR"], "exclude": ["PSA", "BGS", "鑑定", "CGC"]},
    {"q": "ミュウex SAR 205",       "require": ["205", "SAR"], "exclude": ["PSA", "BGS", "鑑定"]},
    {"q": "リザードンVMAX SSR 308 PSA10", "require": ["PSA10", "308"], "exclude": []},
    {"q": "黒炎の支配者 BOX 未開封",  "require": ["BOX"],        "exclude": ["パック", "スリーブ", "プロモ"]},
]
FACTOR = 0.85
YAHOO = "https://page.auctions.yahoo.co.jp/jp/auction/{id}"
CLOSED = "https://auctions.yahoo.co.jp/closedsearch/closedsearch?p={q}"


def sold_to_active(s):
    return ActiveListing(s.auction_id, s.title, s.price, None, s.bids, "", 0, None,
                         s.grade, s.item_type, None, "", "")


def build():
    products = []   # (spec, source_url, rows)
    all_rows = []
    for spec in QUERIES:
        q = spec["q"]
        cfg = RecSettings(require_keywords=tuple(spec["require"]),
                          exclude_keywords=tuple(spec["exclude"]))
        filtered = filter_comps(scraper.fetch_comps(q), cfg)
        rows = []
        for item in filtered:
            others = [c for c in filtered if c.auction_id != item.auction_id]
            stats, cohort = _cohort_stats(sold_to_active(item), others, cfg)
            mv = stats.market_value
            if not mv:
                continue
            max_bid = _round_to(mv * FACTOR, cfg.bid_increment)
            won = max_bid >= item.price
            disc = round((mv - item.price) / mv * 100) if won else None
            row = {
                "product": q,
                "auction_id": item.auction_id,
                "title": item.title,
                "type": item.item_type,
                "grade": item.grade or "",
                "sold_price": item.price,
                "market_value_LOO": mv,
                "max_bid_0.85": max_bid,
                "result": "WIN" if won else "lose",
                "discount_%": disc if disc is not None else "",
                "confidence": stats.confidence,
                "verify_url": YAHOO.format(id=item.auction_id),
            }
            rows.append(row)
            all_rows.append(row)
        products.append((spec, CLOSED.format(q=quote(q)), rows))
    return products, all_rows


def write_csv(all_rows):
    path = "data/backtest_audit.csv"
    import os
    os.makedirs("data", exist_ok=True)
    cols = ["product", "auction_id", "title", "type", "grade", "sold_price",
            "market_value_LOO", "max_bid_0.85", "result", "discount_%",
            "confidence", "verify_url"]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(all_rows)
    return path


def agg(rows):
    wins = [r for r in rows if r["result"] == "WIN"]
    wr = len(wins) / len(rows) if rows else 0
    disc = [r["discount_%"] for r in wins if r["discount_%"] != ""]
    med = statistics.median(disc) if disc else 0
    return len(rows), len(wins), wr, med


def write_html(products, all_rows):
    e = html.escape
    n, nw, wr, med = agg(all_rows)
    conf_rows = [r for r in all_rows if r["confidence"] in ("high", "medium")]
    cn, cnw, cwr, cmed = agg(conf_rows)
    parts = []
    parts.append(f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><title>PokeSnipe Backtest Audit</title>
<style>
@page{{size:A4;margin:14mm 12mm}}*{{box-sizing:border-box}}
body{{font-family:"Segoe UI",system-ui,sans-serif;color:#1c2430;font-size:10px;line-height:1.4;margin:0}}
h1{{font-size:24px;margin:0 0 2px;color:#1a2740}}h2{{font-size:14px;margin:16px 0 4px;color:#1a2740;border-bottom:2px solid #5b8cff;padding-bottom:3px}}
.sub{{color:#5a6678;font-size:12px;margin-bottom:10px}}
table{{border-collapse:collapse;width:100%;margin:6px 0;font-size:9px}}
th,td{{border:1px solid #d3dae6;padding:3px 5px;text-align:left;vertical-align:top}}
th{{background:#eef2fb;color:#1a2740}}td.n,th.n{{text-align:right}}
tr:nth-child(even) td{{background:#f8fafc}}
a{{color:#2b59d6;text-decoration:none}}
.win{{color:#1a8a4f;font-weight:700}}.lose{{color:#9aa3b2}}
.kpi{{display:inline-block;border:1px solid #d3dae6;border-radius:8px;padding:6px 12px;margin:3px 6px 3px 0;text-align:center}}
.kpi .v{{font-size:18px;font-weight:700;color:#1a2740}}.kpi .k{{font-size:9px;color:#6b7280;text-transform:uppercase}}
.cite{{font-size:9px;color:#444}}.small{{color:#8893a4;font-size:9px}}
.lede{{background:#f2f6ff;border-left:3px solid #5b8cff;padding:7px 10px;border-radius:0 6px 6px 0;font-size:10px;color:#44505f}}
</style></head><body>
<h1>◆ PokeSnipe — Backtest Audit</h1>
<div class="sub">Every evaluated sold auction, with a clickable link to verify its winning price · 2026-06-06</div>
<div class="lede">Method: leave-one-out — each sold auction is valued against the <i>other</i> sold comps for the same
pinned product, then we check whether a 0.85×market ceiling would have won. Click any <b>verify</b> link to open
the real (ended) Yahoo auction page, which still displays the winning price. Each product cites its sold-search URL.</div>
<div style="margin:10px 0">
  <div class="kpi"><div class="v">{n}</div><div class="k">auctions evaluated</div></div>
  <div class="kpi"><div class="v">{nw}</div><div class="k">would-win @0.85</div></div>
  <div class="kpi"><div class="v">{wr*100:.0f}%</div><div class="k">win rate (all)</div></div>
  <div class="kpi"><div class="v">{cwr*100:.0f}%</div><div class="k">win rate (confident)</div></div>
  <div class="kpi"><div class="v">{cmed:.0f}%</div><div class="k">median discount (confident)</div></div>
</div>
<p class="small">Reproduce: win = max_bid_0.85 ≥ sold_price; discount = (market_value_LOO − sold_price) / market_value_LOO.
Full dataset also in <b>data/backtest_audit.csv</b>.</p>
""")
    for spec, source_url, rows in products:
        nn, nnw, nwr, nmed = agg(rows)
        parts.append(f"""<h2>{e(spec['q'])}</h2>
<div class="cite">Source (sold listings): <a href="{e(source_url)}">{e(source_url)}</a><br/>
Filters — require: {e(', '.join(spec['require']) or '—')} · exclude: {e(', '.join(spec['exclude']) or '—')} ·
n={nn}, would-win={nnw} ({nwr*100:.0f}%), median discount={nmed:.0f}%</div>
<table>
<tr><th>auction id</th><th>title</th><th>type</th><th>grade</th><th class="n">sold ¥</th>
<th class="n">market ¥ (LOO)</th><th class="n">max bid ¥</th><th>result</th><th class="n">disc</th><th>conf</th><th>verify</th></tr>""")
        for r in rows:
            cls = "win" if r["result"] == "WIN" else "lose"
            disc = f"{r['discount_%']}%" if r["discount_%"] != "" else "—"
            parts.append(
                f"<tr><td>{e(r['auction_id'])}</td><td>{e(r['title'][:46])}</td>"
                f"<td>{e(r['type'])}</td><td>{e(r['grade'])}</td>"
                f"<td class='n'>{r['sold_price']:,}</td><td class='n'>{r['market_value_LOO']:,}</td>"
                f"<td class='n'>{r['max_bid_0.85']:,}</td>"
                f"<td class='{cls}'>{r['result']}</td><td class='n'>{disc}</td><td>{e(r['confidence'])}</td>"
                f"<td><a href='{e(r['verify_url'])}'>verify ↗</a></td></tr>")
        parts.append("</table>")
    parts.append("""<p class="small" style="margin-top:14px;border-top:1px solid #d3dae6;padding-top:6px">
PokeSnipe backtest audit · ended Yahoo auction pages show the winning price for a limited time after close,
so some links may expire as Yahoo ages out old listings. Generated 2026-06-06.</p></body></html>""")
    with open("AUDIT.html", "w", encoding="utf-8") as f:
        f.write("".join(parts))
    return "AUDIT.html"


def main():
    print("Building auditable backtest…")
    products, all_rows = build()
    csv_path = write_csv(all_rows)
    html_path = write_html(products, all_rows)
    n, nw, wr, med = agg(all_rows)
    print(f"rows={n}  wins={nw}  win_rate={wr*100:.0f}%  median_discount={med:.0f}%")
    print("wrote", csv_path, "and", html_path)


if __name__ == "__main__":
    main()
