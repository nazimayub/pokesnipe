"""Confirm ended Yahoo auction pages resolve and still show the winning price."""
import io, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
import httpx
from app import scraper
from app.bidlogic import RecSettings, filter_comps

cfg = RecSettings(require_keywords=("308", "SSR"), exclude_keywords=("PSA", "BGS", "鑑定"))
comps = filter_comps(scraper.fetch_comps("リザードンVMAX SSR 308"), cfg)
cl = httpx.Client(headers=scraper.HEADERS, timeout=20, follow_redirects=True)

for x in comps[:4]:
    url = f"https://page.auctions.yahoo.co.jp/jp/auction/{x.auction_id}"
    try:
        r = cl.get(url)
        price_shown = format(x.price, ",") in r.text
        ended = ("落札" in r.text) or ("終了" in r.text)
        print(f"{x.auction_id}  ¥{x.price:,}  status={r.status_code}  "
              f"price_on_page={price_shown}  ended_marker={ended}")
        print(f"   {url}")
        print(f"   final_url: {str(r.url)[:90]}")
    except Exception as e:
        print(x.auction_id, "ERROR", repr(e))
