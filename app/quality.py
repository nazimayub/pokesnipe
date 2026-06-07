"""Card quality by READING each auction's description + Yahoo condition field.

Fetches the auction detail page, extracts the structured 商品の状態 (condition) and the
seller's free-text 商品説明 (#description), and distills a short quality label + flags.
"""
from __future__ import annotations

import re
import httpx
from bs4 import BeautifulSoup

from .scraper import HEADERS

# Yahoo's standard condition values -> concise English grade
_COND_MAP = [
    ("新品、未使用", "New"),
    ("未使用に近い", "Near Mint"),
    ("目立った傷や汚れなし", "Excellent"),
    ("やや傷や汚れあり", "Light wear"),
    ("傷や汚れあり", "Worn"),
    ("全体的に状態が悪い", "Poor"),
    ("未使用", "New"),
]
_COND_RE = re.compile("|".join(re.escape(k) for k, _ in _COND_MAP))

# read in the DESCRIPTION text only (not boilerplate)
_NEG = {"白欠け": "white-edge", "折れ": "crease", "曲がり": "bend", "へこみ": "dent",
        "凹み": "dent", "初期傷": "factory-flaw", "スレ": "scuff", "ダメージ": "damage",
        "傷あり": "scratch", "キズあり": "scratch", "汚れ": "dirt", "難あり": "flawed",
        "状態が悪い": "poor"}
_POS = {"完美品": "perfect", "極美品": "near-perfect", "美品": "mint-ish",
        "新品未開封": "sealed", "未開封": "sealed"}
# NOTE: Yahoo's singles template line "鑑定済ケース なし" means NOT slabbed (raw).
# Only treat as graded if it explicitly says あり, or a real grade appears.
_SLAB_RE = re.compile(r"鑑定済ケース\s*あり|(PSA|BGS|CGC|ARS)\s*\d")


def quality(auction_url: str, client: httpx.Client | None = None) -> dict:
    own = client is None
    c = client or httpx.Client(headers=HEADERS, timeout=20, follow_redirects=True)
    try:
        r = c.get(auction_url)
        html = r.text
        soup = BeautifulSoup(html, "lxml")

        # 1) structured condition (appears once in the item table)
        m = _COND_RE.search(html)
        cond_jp = m.group(0) if m else None
        grade = next((g for k, g in _COND_MAP if k == cond_jp), "?") if cond_jp else "?"

        # 2) read the seller's description text
        desc_node = soup.select_one("#description")
        desc = desc_node.get_text(" ", strip=True) if desc_node else ""

        neg = sorted({lbl for kw, lbl in _NEG.items() if kw in desc})
        pos = sorted({lbl for kw, lbl in _POS.items() if kw in desc})
        if _SLAB_RE.search(desc):
            pos.append("graded-slab")
        note = ""
        if neg:
            note = "⚠ " + ", ".join(neg)
        elif pos:
            note = ", ".join(pos)
        return {"grade": grade, "condition_jp": cond_jp, "note": note,
                "neg": neg, "pos": pos, "desc_len": len(desc)}
    except Exception as ex:  # noqa: BLE001
        return {"grade": "?", "condition_jp": None, "note": f"(read failed)", "neg": [], "pos": []}
    finally:
        if own:
            c.close()


if __name__ == "__main__":
    import sys, io, json
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    url = sys.argv[1] if len(sys.argv) > 1 else "https://page.auctions.yahoo.co.jp/jp/auction/t1232127624"
    print(json.dumps(quality(url), ensure_ascii=False, indent=2))
