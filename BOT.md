# PokeSnipe Discord Bot

Your scrape-and-snipe engine, delivered as a Discord bot. It combines the auction
scraper, the comps/bid engine, and the monitor into one place:

- **5-hour monitoring update** — every 5 hours the bot scans your watch cards, compares
  live Yahoo/Buyee auctions to TCGplayer value, and posts new *underpriced* or
  *ending-soon* deals to a channel as rich embeds.
- **Slash commands** — search and manage watches on demand.

It never bids for you. Every deal links to Buyee/Yahoo so **you** place the bid.

---

## One-time setup

### 1. Create the bot application
1. Go to <https://discord.com/developers/applications> → **New Application** (name it PokeSnipe).
2. **Bot** tab → **Reset Token** → copy the token.
3. Same tab, under *Privileged Gateway Intents*: none are required (it uses slash commands).

### 2. Give it the token
Pick **one**:
- Edit `data/bot_config.json` and paste it into `"token"`, **or**
- Create a `.env` file in the project root with `DISCORD_BOT_TOKEN=your-token-here`, **or**
- Set the `DISCORD_BOT_TOKEN` environment variable.

(`data/bot_config.json` and `.env` are git-ignored, so the token never gets committed.)

### 3. Invite it to your server
1. **OAuth2 → URL Generator**.
2. Scopes: `bot` and `applications.commands`.
3. Bot permissions: **Send Messages**, **Embed Links**.
4. Open the generated URL and add it to your server.

### 4. Run it
```
.venv\Scripts\python.exe bot.py
```
or double-click `run_bot.bat`.

### 5. Bind the alert channel
In the channel where you want the 5-hour deal feed, run **`/here`** once.
That's it — deals will start posting there.

---

## Slash commands

| Command | What it does |
|---|---|
| `/here` | Bind the current channel as the destination for the 5-hour deal alerts. |
| `/status` | Show scan interval, next-scan countdown, last scan, FX rate, watch count, alert channel. |
| `/scan` | Run the deal scan **right now** and post results in the current channel. |
| `/snipe query:<text> [require:<words>] [raw_only:<bool>] [results:<n>]` | Search Japanese auctions on demand and show the best deals by deal score. |
| `/watch list` | List the cards scanned every 5 hours. |
| `/watch add name: yq: tq: num: [require:]` | Add a card to the scan. |
| `/watch remove index:` | Remove a watch card by its index from `/watch list`. |

**`/snipe` example:** `query: メガダークライex 114/081  require: 114  raw_only: true`

**`/watch add` example:**
`name: Mega Gengar ex 240/193 · yq: メガゲンガーex 240/193 · tq: mega gengar ex 240 · num: 240/193`

---

## How the 5-hour update works

- `bot.py` runs `monitor.run_once()` in a background loop every `scan_hours` (default **5**)
  via discord.py's task loop. The first scan runs shortly after the bot connects.
- The monitor already de-dupes via `data/monitor_state.json`, so you only get pinged once
  per auction per reason (NEW / ending-soon / final-call) — no spam across runs.
- Deals are also still written to `data/alerts.csv` and `data/alerts.log` (unchanged), and
  the optional ntfy push still works if you ever set a topic. Discord is just an extra sink.
- Thresholds (min spread $, min spread %, ending-soon windows, per-card cap) live in
  `data/monitor_config.json` under `"alert"` — edit there to tune sensitivity.

### Config knobs (`data/bot_config.json`)
```json
{
  "token": "",              // or use .env / env var
  "alert_channel_id": null, // set automatically by /here
  "scan_hours": 5,          // the monitoring interval
  "snipe_results": 5        // default number of listings /snipe shows
}
```

---

## Keep it running

`bot.py` runs as long as the process is alive. To keep it scanning when you're away:
- Leave the `run_bot.bat` window open, **or**
- Run it on a machine that stays on (the loop survives as long as the process does).

This replaces the need for the Windows Scheduled Task for *Discord* alerts. The old
`register_monitor_task.ps1` (Task Scheduler → `monitor.py`) still works independently if
you also want local CSV/toast alerts without the bot running.

---

## Troubleshooting

- **Commands don't appear** — global slash commands can take a minute to register the first
  time. Re-open Discord or wait, then try again.
- **"No Discord bot token found"** — the token isn't in any of the three places (see step 2).
- **Scan posts nothing** — either no deals cleared your thresholds (normal), or no channel is
  bound yet (run `/here`). Use `/scan` to force a run and `/status` to check the next one.
- **It found a deal but the link is dead** — auctions end; the monitor de-dupes but the
  listing may have closed between the scan and your click.
