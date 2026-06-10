# PokeSnipe — Pokémon auction sniper

A Windows desktop app that finds Japanese Pokémon-card auctions, filters them by
**price** and **time left**, studies recently **sold** listings to estimate market
value, and recommends a smart **max bid** — then hands you a **1-click link to Buyee**
to place it yourself.

It reads **Yahoo! Auctions Japan** (which Buyee proxies) because that's where the
real, structured data — including *sold* prices — lives. Every Yahoo auction maps to a
Buyee item page, so the "Open on Buyee" button takes you straight to the listing.

## Quick start

Double-click **`run.bat`** (or from a terminal):

```powershell
.\.venv\Scripts\python.exe main.py
```

### Discord bot (scrape + snipe in Discord)

Prefer a bot over the desktop window? `bot.py` runs the same engine as a Discord bot:
a **5-hour monitoring update** posts new underpriced / ending-soon deals to a channel,
plus slash commands (`/snipe`, `/scan`, `/watch`, `/status`, `/here`). Setup and commands
are in **[BOT.md](BOT.md)**. Launch with `run_bot.bat` or `.\.venv\Scripts\python.exe bot.py`.

## How to use

1. **Quick search** (sidebar) for a one-off look, or **＋ New watch** to save a search.
2. For good recommendations, make queries **specific** and use:
   - **Must include** — e.g. `308, SSR` so only the exact card is counted.
   - **Exclude** — e.g. `PSA, BGS, 鑑定, セット` to drop graded copies / lots that skew the price.
   - **Item types** — restrict to Single / Sealed / Lot / Accessory (none checked = all).
   - **Ending within (hrs)** — only show auctions closing soon.
3a. In the results header you can also filter on the fly by **type**, **Hide weak matches**
   (low title-relevance), or **Only BID / WATCH**, and re-sort.
3. Read the **comps bar**: market value (median of sold), the p25–p75 range, how many
   comps were used, and a **confidence** badge.
4. Each card shows a **decision**:
   - **BID** — current price is below your target ceiling and comps are solid.
   - **WATCH** — looks good but comps are thin/volatile; eyeball it before bidding.
   - **PASS** — already at/above market or your ceiling.
   - **NO DATA** — no usable sold comps; refine the query.
5. **Recommended max** = market value × *target factor* (default 0.85 → aim to win ~15%
   under market). **All-in est.** adds your Buyee/forwarding fees.
6. Click **Open on Buyee →** to place the bid yourself.

## How the bid is calculated

- Pulls up to 50 recently **sold** listings for the comps query.
- Drops buy-now (即決) and flea-market crossposts, applies your include/exclude words,
  then trims statistical outliers (Tukey IQR fence).
- **Grade-aware cohorts.** Sold comps are split into **raw** vs **graded** (PSA/BGS/CGC/ARS),
  and per-grade where there's enough data — because a PSA10 can be worth several times the
  raw card. Each active listing is valued against the *matching* cohort (a PSA10 listing is
  compared to PSA10 sales, a raw one to raw sales). The comps bar shows both markets.
- **Market value** = median of the trimmed, matched cohort. Confidence reflects how many
  comps remain and how tight the spread is.
- **Recommended max bid** = `market × target_factor`, rounded to your increment.
- **Type-matched cohorts.** Every listing is classified as **single / sealed / lot /
  accessory** and priced *only* against sold comps of the same kind — a bulk lot is never
  compared to single-card prices, so it can't masquerade as a steal. Not enough same-kind
  comps → honest **NO DATA** rather than a misleading number.
- **Relevance score** (the ⌖ % on each card) measures how well the listing title matches your
  query (character-level, works for Japanese). Weak matches are down-ranked and flagged, which
  catches "wrong card, similar keywords" cases automatically.
- **Settle-factor + plausibility.** The deal score is tempered by how *settled* a price is
  (an auction days from closing with no bids will climb, so it scores lower), and a listing
  priced far below its comps is flagged to **verify** (it's usually a different card,
  condition, or a bulk lot — not a steal).
- If the comps lookup fails or a query has no sold history, active listings still show
  (as **NO DATA**); the watch never dies.

## Price history

Every time a saved watch runs, the market value, confidence, and counts are snapshotted to
`data/history.json`. The comps bar shows a **trend sparkline** with the % change, so you can
tell whether a card's market is rising or falling before you commit. (Quick searches aren't
saved, so they don't accumulate history.)

Tune the target factor, rounding, and fee model in **⚙ Settings**. Set *JPY per USD* > 0
to show USD estimates.

## Notes / limits

- No official API exists — the app parses Yahoo's public search pages. If Yahoo changes
  its markup, the scraper (`app/scraper.py`) may need a small selector update.
- Active-listing "time left" is parsed from the relative display; treat it as approximate
  and remember Buyee's bid cutoff is *earlier* than the real auction end.
- This tool **recommends**; it never logs in or bids for you. You place every bid.
- Be reasonable with refresh frequency so you don't hammer the site.

## Project layout

```
main.py            desktop entry point (pywebview window + js_api bridge)
cli.py             headless runner: python cli.py "<query>" --require ... --exclude ...
app/scraper.py     Yahoo active (HTML) + sold comps (JSON); grade + item-type detection
app/bidlogic.py    type/grade cohorts, confidence, recommendation, Buyee fee model
app/match.py       character-bigram title relevance (Japanese-friendly)
app/core.py        orchestrates a watch -> listings + recommendations + history
app/store.py       JSON persistence (data/config.json, data/history.json)
app/ui/            index.html / styles.css / app.js
diag.py            multi-scenario diagnostic harness against the live site
```

## Re-verify after changes

```powershell
.\.venv\Scripts\python.exe cli.py "リザードンVMAX SSR 308" --require "308,SSR" --exclude "PSA,BGS"
.\.venv\Scripts\python.exe smoke_api.py     # tests the API bridge
.\.venv\Scripts\python.exe test_launch.py   # launches + auto-closes the window
```
