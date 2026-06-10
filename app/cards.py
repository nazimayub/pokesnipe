"""Card registry + fuzzy collector-number matching.

The watch list is keyed by a card's **set code + collector number** (e.g. `m5`
+ `114/081`) instead of a hand-typed Japanese query, so it's precise and stable.
A small JSON registry (`data/cards.json`) maps each id -> the Japanese search
query, TCGplayer query, and display name. Unknown ids can be *learned* once (the
caller supplies the JP query) and reused by id forever after.

Fuzzy number matching (`number_matches`) makes a listing surface even when the
seller formats the number oddly: `114-081`, `114 081`, full-width `１１４/０８１`,
no-slash `114081`, or zero-stripped `114/81` all match the canonical `114/081`.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
REGISTRY_PATH = DATA_DIR / "cards.json"

# full-width ASCII (０-９Ａ-Ｚ／) -> half-width, then strip separators/spaces.
_FW = {i: i - 0xFEE0 for i in range(0xFF01, 0xFF5F)}
_SEP = re.compile(r"[\s　\-_/().．・,。、]+")

# A collector number: 1-3 digits, a slash/dash, 1-3 digits  (e.g. 114/081, 240-193).
_NUMBER_RE = re.compile(r"(\d{1,3})\s*[/\-／－]\s*(\d{1,3})")
# A bare set-size-less number some sellers use (e.g. just "308" SSR).
_BARE_RE = re.compile(r"\b(\d{1,4})\b")

_VALID_TYPES = ("auctions", "listings", "both")


def _norm(s: str) -> str:
    """Lowercase, full-width->half-width, and strip all separators/spaces."""
    return _SEP.sub("", (s or "").translate(_FW).lower())


def looks_like_number(token: str) -> bool:
    """True if a token is (or contains) a collector number we should fuzzy-match."""
    return bool(_NUMBER_RE.search((token or "").translate(_FW)))


def normalized_number_keys(num: str) -> set[str]:
    """Canonical normalized forms of a collector number, incl. zero-stripped parts.

    '114/081' -> {'114081', '11481'};  '114' -> {'114'}.  All separator/width
    variants collapse onto these, so a substring test against a normalized title
    catches '114-081', '114 081', '１１４/０８１', '114081', '114/81', etc.
    """
    s = (num or "").translate(_FW)
    m = _NUMBER_RE.search(s)
    keys: set[str] = set()
    if m:
        a, b = m.group(1), m.group(2)
        for aa in {a, str(int(a))}:        # 114 (no leading zeros to strip here)
            for bb in {b, str(int(b))}:    # 081 and 81
                keys.add(_norm(f"{aa}{bb}"))
    else:
        m2 = _BARE_RE.search(s)
        if m2:
            keys.add(_norm(m2.group(1)))
    return {k for k in keys if k}


def number_matches(num: str, title: str) -> bool:
    """True if `title` contains the collector number `num` in ANY common format."""
    keys = normalized_number_keys(num)
    if not keys:
        return True  # nothing to constrain on -> don't reject
    nt = _norm(title)
    return any(k in nt for k in keys)


def card_id(set_code: str, number: str) -> str:
    """Stable lookup key for a card, e.g. ('M5', '114/081') -> 'm5 114/081'."""
    return f"{(set_code or '').strip().lower()} {(number or '').strip()}".strip()


# --------------------------------------------------------------------------- #
# registry
# --------------------------------------------------------------------------- #
def load_registry() -> dict:
    if not REGISTRY_PATH.exists():
        return {"cards": []}
    try:
        data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        data.setdefault("cards", [])
        return data
    except (json.JSONDecodeError, OSError):
        return {"cards": []}


def save_registry(data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REGISTRY_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _same_card(entry: dict, set_code: str, number: str) -> bool:
    if (entry.get("set") or "").strip().lower() != (set_code or "").strip().lower():
        return False
    return number_matches(entry.get("number", ""), number) or \
        normalized_number_keys(entry.get("number", "")) & normalized_number_keys(number) != set()


def lookup(set_code: str, number: str) -> dict | None:
    """Return the registry card for a set+number, or None if not learned yet."""
    for c in load_registry().get("cards", []):
        if _same_card(c, set_code, number):
            return c
    return None


def learn(set_code: str, number: str, jp_query: str,
          name: str = "", tcg_query: str = "", set_name: str = "") -> dict:
    """Add (or update) a card in the registry so its id alone resolves next time."""
    data = load_registry()
    card = {
        "set": (set_code or "").strip().lower(),
        "set_name": set_name.strip(),
        "number": (number or "").strip(),
        "name": (name.strip() or f"{set_code.upper()} {number}".strip()),
        "jp_query": jp_query.strip(),
        "tcg_query": tcg_query.strip(),
    }
    cards = [c for c in data.get("cards", []) if not _same_card(c, set_code, number)]
    cards.append(card)
    data["cards"] = cards
    save_registry(data)
    return card


def identify(number: str, client=None) -> list[dict]:
    """Resolve a bare collector number (e.g. '261/172') to candidate card(s) via
    TCGplayer, so the UI can show name+set+image for confirmation — no set code or
    Japanese needed from the user. Returns [] if nothing matches."""
    from . import tcg
    number = (number or "").strip()
    if not number:
        return []
    try:
        results = tcg.search(number, client)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for r in results:
        pname = r.get("productName") or ""
        if number not in pname:
            continue
        pid = int(float(r.get("productId"))) if r.get("productId") else None
        short = pname.split(" - ")[0].strip()  # "Giratina VSTAR - 261/172" -> "Giratina VSTAR"
        out.append({
            "number": number,
            "name": short,
            "full_name": pname,
            "set": (r.get("setCode") or "").lower(),
            "set_name": r.get("setName"),
            "rarity": r.get("rarityName"),
            "tcg_query": short,
            "product_id": pid,
            "image": (f"https://tcgplayer-cdn.tcgplayer.com/product/{pid}_in_1000x1000.jpg"
                      if pid else None),
            "market_usd": r.get("marketPrice"),
        })
    return out


def to_watch_entry(card: dict, types: str = "auctions", raw_only: bool = True) -> dict:
    """Build a monitor watch entry from a registry card.

    The require keyword is the full collector number (fuzzy-matched downstream),
    so formatting variants in titles still match.
    """
    types = types if types in _VALID_TYPES else "auctions"
    num = card.get("number", "")
    return {
        "name": card.get("name") or card.get("jp_query", ""),
        "yq": card.get("jp_query", ""),
        "req": [num] if num else [],
        "exc": ["PSA", "BGS", "鑑定", "CGC"] if raw_only else [],
        "tq": card.get("tcg_query", ""),
        "num": num,
        "set": card.get("set", ""),
        "types": types,
    }
