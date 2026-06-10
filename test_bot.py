"""Offline smoke test for the Discord bot: imports, command wiring, embed builders,
config + token resolution, and the alert sink — none of which require a live connection."""
import sys

import bot  # importing monitor (via bot) sets up UTF-8 stdout itself


def test_commands_wired():
    names = {c.name for c in bot.bot.tree.get_commands()}
    assert {"here", "status", "deals", "auctions", "listings", "watch", "help"} <= names, names
    # the old command names are gone (folded into auctions / deals)
    assert not ({"snipe", "scrape", "scan"} & names), names


def test_parse_number():
    assert bot.parse_number("メガダークライex 114/081") == "114/081"
    assert bot.parse_number("mega gengar ex 240/193 holo") == "240/193"
    assert bot.parse_number("no number here") == ""


def test_scrape_embed():
    row = {"title": "メガダークライex 114/081 美品", "current_price": 40000, "buyout_price": 60000,
           "bids": 3, "ends_in_seconds": 7200, "grade": None,
           "yahoo_url": "https://y/x", "buyee_url": "https://buyee.jp/x", "image_url": None}
    e = bot.scrape_listing_embed(row, 156.0)
    assert "114/081" in e.title and e.url.endswith("/x")


def test_alert_embed():
    row = {"ts": "2026-06-07T10:00", "reason": "NEW underpriced",
           "card": "Mega Darkrai ex SAR 114/081", "title": "メガダークライex SAR 114/081 美品",
           "current": 40000, "current_usd": 256, "tcg": 554, "spread": 298, "pct": 116,
           "quality": "raw 美品", "ends_h": 8, "bids": 3,
           "buyee": "https://buyee.jp/item/yahoo/auction/x123"}
    e = bot.alert_embed(row, row["reason"])
    assert "Mega Darkrai" in e.title
    assert e.url.endswith("x123")


def test_listing_embed():
    listing = {"title": "メガゲンガーex 240/193", "current_price": 12000, "bids": 5,
               "ends_in_seconds": 7200, "buyee_url": "https://buyee.jp/x", "yahoo_url": "https://y/x",
               "_tcg_usd": 120.0,
               "rec": {"decision": "BID", "deal_score": 72, "max_bid": 15000, "market_value": 18000,
                       "confidence": "medium", "n_used": 11, "reason": "x", "caution": ""}}
    le = bot.listing_embed("Mega Gengar", listing, 156.0)
    assert "BID" in le.title and "72" in le.title
    blob = " ".join(f"{f.name} {f.value}" for f in le.fields)
    assert "$" in blob and "¥" not in blob          # USD only, no yen
    assert "11 sold comp" in blob                    # comp count shown
    assert "TCGplayer" in blob                        # cross-check shown


def test_buynow_embed():
    row = {"title": "メガダークライex 114/081 美品", "price_jpy": 30000, "marketplace": "Mercari",
           "grade": None, "item_type": "single", "image_url": None,
           "buyee_url": "https://buyee.jp/mercari/item/m123",
           "rec": {"decision": "BUY", "deal_score": 64, "market_value": 48000, "price": 30000,
                   "spread": 18000, "margin_pct": 60, "confidence": "high", "n_used": 12,
                   "cohort": "raw single", "caution": "", "reason": "x"}}
    e = bot.buynow_embed("Mega Darkrai", row, 156.0)
    assert "BUY" in e.title and "64" in e.title and e.url.endswith("m123")
    blob = " ".join(f"{f.name} {f.value}" for f in e.fields)
    assert "Mercari" in blob and "12 sold comp" in blob and "$" in blob


def test_usd_formatter():
    assert bot.usd(15600, 156.0) == "$100"
    assert bot.usd(None, 156.0) == "—"
    assert "no FX" in bot.usd(15600, None)


def test_config_and_token():
    cfg = bot.load_bot_config()
    assert cfg["scan_hours"] == 24
    # blank token by default (lives in bot_config.json / .env / env var)
    assert bot.resolve_token({"token": ""}) == "" or isinstance(bot.resolve_token(cfg), str)


def test_fuzzy_number_matching():
    from app import cards
    # every common formatting variant of 114/081 must match
    for title in ["メガダークライex 114/081 美品", "darkrai 114-081", "ダークライ 114 081",
                  "114081 メガ", "１１４/０８１", "darkrai 114/81"]:
        assert cards.number_matches("114/081", title), title
    # a different card must NOT match
    assert not cards.number_matches("114/081", "メガゲンガーex 240/193")
    assert cards.looks_like_number("114/081") and not cards.looks_like_number("SSR")
    assert cards.normalized_number_keys("114/081") == {"114081", "11481"}


def test_card_registry_lookup():
    from app import cards
    # seeded card resolves even when the number is formatted differently
    c = cards.lookup("m5", "114-081")
    assert c and c["jp_query"] == "メガダークライex 114/081"
    # set code is required to disambiguate (numbers repeat across sets)
    assert cards.lookup("m2a", "240/193")["name"].startswith("Mega Gengar")
    assert cards.lookup("zz", "999/999") is None
    entry = cards.to_watch_entry(c, types="both")
    assert entry["req"] == ["114/081"] and entry["types"] == "both" and entry["set"] == "m5"


def test_fmt_ends():
    assert bot._fmt_ends(None) == "—"
    assert bot._fmt_ends(1800).endswith("m")
    assert bot._fmt_ends(7200).endswith("h")
    assert bot._fmt_ends(3 * 86400).endswith("d")


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as e:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {type(e).__name__}: {e}")
    print("OK - all smoke checks passed" if not failures else f"{failures} failure(s)")
    sys.exit(1 if failures else 0)
