"""Generate the consolidated PokeSnipe findings report (HTML) from the audit dataset,
so every figure and link in it is real and verifiable."""
import io, sys, csv, statistics, html
from urllib.parse import quote
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

e = html.escape
rows = list(csv.DictReader(open("data/backtest_audit.csv", encoding="utf-8-sig")))
for r in rows:
    r["sold_price"] = int(r["sold_price"]); r["market_value_LOO"] = int(r["market_value_LOO"])
    r["max_bid_0.85"] = int(r["max_bid_0.85"])

wins = [r for r in rows if r["result"] == "WIN"]
win_rate = len(wins) / len(rows) * 100
med_disc = statistics.median([int(r["discount_%"]) for r in wins if r["discount_%"]])
products = sorted({r["product"] for r in rows})
CLOSED = "https://auctions.yahoo.co.jp/closedsearch/closedsearch?p={}"

# sample rows: a few wins + a couple of losses, with verifiable links
sample = (wins[:3] + [r for r in rows if r["result"] == "lose"][:2])

def row_html(r):
    cls = "win" if r["result"] == "WIN" else "lose"
    disc = f"{r['discount_%']}%" if r["discount_%"] else "—"
    return (f"<tr><td>{e(r['title'][:40])}</td><td class='n'>{r['sold_price']:,}</td>"
            f"<td class='n'>{r['market_value_LOO']:,}</td><td class='n'>{r['max_bid_0.85']:,}</td>"
            f"<td class='{cls}'>{r['result']}</td><td class='n'>{disc}</td>"
            f"<td><a href='{e(r['verify_url'])}'>verify ↗</a></td></tr>")

cite_list = "".join(
    f"<li>{e(p)} — <a href='{e(CLOSED.format(quote(p)))}'>sold listings ↗</a></li>"
    for p in products)
sample_rows = "".join(row_html(r) for r in sample)

HTML = f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><title>PokeSnipe — Findings</title>
<style>
@page{{size:A4;margin:18mm 16mm}}*{{box-sizing:border-box}}
body{{font-family:"Segoe UI",system-ui,sans-serif;color:#1c2430;line-height:1.5;font-size:11.5px;margin:0}}
h1{{font-size:30px;margin:0 0 4px;color:#1a2740}}
h2{{font-size:17px;margin:24px 0 8px;color:#1a2740;border-bottom:2px solid #5b8cff;padding-bottom:4px}}
h3{{font-size:13px;margin:14px 0 5px}}
p{{margin:6px 0}}code,.mono{{font-family:Consolas,monospace;background:#eef1f6;padding:1px 5px;border-radius:4px;font-size:10.5px}}
pre{{background:#0f1115;color:#e7eaf0;padding:11px 13px;border-radius:8px;font-family:Consolas,monospace;font-size:9.5px;line-height:1.45;overflow-x:auto}}
table{{border-collapse:collapse;width:100%;margin:8px 0;font-size:10px}}
th,td{{border:1px solid #d3dae6;padding:5px 7px;text-align:left}}th{{background:#eef2fb;color:#1a2740}}
td.n,th.n{{text-align:right}}tr:nth-child(even) td{{background:#f7f9fc}}
a{{color:#2b59d6;text-decoration:none}}.win{{color:#1a8a4f;font-weight:700}}.lose{{color:#9aa3b2}}
.fix{{color:#1a8a4f;font-weight:650}}.bad{{color:#c0392b}}
.cover{{text-align:center;padding-top:64mm;page-break-after:always}}.cover .sub{{color:#5a6678;font-size:14px;margin-top:8px}}
.cover .meta{{color:#8893a4;font-size:11px;margin-top:38px}}
.lede{{color:#44505f;font-size:12px;background:#f2f6ff;border-left:3px solid #5b8cff;padding:8px 12px;border-radius:0 6px 6px 0}}
.kpi{{display:inline-block;border:1px solid #d3dae6;border-radius:9px;padding:7px 13px;margin:3px 6px 3px 0;text-align:center}}
.kpi .v{{font-size:20px;font-weight:700;color:#1a2740}}.kpi .k{{font-size:9px;color:#6b7280;text-transform:uppercase}}
.sec{{page-break-inside:avoid}}.small{{color:#8893a4;font-size:10px}}ul{{margin:6px 0;padding-left:20px}}li{{margin:3px 0}}
.tag{{display:inline-block;padding:1px 8px;border-radius:20px;font-size:9.5px;font-weight:700}}
.bid{{background:#10301f;color:#27c281}}.watch{{background:#33270c;color:#c98b1a}}.pass{{background:#e9edf2;color:#6b7280}}
</style></head><body>

<div class="cover"><div style="font-size:46px">◆</div>
<h1>PokeSnipe</h1>
<div class="sub">Findings Report — Pokémon auction-sniping assistant</div>
<div class="meta">Windows desktop app · Python + pywebview<br/>Prepared 2026-06-06 · figures &amp; links verifiable against live Yahoo! Auctions data</div></div>

<h2>1 · What it is</h2>
<p class="lede">A Windows desktop app that finds Japanese Pokémon-card auctions, filters by price / time /
item type, studies recently <b>sold</b> listings to estimate market value, recommends a smart maximum
bid, and hands you a one-click link to Buyee to place it. It recommends only — it never logs in or bids automatically.</p>

<h2>2 · Data-source findings</h2>
<p>Buyee exposes no API; it proxies Yahoo! Auctions Japan, whose pages carry clean data and whose auction
IDs map 1:1 to Buyee item URLs.</p>
<table>
<tr><th>Need</th><th>Source</th><th>Method (validated)</th></tr>
<tr><td>Active listings</td><td><span class="mono">/search/search</span></td><td>HTML — parse <span class="mono">li.Product</span></td></tr>
<tr><td><b>Sold comps</b></td><td><span class="mono">/closedsearch</span></td><td>JSON in <span class="mono">__NEXT_DATA__</span>; sold price = <span class="mono">price</span> field</td></tr>
<tr><td>Buyee link</td><td>—</td><td><span class="mono">buyee.jp/item/yahoo/auction/&lt;id&gt;</span></td></tr>
</table>
<p class="small">Gotchas: closed page is a React app with hashed CSS (use the embedded JSON); no-result queries
return HTTP 404 (handled as "no comps"); active end-times are relative/approximate.</p>

<h2 class="sec">3 · Engine design</h2>
<ul>
<li><b>Type cohorts</b> — every listing classified single / sealed / lot / accessory, singles further split
raw vs graded (PSA/BGS/CGC/ARS) and per-grade. Each listing is priced <b>only against comps of the same kind</b>.</li>
<li><b>Market value</b> = median of the IQR-trimmed cohort. <b>Recommended max bid</b> = market × target factor (default 0.85).</li>
<li><b>Tempering</b> — deal score scaled by confidence (comp count/spread), settle-factor (time-left + bids),
plausibility (price far below comps → verify), and relevance (character-bigram title match).</li>
<li><b>All-in estimate</b> — bid + Buyee service + shipping + payment fees (configurable).</li>
</ul>
<p>Decisions: <span class="tag bid">BID</span> <span class="tag watch">WATCH</span> <span class="tag pass">PASS</span> <span class="mono">NO_DATA</span>.</p>

<h2 class="sec">4 · Problems found &amp; fixed</h2>
<table>
<tr><th>Problem (found on live data)</th><th>Fix</th></tr>
<tr><td class="bad">No-result query (404) crashed the watch</td><td class="fix">404 → empty; comps failure non-fatal</td></tr>
<tr><td class="bad">Raw &amp; graded prices blended</td><td class="fix">grade cohorts (e.g. raw ¥9k vs PSA10 ¥172k)</td></tr>
<tr><td class="bad">Bulk lot faked a steal (BID 41)</td><td class="fix">type cohorts, no cross-type fallback → NO_DATA</td></tr>
<tr><td class="bad">Wrong cheap card flagged (BID 68)</td><td class="fix">relevance + plausibility → WATCH/verify</td></tr>
<tr><td class="bad">¥1 early-auction bait (score 55)</td><td class="fix">settle-factor → dropped to 13</td></tr>
</table>

<h2 class="sec">5 · Features</h2>
<p>Watchlist + quick search · comps-based bid recs · item-type filter · relevance score (⌖ %) ·
grade awareness · price-history sparkline · 1-click Buyee hand-off · configurable fee model &amp; target factor.</p>

<h2 class="sec">6 · Backtest findings (verifiable)</h2>
<p>Leave-one-out backtest: each sold auction valued against the <i>other</i> sold comps for the same pinned
product, then checked whether a 0.85×market ceiling would have won. <b>{len(rows)} real sold auctions</b> across
{len(products)} products.</p>
<div style="margin:8px 0">
<div class="kpi"><div class="v">{len(rows)}</div><div class="k">auctions</div></div>
<div class="kpi"><div class="v">{win_rate:.0f}%</div><div class="k">win rate @0.85</div></div>
<div class="kpi"><div class="v">{med_disc:.0f}%</div><div class="k">median discount</div></div>
</div>
<p><b>Biggest lesson:</b> a watch is only as good as its cohort is clean. Broad queries first produced a fake
~800% ROI (heterogeneous cohorts let the model "win" mislabeled junk); pinning each query to one product
collapsed that to realistic numbers. Graded cards are the tightest, most dependable cohort (price spread ≈ 0.06).</p>

<h3>Sample evaluated auctions — click to verify the winning price</h3>
<table>
<tr><th>title</th><th class="n">sold ¥</th><th class="n">market ¥ (LOO)</th><th class="n">max bid ¥</th><th>result</th><th class="n">disc</th><th>verify</th></tr>
{sample_rows}
</table>
<p class="small">Full dataset (all {len(rows)} rows with a link each) is in the companion
<b>PokeSnipe-Backtest-Audit.pdf</b> / <b>backtest_audit.csv</b>.
Reproduce: win = max_bid ≥ sold_price; discount = (market − sold) / market.</p>

<h3>Sources (sold-listing searches)</h3>
<ul class="small">{cite_list}</ul>

<h2 class="sec">7 · Tests</h2>
<pre>JS syntax ............ PASS    price-history ........ PASS
GUI launch ........... PASS    CLI live run ......... PASS
API bridge ........... PASS    full-stack UI test ... PASS (cards, comps, filters render live)</pre>

<h2 class="sec">8 · Limitations &amp; notes</h2>
<ul>
<li><b>Recommend-only</b> — never logs in or bids; you place every bid on Buyee.</li>
<li><b>Query precision is the #1 driver</b> — broad watches give low-confidence, untrustworthy recs.</li>
<li><b>Scraping is unofficial</b> — selectors may need updates if Yahoo changes markup; respect site terms.</li>
<li><b>Approximate end-times</b> on active listings; Buyee's bid cutoff is earlier than the real close.</li>
<li><b>Backtest "discount" = vs Japanese sold-median</b>, not guaranteed profit; ended links age out over time.</li>
</ul>

<p class="small" style="margin-top:20px;border-top:1px solid #d3dae6;padding-top:8px">
PokeSnipe · consolidated findings · generated 2026-06-06 from live Yahoo! Auctions data and the backtest audit dataset.</p>
</body></html>"""

open("REPORT.html", "w", encoding="utf-8").write(HTML)
print(f"wrote REPORT.html  ({len(rows)} rows, win_rate {win_rate:.0f}%, median discount {med_disc:.0f}%)")
