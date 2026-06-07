# PokeSnipe Monitor — alerts on profitable auctions

Watches your tracked cards and alerts when a live Yahoo auction is **underpriced vs the
TCGplayer market value** — either **newly listed** or **ending soon**.

## Run it
```powershell
.\.venv\Scripts\python.exe monitor.py          # one scan
.\.venv\Scripts\python.exe monitor.py --loop   # keep scanning every N minutes
```

## Run it automatically (recommended)
```powershell
powershell -ExecutionPolicy Bypass -File register_monitor_task.ps1 -Minutes 20
```
Creates a Windows Scheduled Task "PokeSnipe Monitor" that scans every 20 min in the
background (no window). Remove with:
```powershell
Unregister-ScheduledTask -TaskName "PokeSnipe Monitor" -Confirm:$false
```

## Where alerts go
- **`data/alerts.log`** and **`data/alerts.csv`** — every alert (card, current ¥, TCG $, spread, quality, ends-in, Buyee link). Always on, fully local.
- **Windows toast** — pops on your desktop (needs the BurntToast module: `Install-Module BurntToast`; optional).
- **Phone push (opt-in, OFF by default)** — see below. This is the only channel that sends data off your machine.

## Get alerts on your phone when you're away (optional, you enable it)
Push uses **ntfy.sh**, a free push service. Enabling it means each alert is sent to ntfy's
servers (external) under a topic name you pick — so choose a private, hard-to-guess topic.
1. Install the **ntfy** app (iOS/Android) and **subscribe** to a topic, e.g. `pokesnipe-karee-7h3k`.
2. Put that topic in `data/monitor_config.json` → `"ntfy_topic": "pokesnipe-karee-7h3k"`.
3. Done — alerts now push to your phone. Leave it blank to stay 100% local.

## Tune what triggers an alert
Edit `data/monitor_config.json` → `alert`:
- `min_spread_usd` / `min_spread_pct` — how big the gap (TCG value − current price) must be.
- `ending_within_h` — the "ending soon" window.
- `final_call_h` — re-alerts once more just before close.
- `require_market_price` — skip thin cards with no real TCG market price (recommended true).
- `max_alerts_per_card` — cap per scan so you aren't flooded.

## Add cards to watch
In `data/monitor_config.json` → `watch`, add entries like:
```json
{"name": "Mega Gengar ex 240/193", "yq": "メガゲンガーex 240/193", "req": ["240"],
 "exc": ["PSA","BGS","鑑定"], "tq": "mega gengar ex 240", "num": "240/193"}
```
- `yq` = Yahoo search query · `req`/`exc` = keyword filters · `tq` = TCGplayer search · `num` = collector number to match.

## Notes
- Spread is **pre fees/shipping/tax** (raw gap), same as the arbitrage report.
- Quality is read from each auction's condition + seller description.
- De-dupe state lives in `data/monitor_state.json` (auto-pruned after 7 days) so you only get
  alerted once per auction (plus a final-call near close).
