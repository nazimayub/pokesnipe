"""Scrapes Yahoo Auctions Japan (which Buyee proxies).

Two data sources, both validated against the live site:
  * ACTIVE listings  -> server-rendered HTML, parsed from <li class="Product">
  * SOLD comps       -> embedded Next.js JSON in <script id="__NEXT_DATA__">

Buyee has no public API; it proxies Yahoo Auctions, and a Yahoo auction id
maps 1:1 to a Buyee item URL, so we read Yahoo (cleaner data) and link to Buyee.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup

# Japan Standard Time — auction end times are JST.
JST = timezone(timedelta(hours=9))

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": _UA,
    "Accept-Language": "ja,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

ACTIVE_URL = "https://auctions.yahoo.co.jp/search/search"
CLOSED_URL = "https://auctions.yahoo.co.jp/closedsearch/closedsearch"
BUYEE_ITEM = "https://buyee.jp/item/yahoo/auction/{id}"
YAHOO_ITEM = "https://page.auctions.yahoo.co.jp/jp/auction/{id}"

# Sort keys accepted by Yahoo's active search (s1=sort field, o1=order).
SORTS = {
    "end_soon":   {"s1": "end", "o1": "a"},   # ending soonest first
    "end_late":   {"s1": "end", "o1": "d"},
    "price_low":  {"s1": "cbids", "o1": "a"},  # current price ascending
    "price_high": {"s1": "cbids", "o1": "d"},
    "new":        {"s1": "new", "o1": "d"},
    "bids":       {"s1": "bids", "o1": "d"},
}


@dataclass
class ActiveListing:
    auction_id: str
    title: str
    current_price: int | None          # JPY
    buyout_price: int | None           # 即決 JPY, if any
    bids: int
    postage: str                       # raw text, e.g. "+送料230円" / "送料無料"
    ends_in_seconds: int | None        # parsed from relative "残り" text
    ends_at: str | None                # ISO approx end time (now + ends_in)
    grade: str | None                  # PSA10 / BGS9.5 / GRADED / None(raw)
    item_type: str                     # single / sealed / lot / accessory
    image_url: str | None
    yahoo_url: str
    buyee_url: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SoldListing:
    auction_id: str
    title: str
    price: int                         # winning/sold price JPY
    bids: int
    ended_at: str | None               # ISO
    is_fixed_price: bool               # 即決/buy-now (not a real auction battle)
    is_fleamarket: bool                # PayPay flea-market crosspost
    grade: str | None                  # PSA10 / BGS9.5 / GRADED / None(raw)
    item_type: str                     # single / sealed / lot / accessory
    image_url: str | None
    buyee_url: str

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
_YEN_RE = re.compile(r"([\d,]+)\s*円")
_ID_RE = re.compile(r"/auction/([a-zA-Z]?\d{6,})")
_TIME_UNITS = {"日": 86400, "時間": 3600, "分": 60, "秒": 1}
_TIME_TOKEN_RE = re.compile(r"(\d+)\s*(日|時間|分|秒)")

# Grading: needs a brand AND a numeric grade (so "PSA提出用" = raw, not graded).
_GRADE_RE = re.compile(r"(PSA|BGS|CGC|SGC|ARS)\s*\.?\s*(10|9\.5|9|8\.5|8|7|6|5|4|3|2|1)\b", re.I)
_GENERIC_GRADE_RE = re.compile(r"(鑑定済|gem\s*mint)", re.I)


def detect_grade(title: str) -> str | None:
    """Return a normalized grade label (e.g. 'PSA10', 'BGS9.5') or None if raw."""
    if not title:
        return None
    m = _GRADE_RE.search(title)
    if m:
        return f"{m.group(1).upper()}{m.group(2)}"
    if _GENERIC_GRADE_RE.search(title):
        return "GRADED"
    return None


# Item-type classification (the *form* of the product; grade is tracked separately).
ITEM_TYPES = ("single", "sealed", "lot", "accessory")
_ACCESSORY_KW = ("スリーブ", "デッキシールド", "プレイマット", "ローダー", "バインダー",
                 "デッキケース", "カードケース", "トップローダー", "メザスタ", "フレンダ",
                 "ガオーレ", "playmat", "sleeve", "binder", "ファイル")
_SEALED_KW = ("未開封", "シュリンク", "box", "ボックス", "パック", "booster", "新品未開封")
_LOT_KW = ("まとめ", "セット", "大量", "引退", "コレクション", "ロット", "詰め合わせ", "点セット")
_LOT_COUNT_RE = re.compile(r"\d{2,}\s*枚")


def classify_item(title: str) -> str:
    """Classify a listing's product form: single | sealed | lot | accessory."""
    if not title:
        return "single"
    t = title.lower()
    if any(k in t for k in _ACCESSORY_KW):
        return "accessory"
    if any(k in t for k in _SEALED_KW):
        return "sealed"
    if _LOT_COUNT_RE.search(t) or any(k in t for k in _LOT_KW):
        return "lot"
    return "single"


def _yen(text: str | None) -> int | None:
    if not text:
        return None
    m = _YEN_RE.search(text)
    return int(m.group(1).replace(",", "")) if m else None


def _auction_id(href: str | None) -> str | None:
    if not href:
        return None
    m = _ID_RE.search(href)
    return m.group(1) if m else None


def _parse_relative_time(text: str | None) -> int | None:
    """'1日' / '12時間' / '残り3分' -> seconds. None if unparseable/ended."""
    if not text:
        return None
    if "終了" in text:
        return 0
    total = 0
    for num, unit in _TIME_TOKEN_RE.findall(text):
        total += int(num) * _TIME_UNITS[unit]
    return total or None


def _client(client: httpx.Client | None) -> tuple[httpx.Client, bool]:
    if client is not None:
        return client, False
    return httpx.Client(headers=HEADERS, timeout=25, follow_redirects=True), True


def _get(url: str, params: dict, client: httpx.Client | None, retries: int = 2) -> str:
    c, owned = _client(client)
    try:
        last = None
        for attempt in range(retries + 1):
            try:
                r = c.get(url, params=params)
                r.raise_for_status()
                return r.text
            except Exception as e:  # noqa: BLE001 - retry transient failures
                last = e
        raise last  # type: ignore[misc]
    finally:
        if owned:
            c.close()


# --------------------------------------------------------------------------- #
# active listings
# --------------------------------------------------------------------------- #
def fetch_active(
    query: str,
    *,
    max_results: int = 50,
    sort: str = "end_soon",
    price_min: int | None = None,
    price_max: int | None = None,
    client: httpx.Client | None = None,
) -> list[ActiveListing]:
    params = {"p": query, "va": query, "n": min(max_results, 100)}
    params.update(SORTS.get(sort, SORTS["end_soon"]))
    if price_min is not None:
        params["aucminprice"] = price_min
    if price_max is not None:
        params["aucmaxprice"] = price_max

    try:
        html = _get(ACTIVE_URL, params, client)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:  # no matching listings
            return []
        raise
    soup = BeautifulSoup(html, "lxml")
    now = datetime.now(JST)
    out: list[ActiveListing] = []

    for node in soup.select("li.Product"):
        link = node.select_one("a.Product__titleLink[href]") or node.select_one(
            "a[href*='/auction/']"
        )
        if not link:
            continue
        aid = _auction_id(link.get("href", ""))
        if not aid:
            continue
        title = link.get_text(" ", strip=True)

        # prices: each <span class="Product__price"> holds a label (現在/即決) + value
        current = buyout = None
        for ps in node.select("span.Product__price"):
            label = ps.select_one(".Product__label")
            value = ps.select_one(".Product__priceValue")
            ltxt = label.get_text(strip=True) if label else ""
            val = _yen(value.get_text() if value else None)
            if "現在" in ltxt or "落札" in ltxt:
                current = val
            elif "即決" in ltxt:
                buyout = val
            elif current is None:
                current = val

        bid_node = node.select_one(".Product__bid")
        try:
            bids = int(re.sub(r"\D", "", bid_node.get_text())) if bid_node else 0
        except ValueError:
            bids = 0

        postage_node = node.select_one(".Product__postage")
        postage = postage_node.get_text(" ", strip=True) if postage_node else ""

        time_node = node.select_one(".Product__time")
        ends_in = _parse_relative_time(time_node.get_text() if time_node else None)
        ends_at = (now + timedelta(seconds=ends_in)).isoformat() if ends_in else None

        img = node.select_one("img.Product__imageData") or node.select_one("img")
        image_url = None
        if img:
            image_url = img.get("src") or img.get("data-src") or img.get("data-auto-src")

        out.append(
            ActiveListing(
                auction_id=aid,
                title=title,
                current_price=current,
                buyout_price=buyout,
                bids=bids,
                postage=postage,
                ends_in_seconds=ends_in,
                ends_at=ends_at,
                grade=detect_grade(title),
                item_type=classify_item(title),
                image_url=image_url,
                yahoo_url=YAHOO_ITEM.format(id=aid),
                buyee_url=BUYEE_ITEM.format(id=aid),
            )
        )
        if len(out) >= max_results:
            break
    return out


# --------------------------------------------------------------------------- #
# sold comps
# --------------------------------------------------------------------------- #
def _next_data(html: str) -> dict | None:
    soup = BeautifulSoup(html, "lxml")
    tag = soup.find("script", id="__NEXT_DATA__")
    if not tag or not tag.string:
        return None
    try:
        return json.loads(tag.string)
    except json.JSONDecodeError:
        return None


def _find_listing_items(data: dict) -> list[dict]:
    """Locate the sold-items array regardless of small wrapper-key changes."""
    # Known stable path first.
    try:
        return data["props"]["pageProps"]["initialState"]["search"]["items"]["listing"]["items"]
    except (KeyError, TypeError):
        pass

    # Fallback: walk for a list of dicts that look like auction items.
    found: list[dict] = []

    def walk(o):
        nonlocal found
        if found:
            return
        if isinstance(o, dict):
            if o.get("items") and isinstance(o["items"], list):
                first = o["items"][0] if o["items"] else None
                if isinstance(first, dict) and "auctionId" in first:
                    found = o["items"]
                    return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data)
    return found


def fetch_comps(query: str, *, client: httpx.Client | None = None) -> list[SoldListing]:
    try:
        html = _get(CLOSED_URL, {"p": query, "va": query}, client)
    except httpx.HTTPStatusError as e:
        # Yahoo returns 404 when a query has no sold history — that's "no comps", not an error.
        if e.response.status_code == 404:
            return []
        raise
    data = _next_data(html)
    if not data:
        return []
    out: list[SoldListing] = []
    for it in _find_listing_items(data):
        price = it.get("price")
        aid = it.get("auctionId")
        if not price or not aid:
            continue
        title = it.get("title", "")
        out.append(
            SoldListing(
                auction_id=aid,
                title=title,
                price=int(price),
                bids=int(it.get("bidCount") or 0),
                ended_at=it.get("endTime"),
                is_fixed_price=bool(it.get("isFixedPrice")),
                is_fleamarket=bool(it.get("isFleamarketItem")),
                grade=detect_grade(title),
                item_type=classify_item(title),
                image_url=it.get("imageUrl"),
                buyee_url=BUYEE_ITEM.format(id=aid),
            )
        )
    return out
