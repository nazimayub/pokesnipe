"""PokeSnipe Discord bot — your Japanese-Pokémon-card sniping dashboard in Discord.

Combines the scraper + comps engine + monitor into one bot:
  - every 5 hours it scans your watch cards and posts new underpriced / ending-soon
    deals to a channel as rich embeds (this is the "monitoring update");
  - slash commands let you snipe ad-hoc, trigger a scan, and manage watches.

It never bids for you — every deal links to Buyee/Yahoo so YOU place the bid.

Setup (one time):
  1. Create a bot at https://discord.com/developers/applications -> Bot -> Reset Token.
  2. Put the token in data/bot_config.json ("token") OR a .env file (DISCORD_BOT_TOKEN=...)
     OR the DISCORD_BOT_TOKEN environment variable.
  3. Invite it (OAuth2 URL Generator -> scopes: bot, applications.commands;
     bot perms: Send Messages, Embed Links).
  4. Run:  .venv\\Scripts\\python.exe bot.py
  5. In the channel you want alerts in, run /here once to bind it.

See BOT.md for the full walkthrough.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import discord
import httpx
from discord import app_commands
from discord.ext import tasks

import monitor
from app import cards, core, store, fx, scraper, tcg, fetch_browser
from app.scraper import HEADERS, JST


def usd(jpy, rate) -> str:
    """Format a JPY amount as USD only. Falls back to ¥ if the FX rate is unavailable."""
    if jpy is None:
        return "—"
    if rate:
        return f"${jpy / rate:,.0f}"
    return f"¥{jpy:,.0f} (no FX)"


def tcg_value_usd(tq: str, num: str, client: httpx.Client | None = None):
    """Best-effort TCGplayer US market price (USD float) for a card, or None.
    Returns None when there's no reliable sales-based price (thin/new card) or no match."""
    if not tq or not num:
        return None
    try:
        tv = tcg.market_value(tq, num, client)
        return tv.get("price") if tv.get("reliable") else None
    except Exception:  # noqa: BLE001
        return None

_NUMBER_RE = re.compile(r"\b(\d{1,3}/\d{1,3})\b")  # collector number like 114/081


def parse_number(text: str) -> str:
    """Pull a collector number (e.g. '114/081') out of a free-text query, or '' if none."""
    m = _NUMBER_RE.search(text or "")
    return m.group(1) if m else ""


def _append_watch(entry: dict) -> dict:
    """Append a fully-formed watch entry to monitor_config.json."""
    mcfg = monitor.get_config()
    mcfg.setdefault("watch", []).append(entry)
    monitor.save_json(monitor.CONFIG, mcfg)
    return entry


def add_watch_entry(name: str, yq: str, tcg: str = "", number: str = "",
                    raw_only: bool = True, types: str = "auctions") -> dict:
    """Append a free-text watch card with sensible auto-derived defaults.
    Only `yq` (the search) is truly needed — number is auto-detected, tcg is optional.
    The full collector number is the require token (fuzzy-matched downstream)."""
    num = (number or "").strip() or parse_number(yq)
    req = [num] if num else []
    exc = ["PSA", "BGS", "鑑定", "CGC"] if raw_only else []
    entry = {"name": (name or "").strip() or yq, "yq": yq, "req": req,
             "exc": exc, "tq": (tcg or "").strip(), "num": num,
             "set": "", "types": types if types in cards._VALID_TYPES else "auctions"}
    return _append_watch(entry)


def add_card_watch(set_code: str, number: str, types: str = "both",
                   query: str = "", raw_only: bool = True) -> tuple[dict | None, str, str]:
    """Add a watch by set + collector number, resolving via the card registry.

    Returns (entry, status, error) where status is:
      'known'   — already in the registry,
      'learned' — saved with the Japanese `query` you supplied,
      'auto'    — unknown and no query, so it searches by the collector number
                  itself (fuzzy-matched); still saved so the id resolves next time."""
    set_code = (set_code or "").strip()
    number = (number or "").strip()
    if not set_code or not number:
        return None, "", "Need both a set code and a collector number, e.g. `set: m5  number: 114/081`."

    card = cards.lookup(set_code, number)
    status = "known"
    if not card:
        if query.strip():
            card = cards.learn(set_code, number, jp_query=query.strip())
            status = "learned"
        else:
            # Auto: anchor a Pokémon-card search to the collector number so the id
            # works instantly. 'ポケモンカード <num>' gives far better recall than the
            # bare number (which floods buy-now with unrelated partial-number hits).
            card = cards.learn(set_code, number, jp_query=f"ポケモンカード {number}",
                               name=f"{set_code.upper()} {number}")
            status = "auto"

    entry = cards.to_watch_entry(card, types=types, raw_only=raw_only)
    return _append_watch(entry), status, ""

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
BOT_CONFIG = DATA / "bot_config.json"

DEFAULT_BOT_CONFIG = {
    "token": "",
    "alert_channel_id": None,
    "scan_hours": 24,         # recurring deal-scan cadence (daily); dashboard handles real-time
    "snipe_results": 5,       # how many listings /snipe shows
}

# Deal-score -> colour, so good deals pop green in the feed.
def _colour(score: int) -> discord.Colour:
    if score >= 70:
        return discord.Colour.from_rgb(46, 204, 113)   # strong green
    if score >= 45:
        return discord.Colour.from_rgb(241, 196, 15)    # amber
    return discord.Colour.from_rgb(149, 165, 166)        # grey


# --- config ---------------------------------------------------------------- #
def load_bot_config() -> dict:
    DATA.mkdir(parents=True, exist_ok=True)
    cfg = dict(DEFAULT_BOT_CONFIG)
    if BOT_CONFIG.exists():
        try:
            cfg.update(json.loads(BOT_CONFIG.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            pass
    return cfg


def save_bot_config(cfg: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    BOT_CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_dotenv() -> None:
    """Minimal .env reader (no extra dependency) so the token can live in a .env file."""
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def resolve_token(cfg: dict) -> str:
    _load_dotenv()
    return (os.environ.get("DISCORD_BOT_TOKEN") or cfg.get("token") or "").strip()


# --- embed builders -------------------------------------------------------- #
def alert_embed(row: dict, reason: str) -> discord.Embed:
    """Embed for a monitor alert row (shape produced by monitor.scan)."""
    e = discord.Embed(
        title=f"🔥 {row['card']}  ·  +${row['spread']:,.0f} ({row['pct']}%)",
        url=row.get("buyee") or None,
        description=row.get("title", ""),
        colour=discord.Colour.from_rgb(231, 76, 60),
        timestamp=datetime.now(timezone.utc),
    )
    e.add_field(name="Reason", value=reason, inline=False)
    e.add_field(name="Current", value=f"${row['current_usd']:,.0f}", inline=True)
    e.add_field(name="TCGplayer value", value=f"${row['tcg']:,.0f}", inline=True)
    e.add_field(name="Spread", value=f"+${row['spread']:,.0f} (+{row['pct']}%)", inline=True)
    e.add_field(name="Quality", value=row.get("quality") or "—", inline=True)
    e.add_field(name="Bids", value=str(row.get("bids", 0)), inline=True)
    ends = row.get("ends_h")
    e.add_field(name="Ends in", value=(f"{ends}h" if ends not in ("", None) else "—"), inline=True)
    e.add_field(name="Place bid", value=f"[Buyee]({row['buyee']})", inline=False)
    e.set_footer(text="PokeSnipe · recommend-only, you place the bid")
    return e


def _fmt_ends(secs) -> str:
    if not secs:
        return "—"
    h = secs / 3600
    if h < 1:
        return f"{int(secs // 60)}m"
    if h < 48:
        return f"{h:.0f}h"
    return f"{h/24:.0f}d"


def listing_embed(name: str, row: dict, fx_rate: float | None) -> discord.Embed:
    """Embed for one /snipe listing (shape: scraper Listing.to_dict + 'rec')."""
    rec = row.get("rec") or {}
    cur = row.get("current_price")
    score = rec.get("deal_score", 0)
    decision = rec.get("decision", "—")
    badge = {"BID": "🟢 BID", "WATCH": "🟡 WATCH", "PASS": "🔴 PASS"}.get(decision, decision)
    e = discord.Embed(
        title=f"{badge} · score {score} · {row.get('title','')[:180]}",
        url=row.get("buyee_url") or row.get("yahoo_url") or None,
        colour=_colour(score),
    )
    if name:
        e.set_author(name=name)
    e.add_field(name="Current", value=usd(cur, fx_rate), inline=True)
    e.add_field(name="Max bid", value=usd(rec.get("max_bid"), fx_rate), inline=True)
    e.add_field(name="Bids", value=str(row.get("bids", 0)), inline=True)

    # Market value #1: median of recent Japanese SOLD comps, with how many backed it.
    mv = rec.get("market_value")
    n = rec.get("n_used", 0)
    conf = rec.get("confidence", "—")
    jp_txt = usd(mv, fx_rate)
    if mv:
        jp_txt += f"  ·  {n} sold comp{'s' if n != 1 else ''}  ·  {conf} confidence"
    e.add_field(name="Market — JP sold comps", value=jp_txt, inline=False)

    # Market value #2: TCGplayer US market price (independent cross-check).
    tcg_usd = row.get("_tcg_usd")
    if tcg_usd:
        cross = f"${tcg_usd:,.0f}"
        if mv and fx_rate:
            jp_usd = mv / fx_rate
            diff = (jp_usd - tcg_usd) / tcg_usd * 100
            if abs(diff) <= 15:
                cross += "  ·  ✅ agrees with JP comps"
            else:
                cross += f"  ·  ⚠️ JP comps {abs(diff):.0f}% {'above' if diff > 0 else 'below'} this"
        e.add_field(name="Market — US TCGplayer", value=cross, inline=False)

    e.add_field(name="Ends in", value=_fmt_ends(row.get("ends_in_seconds")), inline=True)
    if rec.get("caution"):
        e.add_field(name="⚠️ Caution", value=rec["caution"][:300], inline=False)
    links = []
    if row.get("buyee_url"):
        links.append(f"[Buyee]({row['buyee_url']})")
    if row.get("yahoo_url"):
        links.append(f"[Yahoo]({row['yahoo_url']})")
    if links:
        e.add_field(name="Links", value=" · ".join(links), inline=False)
    return e


def scrape_listing_embed(row: dict, fx_rate: float | None) -> discord.Embed:
    """Lightweight embed for a raw newest-listing (no comps/recommendation)."""
    cur = row.get("current_price")
    e = discord.Embed(
        title=row.get("title", "")[:200],
        url=row.get("buyee_url") or row.get("yahoo_url") or None,
        colour=discord.Colour.from_rgb(52, 152, 219),
    )
    e.add_field(name="Price", value=usd(cur, fx_rate), inline=True)
    if row.get("buyout_price"):
        e.add_field(name="Buy-now", value=usd(row["buyout_price"], fx_rate), inline=True)
    e.add_field(name="Bids", value=str(row.get("bids", 0)), inline=True)
    e.add_field(name="Ends in", value=_fmt_ends(row.get("ends_in_seconds")), inline=True)
    if row.get("grade"):
        e.add_field(name="Grade", value=row["grade"], inline=True)
    links = []
    if row.get("buyee_url"):
        links.append(f"[Buyee]({row['buyee_url']})")
    if row.get("yahoo_url"):
        links.append(f"[Yahoo]({row['yahoo_url']})")
    if links:
        e.add_field(name="Links", value=" · ".join(links), inline=False)
    if row.get("image_url"):
        e.set_thumbnail(url=row["image_url"])
    return e


def buynow_embed(name: str, row: dict, fx_rate: float | None) -> discord.Embed:
    """Embed for one /listings buy-now result (BuyNowListing.to_dict + 'rec')."""
    rec = row.get("rec") or {}
    price = row.get("price_jpy")
    score = rec.get("deal_score", 0)
    decision = rec.get("decision", "—")
    badge = {"BUY": "🟢 BUY", "WATCH": "🟡 WATCH", "PASS": "🔴 PASS",
             "NO_DATA": "⚪ NO DATA"}.get(decision, decision)
    e = discord.Embed(
        title=f"{badge} · score {score} · {row.get('title','')[:180]}",
        url=row.get("buyee_url") or None,
        colour=_colour(score),
    )
    if name:
        e.set_author(name=name)
    e.add_field(name="Price (buy-now)", value=usd(price, fx_rate), inline=True)
    e.add_field(name="Marketplace", value=row.get("marketplace", "—"), inline=True)
    if row.get("grade"):
        e.add_field(name="Grade", value=row["grade"], inline=True)

    mv = rec.get("market_value")
    n = rec.get("n_used", 0)
    conf = rec.get("confidence", "—")
    jp_txt = usd(mv, fx_rate)
    if mv:
        jp_txt += f"  ·  {n} sold comp{'s' if n != 1 else ''}  ·  {conf} confidence"
    e.add_field(name="Market — JP sold comps", value=jp_txt, inline=False)

    spread = rec.get("spread")
    if spread is not None and mv:
        sign = "+" if spread >= 0 else ""
        e.add_field(name="Margin vs market",
                    value=f"{sign}{usd(spread, fx_rate)} ({rec.get('margin_pct')}%)", inline=True)
    if row.get("image_url"):
        e.set_thumbnail(url=row["image_url"])
    if rec.get("caution"):
        e.add_field(name="⚠️ Caution", value=rec["caution"][:300], inline=False)
    e.add_field(name="Buy", value=f"[Buyee]({row['buyee_url']})", inline=False)
    e.set_footer(text="PokeSnipe · fixed-price; you complete the purchase on Buyee")
    return e


class AddWatchView(discord.ui.View):
    """A one-click '➕ Add to watch list' button attached to search results."""

    def __init__(self, query: str, raw_only: bool, types: str = "auctions"):
        super().__init__(timeout=900)
        self.query = query
        self.raw_only = raw_only
        self.types = types if types in cards._VALID_TYPES else "auctions"

    @discord.ui.button(label="➕ Add to watch list", style=discord.ButtonStyle.success)
    async def add(self, interaction: discord.Interaction, button: discord.ui.Button):
        entry = add_watch_entry(name="", yq=self.query, raw_only=self.raw_only, types=self.types)
        button.disabled = True
        button.label = "✓ Added to watch list"
        await interaction.response.edit_message(view=self)
        n = len(monitor.get_config().get("watch", []))
        tcg_hint = ("" if entry["num"] else
                    " (no card number detected — add a card by id via `/watch add` for US-value alerts)")
        await interaction.followup.send(
            f"✅ Watching **{entry['name']}** every {bot.cfg.get('scan_hours', 3)}h — "
            f"{n} card(s) total.{tcg_hint}", ephemeral=True)


# --- bot ------------------------------------------------------------------- #
class PokeSnipeBot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)
        self.cfg = load_bot_config()
        self.last_scan: datetime | None = None
        self.scanning = False

    async def setup_hook(self):
        hours = max(1, int(self.cfg.get("scan_hours", 5) or 5))
        self.scan_loop.change_interval(hours=hours)
        self.scan_loop.start()

    async def _sync_commands(self):
        """Register commands per-guild (instant) and clear the GLOBAL set so commands
        don't appear twice (global/user-install copy + guild copy)."""
        for g in self.guilds:
            try:
                self.tree.copy_global_to(guild=g)
                await self.tree.sync(guild=g)
                print(f"Synced commands to guild '{g.name}' (id {g.id})", flush=True)
            except discord.DiscordException as e:
                print(f"Guild sync failed for {g.id}: {e}", flush=True)
        # Remove globally-registered commands on Discord's side (the source of the
        # duplicates) WITHOUT emptying the in-memory tree — so copy_global_to still works
        # for any future on_guild_join.
        try:
            await self.http.bulk_upsert_global_commands(self.application_id, [])
        except Exception as e:  # noqa: BLE001
            print(f"Global clear failed: {e}", flush=True)

    async def close(self):
        # Release the headless Chromium used by buy-now scraping before exiting.
        try:
            await asyncio.to_thread(fetch_browser.shutdown)
        except Exception:  # noqa: BLE001
            pass
        await super().close()

    async def on_ready(self):
        await self._sync_commands()
        print(f"Logged in as {self.user} (id {self.user.id}) — in {len(self.guilds)} server(s). "
              f"Scanning every {self.cfg.get('scan_hours', 5)}h. "
              f"Alert channel: {self.cfg.get('alert_channel_id')}", flush=True)

    async def on_guild_join(self, guild: discord.Guild):
        # Fired when the bot is added to a server while running — sync commands instantly
        # so the user doesn't have to wait or restart the bot.
        try:
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            print(f"Joined '{guild.name}' (id {guild.id}) — commands synced.", flush=True)
        except discord.DiscordException as e:
            print(f"on_guild_join sync failed for {guild.id}: {e}", flush=True)

    # --- the 5-hour monitoring update ------------------------------------- #
    @tasks.loop(hours=5)
    async def scan_loop(self):
        await self.run_scan(channel=None)

    @scan_loop.before_loop
    async def _before(self):
        await self.wait_until_ready()

    async def alert_channel(self) -> discord.abc.Messageable | None:
        cid = self.cfg.get("alert_channel_id")
        if not cid:
            return None
        ch = self.get_channel(int(cid))
        if ch is None:
            try:
                ch = await self.fetch_channel(int(cid))
            except discord.DiscordException:
                return None
        return ch

    async def run_scan(self, channel: discord.abc.Messageable | None):
        """Run monitor.run_once in a worker thread, then post collected alerts as embeds.

        `channel` overrides the configured alert channel (used by /scan so results land
        where the command was invoked); otherwise the scheduled loop uses alert_channel().
        """
        if self.scanning:
            if channel:
                await channel.send("A scan is already running — hang tight.")
            return 0
        self.scanning = True
        collected: list[tuple[dict, str]] = []

        def sink(row, reason, title, body):
            collected.append((dict(row), reason))

        try:
            await asyncio.to_thread(monitor.run_once, sink)
        except Exception as e:  # noqa: BLE001
            print("scan error:", e)
            if channel:
                await channel.send(f"⚠️ Scan failed: `{type(e).__name__}: {e}`")
            return 0
        finally:
            self.scanning = False
            self.last_scan = datetime.now(JST)

        target = channel or await self.alert_channel()
        if target is None:
            print(f"  {len(collected)} alert(s) but no alert channel bound (run /here).")
            return len(collected)

        if not collected:
            if channel:  # only chat back for an explicit /scan, not the silent loop
                await channel.send("Scan done — no new deals over your thresholds right now.")
            return 0

        await target.send(f"📡 **PokeSnipe** — {len(collected)} new deal(s) from the latest scan:")
        for row, reason in collected:
            try:
                await target.send(embed=alert_embed(row, reason))
            except discord.DiscordException as e:
                print("post error:", e)
        return len(collected)


async def gather_watch_deals(max_results: int = 40) -> list[dict]:
    """Run every watch card through the comps engine and return ALL active listings
    (each row carries its rec + the card name in '_card'), ranked by deal score.

    Unlike the threshold-gated monitor, this always returns what's live right now."""
    mcfg = monitor.get_config()
    cfg = store.load()
    watches = mcfg.get("watch", [])

    def run_all():
        out = []
        with httpx.Client(headers=tcg.HEADERS, timeout=20, follow_redirects=True) as tc:
            for w in watches:
                watch = {"query": w["yq"], "require_keywords": w.get("req", []),
                         "exclude_keywords": w.get("exc", []),
                         "max_results": max_results, "sort": "end_soon"}
                try:
                    res = core.run_watch(watch, cfg["settings"])
                except Exception as e:  # noqa: BLE001
                    print(f"  watch '{w.get('name')}' failed: {e}")
                    continue
                # One TCGplayer cross-check per card (not per listing).
                tcgv = tcg_value_usd(w.get("tq", ""), w.get("num", ""), tc)
                for row in res.get("listings", []):
                    row["_card"] = w.get("name", w["yq"])
                    row["_tcg_usd"] = tcgv
                    out.append(row)
        return out

    listings = await asyncio.to_thread(run_all)
    listings.sort(key=lambda r: (r.get("rec") or {}).get("deal_score", 0), reverse=True)
    return listings


bot = PokeSnipeBot()


# --- slash commands -------------------------------------------------------- #
@bot.tree.command(name="here", description="Bind THIS channel as the destination for the 5-hour deal alerts.")
async def here(interaction: discord.Interaction):
    bot.cfg["alert_channel_id"] = interaction.channel_id
    save_bot_config(bot.cfg)
    await interaction.response.send_message(
        f"✅ Deal alerts will post here every {bot.cfg.get('scan_hours', 5)} hours.", ephemeral=True)


@bot.tree.command(name="status", description="Show scan schedule, next run, FX rate, and watch list size.")
async def status(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True, thinking=True)
    hours = bot.cfg.get("scan_hours", 5)
    mcfg = monitor.get_config()
    nwatch = len(mcfg.get("watch", []))
    # FX (best-effort)
    try:
        rate, _ = await asyncio.to_thread(fx.usd_to_jpy)
        fx_txt = f"¥{rate:.1f} / $1"
    except Exception:  # noqa: BLE001
        fx_txt = "unavailable"
    nxt = bot.scan_loop.next_iteration
    nxt_txt = f"<t:{int(nxt.timestamp())}:R>" if nxt else "—"
    last_txt = bot.last_scan.strftime("%Y-%m-%d %H:%M JST") if bot.last_scan else "not yet this session"
    ch = bot.cfg.get("alert_channel_id")
    e = discord.Embed(title="PokeSnipe status", colour=discord.Colour.blurple())
    e.add_field(name="Scan interval", value=f"every {hours}h", inline=True)
    e.add_field(name="Next scan", value=nxt_txt, inline=True)
    e.add_field(name="Last scan", value=last_txt, inline=True)
    e.add_field(name="Watch cards", value=str(nwatch), inline=True)
    e.add_field(name="FX", value=fx_txt, inline=True)
    e.add_field(name="Alert channel", value=(f"<#{ch}>" if ch else "not set — run /here"), inline=True)
    await interaction.followup.send(embed=e, ephemeral=True)


@bot.tree.command(name="deals", description="Show the top deals across ALL your watch cards right now.")
@app_commands.describe(count="How many deals to show (1-10, default 10)")
async def deals_cmd(interaction: discord.Interaction, count: int = 10):
    await interaction.response.defer(thinking=True)
    n = max(1, min(int(count), 10))
    listings = await gather_watch_deals()
    nwatch = len(monitor.get_config().get("watch", []))
    if not listings:
        await interaction.followup.send(
            f"No active listings found across your {nwatch} watch card(s) right now. "
            "Add cards with `/watch add` or try `/auctions` · `/listings`.")
        return
    try:
        rate, _ = await asyncio.to_thread(fx.usd_to_jpy)
    except Exception:  # noqa: BLE001
        rate = None
    top = listings[:n]
    embeds = [listing_embed(r.get("_card", ""), r, rate) for r in top]
    head = (f"📊 **Top {len(top)} deals** across your {nwatch} watch card(s), "
            f"ranked by deal score — out of {len(listings)} live listing(s):")
    # Discord allows up to 10 embeds per message, so the whole leaderboard goes in one post.
    await interaction.followup.send(content=head, embeds=embeds)


@bot.tree.command(name="auctions", description="Search Japanese Pokémon AUCTIONS (Yahoo) now — ranked by deal, or newest first.")
@app_commands.describe(
    query="Search (Japanese works best, e.g. メガダークライex 114/081)",
    require="Comma-separated words a title MUST contain (collector numbers are fuzzy-matched)",
    raw_only="Exclude graded/slabbed listings (PSA/BGS/CGC/鑑定)",
    newest="Show the just-listed items (no comps/ranking) instead of best deals",
    count="How many to show (1-10)")
async def auctions_cmd(interaction: discord.Interaction, query: str, require: str = "",
                       raw_only: bool = True, newest: bool = False, count: int = 0):
    await interaction.response.defer(thinking=True)

    # Newest mode: fast raw listing feed (no comps), folds in the old /scrape.
    if newest:
        n = max(1, min(int(count or 10), 10))

        def run():
            with httpx.Client(headers=HEADERS, timeout=25, follow_redirects=True) as c:
                return scraper.fetch_active(query, max_results=40, sort="new", client=c)
        try:
            actives = await asyncio.to_thread(run)
        except Exception as e:  # noqa: BLE001
            await interaction.followup.send(f"⚠️ Search failed: `{type(e).__name__}: {e}`")
            return
        rows = [a.to_dict() for a in actives]
        if raw_only:
            rows = [r for r in rows if not r.get("grade")]
        if not rows:
            await interaction.followup.send(f"No auction listings found for **{query}**.")
            return
        try:
            rate, _ = await asyncio.to_thread(fx.usd_to_jpy)
        except Exception:  # noqa: BLE001
            rate = None
        embeds = [scrape_listing_embed(r, rate) for r in rows[:n]]
        head = f"🆕 **Newest auctions** for **{query}** — {len(rows[:n])} most recently listed:"
        await interaction.followup.send(content=head, embeds=embeds, view=AddWatchView(query, raw_only, "auctions"))
        return

    # Default: comps-ranked best deals.
    cfg = store.load()
    watch = {
        "query": query,
        "require_keywords": [k.strip() for k in require.split(",") if k.strip()],
        "exclude_keywords": (["PSA", "BGS", "鑑定", "CGC"] if raw_only else []),
        "max_results": 40,
        "sort": "end_soon",
    }
    try:
        res = await asyncio.to_thread(core.run_watch, watch, cfg["settings"])
    except Exception as e:  # noqa: BLE001
        await interaction.followup.send(f"⚠️ Search failed: `{type(e).__name__}: {e}`")
        return
    if res.get("error"):
        await interaction.followup.send(f"⚠️ {res['error']}")
        return
    listings = res.get("listings", [])
    if not listings:
        await interaction.followup.send(f"No active auctions matched **{query}**.")
        return
    try:
        rate, _ = await asyncio.to_thread(fx.usd_to_jpy)
    except Exception:  # noqa: BLE001
        rate = None
    num = parse_number(query)
    tcgv = await asyncio.to_thread(tcg_value_usd, query, num) if num else None
    for row in listings:
        row["_tcg_usd"] = tcgv
    n = max(1, min(int(count or bot.cfg.get("snipe_results", 5)), 10))
    stats = res.get("stats") or {}
    mv, ncomps, conf = stats.get("market_value"), stats.get("n_used", 0), stats.get("confidence", "—")
    head = (f"🔨 **{query}** — {res['count']} active auction(s), top {min(n, len(listings))} by deal score · "
            + (f"market ≈ {usd(mv, rate)} from {ncomps} comps ({conf})" if mv else "no reliable comps"))
    embeds = [listing_embed(res["name"], row, rate) for row in listings[:n]]
    await interaction.followup.send(content=head, embeds=embeds, view=AddWatchView(query, raw_only, "auctions"))


@bot.tree.command(name="listings", description="Search BUY-NOW listings (Mercari/PayPay/Rakuma) now — priced vs market.")
@app_commands.describe(
    query="Search (Japanese works best, e.g. メガダークライex 114/081)",
    require="Comma-separated words a title MUST contain (collector numbers are fuzzy-matched)",
    raw_only="Exclude graded/slabbed listings (PSA/BGS/CGC/鑑定)",
    count="How many to show (1-10)")
async def listings_cmd(interaction: discord.Interaction, query: str, require: str = "",
                       raw_only: bool = True, count: int = 0):
    await interaction.response.defer(thinking=True)
    cfg = store.load()
    watch = {
        "query": query,
        "require_keywords": [k.strip() for k in require.split(",") if k.strip()],
        "exclude_keywords": (["PSA", "BGS", "鑑定", "CGC"] if raw_only else []),
        "max_results": 40,
    }
    try:
        res = await asyncio.to_thread(core.run_buynow_watch, watch, cfg["settings"])
    except Exception as e:  # noqa: BLE001
        await interaction.followup.send(f"⚠️ Buy-now search failed: `{type(e).__name__}: {e}`")
        return
    if res.get("error"):
        await interaction.followup.send(f"⚠️ {res['error']}")
        return
    listings = res.get("listings", [])
    if not listings:
        await interaction.followup.send(
            f"No buy-now listings matched **{query}** (Mercari/PayPay/Rakuma).")
        return
    try:
        rate, _ = await asyncio.to_thread(fx.usd_to_jpy)
    except Exception:  # noqa: BLE001
        rate = None
    n = max(1, min(int(count or bot.cfg.get("snipe_results", 5)), 10))
    stats = res.get("stats") or {}
    mv, ncomps, conf = stats.get("market_value"), stats.get("n_used", 0), stats.get("confidence", "—")
    head = (f"🏷️ **{query}** — {res['count']} buy-now listing(s), top {min(n, len(listings))} by margin · "
            + (f"market ≈ {usd(mv, rate)} from {ncomps} comps ({conf})" if mv else "no reliable comps"))
    embeds = [buynow_embed(res["name"], row, rate) for row in listings[:n]]
    await interaction.followup.send(content=head, embeds=embeds, view=AddWatchView(query, raw_only, "listings"))


@bot.tree.command(name="help", description="What PokeSnipe does and how to use every command.")
async def help_cmd(interaction: discord.Interaction):
    hours = bot.cfg.get("scan_hours", 3)
    e = discord.Embed(
        title="🐉 PokeSnipe — help",
        description=(
            "I hunt **Japanese Pokémon cards** — both **auctions** (Yahoo) and **buy-now** "
            "(Mercari/PayPay/Rakuma via Buyee) — study sold comps to estimate value, and flag "
            "underpriced cards. I **never buy/bid for you** — every deal links out so *you* act.\n\n"
            f"Every **{hours} hours** I auto-scan your watch cards and post new underpriced / "
            "ending-soon finds to the channel you bind with `/here`."),
        colour=discord.Colour.from_rgb(88, 101, 242),
    )
    e.add_field(
        name="🔨 /auctions query [require] [raw_only] [newest] [count]",
        value="Search Yahoo **auctions**, ranked by deal score. `newest:true` shows the just-listed "
              "items instead. `query` = Japanese works best (e.g. `メガダークライex 114/081`). "
              "Each result has a **➕ Add to watch list** button.",
        inline=False)
    e.add_field(
        name="🏷️ /listings query [require] [raw_only] [count]",
        value="Search **buy-now** fixed-price listings (Mercari/PayPay/Rakuma), priced against market "
              "by margin. Same query style + **➕ Add to watch list** button.",
        inline=False)
    e.add_field(
        name="📊 /deals [count]",
        value="Top deals **right now across all your watch cards**, ranked by deal score.",
        inline=False)
    e.add_field(
        name="🗂️ /watch add · list · remove",
        value="Manage the cards I auto-scan every few hours, **by set + collector number**.\n"
              "`/watch add set: m5  number: 114/081  type: both` — `type` = auctions / listings / both. "
              "The first time a card is seen, give its Japanese `query:` once and I'll remember it by id.\n"
              "Or run `/auctions`/`/listings` and hit **➕ Add to watch list**.\n"
              "`/watch remove index:` — index comes from `/watch list`.",
        inline=False)
    e.add_field(
        name="📌 /here  ·  📈 /status",
        value="`/here` binds **this channel** for the auto deal feed. `/status` shows the scan "
              "interval, next-scan countdown, last scan, FX rate, and watch-card count.",
        inline=False)
    e.add_field(
        name="How to read a deal",
        value="🟢 **BID/BUY** / 🟡 **WATCH** / 🔴 **PASS** + a **score** (0-100, higher = better). "
              "Auctions show a *max bid*; buy-now shows *margin vs market*. Prices in **USD** "
              "(live FX).",
        inline=False)
    e.add_field(
        name="How market value is calculated (two independent sources)",
        value="**JP sold comps** — the trimmed median of recent *sold* Yahoo auctions for the same "
              "card cohort (raw vs graded, single vs lot). Each deal shows **how many comps** backed "
              "it and a **confidence** (high ≥10 · medium · low <4) — trust `high`, treat `low`/`none` "
              "as a guess.\n"
              "**US TCGplayer** — TCGplayer's real sales-based US market price, matched by card number "
              "(blank if the card has no real US market yet). When both exist I show whether they "
              "**✅ agree** or by how much they differ — a big gap is often the actual arbitrage.\n"
              "Always eyeball the listing photos/condition before bidding.",
        inline=False)
    e.set_footer(text="PokeSnipe · recommend-only, you place the bid")
    await interaction.response.send_message(embed=e, ephemeral=True)


watch_group = app_commands.Group(name="watch", description="Manage the cards scanned every 5 hours.")


_TYPE_LABEL = {"auctions": "🔨 auctions", "listings": "🏷️ buy-now", "both": "🔨🏷️ both"}


@watch_group.command(name="list", description="List the watch cards scanned every few hours.")
async def watch_list(interaction: discord.Interaction):
    mcfg = monitor.get_config()
    items = mcfg.get("watch", [])
    if not items:
        await interaction.response.send_message("No watch cards yet. Add one with `/watch add`.", ephemeral=True)
        return
    lines = []
    for i, w in enumerate(items):
        tag = _TYPE_LABEL.get(w.get("types", "auctions"), w.get("types", "auctions"))
        sid = f"{w['set'].upper()} {w.get('num','?')}" if w.get("set") else w.get("num", "?")
        lines.append(f"`{i}` **{w['name']}** · {sid} · {tag} · yq=`{w['yq']}`")
    await interaction.response.send_message("\n".join(lines)[:1900], ephemeral=True)


@watch_group.command(name="add", description="Watch a card by its set + collector number (auctions and/or buy-now).")
@app_commands.describe(
    set="Set code, e.g. m5 (Abyss Eye), m2a (Mega Dream ex)",
    number="Collector number, e.g. 114/081",
    type="What to scan: auctions, listings (buy-now), or both. Default both.",
    query="Only needed the FIRST time a card is added — its Japanese search, e.g. メガダークライex 114/081",
    raw_only="Exclude graded slabs (PSA/BGS/CGC/鑑定). Default true.")
@app_commands.choices(type=[
    app_commands.Choice(name="both (auctions + buy-now)", value="both"),
    app_commands.Choice(name="auctions only", value="auctions"),
    app_commands.Choice(name="listings (buy-now) only", value="listings"),
])
async def watch_add(interaction: discord.Interaction, set: str, number: str,
                    type: app_commands.Choice[str] | None = None,
                    query: str = "", raw_only: bool = True):
    types = type.value if type else "both"
    entry, status, err = add_card_watch(set, number, types=types, query=query, raw_only=raw_only)
    if err:
        await interaction.response.send_message(f"⚠️ {err}", ephemeral=True)
        return
    n = len(monitor.get_config().get("watch", []))
    tag = _TYPE_LABEL.get(entry["types"], entry["types"])
    msg = f"✅ Watching **{entry['name']}** ({set.upper()} {number}) · {tag} — {n} card(s) total."
    if status == "learned":
        msg += f"\n📒 Learned **{set.upper()} {number}** → `{entry['yq']}`; from now on just `/watch add set:{set} number:{number}`."
    elif status == "auto":
        msg += (f"\n🔢 Searching by **card number {number}** (no Japanese name needed). "
                f"For sharper results later, add one: `/watch add set:{set} number:{number} query:<日本語>`.")
    if not entry["tq"]:
        msg += "\n*Tip:* add a `tcg` query (via a learned card) for US-value cross-checks."
    await interaction.response.send_message(msg, ephemeral=True)


@watch_group.command(name="remove", description="Remove a watch card by its index (see /watch list).")
@app_commands.describe(index="Index from /watch list")
async def watch_remove(interaction: discord.Interaction, index: int):
    mcfg = monitor.get_config()
    items = mcfg.get("watch", [])
    if not (0 <= index < len(items)):
        await interaction.response.send_message(f"No card at index {index}. See `/watch list`.", ephemeral=True)
        return
    removed = items.pop(index)
    monitor.save_json(monitor.CONFIG, mcfg)
    await interaction.response.send_message(f"🗑️ Removed **{removed['name']}**.", ephemeral=True)


bot.tree.add_command(watch_group)


def main():
    cfg = load_bot_config()
    token = resolve_token(cfg)
    if not token:
        raise SystemExit(
            "No Discord bot token found.\n"
            "Set it in data/bot_config.json (\"token\"), a .env file (DISCORD_BOT_TOKEN=...),\n"
            "or the DISCORD_BOT_TOKEN environment variable. See BOT.md.")
    bot.run(token)


if __name__ == "__main__":
    main()
