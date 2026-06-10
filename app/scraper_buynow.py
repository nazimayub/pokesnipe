"""Buy-now (fixed-price) scraper: Mercari / PayPay Flea / Rakuma, via Buyee.

These marketplaces sit behind Buyee's anti-bot challenge, so pages are fetched
through headless Chromium (app/fetch_browser.py). Parsing is structural — we key
off item-detail anchors ("/item/<id>") and read the nearest yen amount — so it
survives Buyee's frequent CSS-class churn. Yahoo auction crossposts (which carry
a rising bid, not a fixed price) are dropped.

Item-type / grade classification is shared with the auction scraper for
consistency (single / sealed / lot / accessory; PSA/BGS/... grade detection).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, asdict
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from . import fetch_browser
from .scraper import classify_item, detect_grade

BASE = "https://buyee.jp"

# Buy-now Buyee marketplaces. {kw} = URL-encoded query. Yahoo auctions are read
# separately (app/scraper.py); jdirectitems is included because it surfaces
# Yahoo Shopping / flea fixed-price items (its auction crossposts are filtered).
SOURCES = [
    {"name": "mercari", "url": "https://buyee.jp/mercari/search?keyword={kw}&sort=price&order=asc"},
    {"name": "paypay",  "url": "https://buyee.jp/paypayfleamarket/search?keyword={kw}&sort=price&order=asc"},
    {"name": "rakuma",  "url": "https://buyee.jp/rakuma/search?keyword={kw}"},
]

_ITEM_HREF_RE = re.compile(r"/item/(?!search)[a-z0-9]", re.IGNORECASE)
_YEN_NEAR_RE = re.compile(r"(?:[¥￥]\s*([0-9][0-9,]{2,}))|(?:([0-9][0-9,]{2,})\s*(?:円|YEN))")


@dataclass
class BuyNowListing:
    item_id: str
    title: str
    price_jpy: int | None
    marketplace: str
    grade: str | None
    item_type: str
    image_url: str | None
    buyee_url: str

    def to_dict(self) -> dict:
        return asdict(self)


def _id_from_url(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


def _clean(text: str | None) -> str | None:
    if not text:
        return None
    t = re.sub(r"\s+", " ", text).strip()
    return t or None


def marketplace_for(url: str) -> str:
    u = url.lower()
    if "/mercari/" in u:
        return "Mercari"
    if "/paypayfleamarket/" in u:
        return "PayPay Flea Market"
    if "/rakuma/" in u:
        return "Rakuma"
    if "/auction/" in u or "auctions.yahoo" in u:
        return "Yahoo Auction"
    if "shopping" in u:
        return "Yahoo Shopping"
    return "Other"


def _is_auction(url: str) -> bool:
    u = url.lower()
    return "/auction/" in u or "auctions.yahoo" in u


def _nearest_price(node) -> int | None:
    """Climb a few levels from an anchor and read the first plausible yen amount."""
    container = node
    for _ in range(4):
        if container.parent is not None:
            container = container.parent
        m = _YEN_NEAR_RE.search(container.get_text(" ", strip=True))
        if m:
            try:
                val = int((m.group(1) or m.group(2)).replace(",", ""))
                if val >= 100:  # ignore badge/count numbers
                    return val
            except ValueError:
                pass
    return None


def _fix_img(src: str | None) -> str | None:
    if not src:
        return None
    return ("https:" + src) if src.startswith("//") else src


def parse_search(html: str) -> list[BuyNowListing]:
    """Extract buy-now listing stubs from a Buyee search page (structural parse)."""
    soup = BeautifulSoup(html, "html.parser")
    merged: dict[str, BuyNowListing] = {}

    for a in soup.find_all("a", href=True):
        href = a["href"]
        if not _ITEM_HREF_RE.search(href):
            continue
        url = urljoin(BASE, href.split("?")[0])
        if _is_auction(url):
            continue  # fixed-price only

        # climb to the listing card container
        card = a
        for _ in range(5):
            if card.parent is None:
                break
            card = card.parent
            cls = " ".join(card.get("class") or [])
            if card.name in ("li", "div") and re.search(r"item|card|list|product", cls, re.I):
                break

        title = None
        img = card.find("img")
        image_url = None
        if img:
            image_url = _fix_img(img.get("src") or img.get("data-src") or img.get("data-original"))
            title = _clean(img.get("alt"))
        if not title:
            title = _clean(a.get("title")) or _clean(a.get_text(" ", strip=True))

        price = _nearest_price(a)

        listing = BuyNowListing(
            item_id=_id_from_url(url),
            title=title or "",
            price_jpy=price,
            marketplace=marketplace_for(url),
            grade=detect_grade(title or ""),
            item_type=classify_item(title or ""),
            image_url=image_url,
            buyee_url=url,
        )
        # merge duplicate anchors (thumbnail + name) for the same item
        existing = merged.get(url)
        if existing is None:
            merged[url] = listing
        else:
            if not existing.title and listing.title:
                existing.title = listing.title
            if existing.price_jpy is None and listing.price_jpy is not None:
                existing.price_jpy = listing.price_jpy
            if not existing.image_url and listing.image_url:
                existing.image_url = listing.image_url
    return list(merged.values())


def fetch_buynow(query: str, *, max_results: int = 40, headless: bool = True) -> list[BuyNowListing]:
    """Search every buy-now marketplace for `query`; return deduped fixed-price listings."""
    kw = quote(query)
    found: dict[str, BuyNowListing] = {}
    for src in SOURCES:
        html = fetch_browser.fetch(src["url"].format(kw=kw), headless=headless)
        if not html:
            continue
        for L in parse_search(html):
            found.setdefault(L.buyee_url, L)
    out = [L for L in found.values() if L.price_jpy]
    out.sort(key=lambda L: L.price_jpy)
    return out[:max_results]
