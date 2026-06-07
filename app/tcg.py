"""TCGplayer market value (US) for a card — replaces the eBay-derived valuation.

Uses TCGplayer's public search + pricepoints endpoints (no key). Match a card by its
collector number (e.g. "114/081") within the Pokemon-Japan product line, then read the
market price (falling back to the listed-median when a brand-new card has no market yet).
"""
from __future__ import annotations

import httpx

SEARCH = "https://mp-search-api.tcgplayer.com/v1/search/request"
PRICEPOINTS = "https://mpapi.tcgplayer.com/v2/product/{pid}/pricepoints"
PRODUCT_URL = "https://www.tcgplayer.com/product/{pid}"

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Accept": "application/json", "Content-Type": "application/json",
    "Origin": "https://www.tcgplayer.com", "Referer": "https://www.tcgplayer.com/search/",
}


def _client(client):
    return client or httpx.Client(headers=HEADERS, timeout=20, follow_redirects=True)


def search(query: str, client: httpx.Client | None = None) -> list[dict]:
    c = _client(client)
    try:
        body = {"algorithm": "sales_dismax", "from": 0, "size": 20,
                "context": {"shippingCountry": "US"},
                "filters": {"term": {"productLineName": ["pokemon-japan"]}, "range": {}, "match": {}},
                "listingSearch": {"context": {"cart": {}},
                                  "filters": {"term": {}, "range": {}, "exclude": {}}},
                "sort": {}}
        r = c.post(SEARCH, params={"q": query, "isList": "false"}, json=body)
        if r.status_code != 200:
            return []
        return r.json().get("results", [{}])[0].get("results", [])
    except Exception:  # noqa: BLE001
        return []
    finally:
        if client is None:
            c.close()


def _pricepoints(pid: int, client: httpx.Client) -> dict:
    """Return {market, median_asking} from pricepoints. 'market' = real recent-sales price
    (Foil preferred, else any printing). 'median_asking' = median of current listings."""
    out = {"market": None, "median_asking": None}
    try:
        r = client.get(PRICEPOINTS.format(pid=pid))
        if r.status_code != 200:
            return out
        pts = r.json()
        # prefer the foil/holo printing's market price; fall back to any non-null
        order = sorted(pts, key=lambda p: 0 if p.get("printingType") in ("Foil", "Holofoil") else 1)
        for p in order:
            if out["market"] is None and p.get("marketPrice"):
                out["market"] = p["marketPrice"]
            if out["median_asking"] is None and p.get("listedMedianPrice"):
                out["median_asking"] = p["listedMedianPrice"]
        return out
    except Exception:  # noqa: BLE001
        return out


def market_value(query: str, number: str, client: httpx.Client | None = None) -> dict:
    """US value for the card matching `number` (e.g. '114/081').

    Uses ONLY the real sales-based market price. If TCGplayer has no market price yet
    (brand-new / thin), price is None and reliable=False — asking prices are reported for
    context (lowest / median_asking) but never used as the value, so we don't invent edges.
    """
    c = _client(client)
    try:
        results = search(query, c)
        match = next((it for it in results if number in (it.get("productName") or "")), None)
        if not match:
            return {"price": None, "reliable": False, "error": "no TCG match"}
        pid = int(match.get("productId"))
        listings = int(match.get("totalListings") or 0)
        lowest = match.get("lowestPrice")
        market = match.get("marketPrice")
        pp = _pricepoints(pid, c)
        if not market:
            market = pp["market"]
        base = {"product_id": pid, "name": match.get("productName"),
                "set": match.get("setName"), "url": PRODUCT_URL.format(pid=pid),
                "listings": listings, "lowest": lowest,
                "median_asking": pp["median_asking"], "error": None}
        if market:
            return {**base, "price": round(market, 2), "basis": "market", "reliable": True}
        # no sales-based price -> thin market; do NOT use asking as value
        return {**base, "price": None, "basis": "no-market", "reliable": False}
    finally:
        if client is None:
            c.close()


if __name__ == "__main__":
    import sys, io, json
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    print(json.dumps(market_value("mega gengar ex 240", "240/193"), ensure_ascii=False, indent=2))
