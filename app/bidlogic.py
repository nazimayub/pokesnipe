"""Comps-based bid recommendations.

Turns a pile of sold listings into a robust market estimate (median of an
IQR-trimmed sample), then recommends a max bid for each active listing and an
all-in landed-cost estimate including Buyee fees.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, asdict, field

from . import match
from .scraper import ActiveListing, SoldListing


# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #
@dataclass
class FeeSettings:
    """Buyee / forwarding cost model. All JPY unless noted. Tune to your reality."""
    service_fee_jpy: int = 300        # Buyee per-item handling fee
    service_fee_pct: float = 0.0      # extra % of item price, if any
    domestic_shipping_jpy: int = 700  # seller -> Buyee warehouse (estimate)
    intl_shipping_jpy: int = 0        # warehouse -> you (varies wildly; set per batch)
    payment_fee_pct: float = 0.0      # card/PayPal surcharge on subtotal
    jpy_per_usd: float = 0.0          # >0 to show USD estimates (e.g. 155)


@dataclass
class RecSettings:
    target_factor: float = 0.85       # aim to win at this fraction of market value
    bid_increment: int = 100          # round recommended bids to this step (JPY)
    exclude_fixed_price: bool = True  # drop 即決/buy-now comps (not auction battles)
    exclude_fleamarket: bool = True   # drop PayPay flea-market crossposts
    min_comps: int = 4                # below this, confidence = low
    exclude_keywords: tuple[str, ...] = ()  # drop comps/actives containing any of these
    require_keywords: tuple[str, ...] = ()  # keep only comps/actives containing all of these
    include_types: tuple[str, ...] = ()     # restrict to these item types ([] = all)


# --------------------------------------------------------------------------- #
# comps statistics
# --------------------------------------------------------------------------- #
@dataclass
class CompsStats:
    n_total: int
    n_used: int
    market_value: int | None          # robust central estimate (trimmed median)
    mean: int | None
    p25: int | None
    p75: int | None
    low: int | None
    high: int | None
    confidence: str                   # high | medium | low | none
    spread_ratio: float | None        # IQR / median, a volatility gauge
    excluded: int                     # how many comps were filtered out

    def to_dict(self) -> dict:
        return asdict(self)


def _percentile(sorted_vals: list[int], q: float) -> int:
    """Linear-interpolation percentile (q in 0..1)."""
    if not sorted_vals:
        return 0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    frac = pos - lo
    hi = min(lo + 1, len(sorted_vals) - 1)
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac)


def _trim_outliers(prices: list[int]) -> list[int]:
    """Tukey IQR fence: drop points outside [Q1-1.5*IQR, Q3+1.5*IQR]."""
    if len(prices) < 4:
        return sorted(prices)
    s = sorted(prices)
    q1, q3 = _percentile(s, 0.25), _percentile(s, 0.75)
    iqr = q3 - q1
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    kept = [p for p in s if lo <= p <= hi]
    return kept or s


def filter_comps(comps: list[SoldListing], cfg: RecSettings) -> list[SoldListing]:
    """Apply buy-now/flea-market/keyword/type filters; keep priced auction comps."""
    excl = tuple(k.lower() for k in cfg.exclude_keywords if k.strip())
    req = tuple(k.lower() for k in cfg.require_keywords if k.strip())
    types = tuple(cfg.include_types or ())
    out: list[SoldListing] = []
    for c in comps:
        title = c.title.lower()
        if cfg.exclude_fixed_price and c.is_fixed_price:
            continue
        if cfg.exclude_fleamarket and c.is_fleamarket:
            continue
        if types and c.item_type not in types:
            continue
        if excl and any(k in title for k in excl):
            continue
        if req and not all(k in title for k in req):
            continue
        if c.price and c.price > 0:
            out.append(c)
    return out


def _stats_from_prices(prices: list[int], cfg: RecSettings,
                       n_total: int, excluded: int) -> CompsStats:
    if not prices:
        return CompsStats(n_total, 0, None, None, None, None, None, None,
                          "none", None, excluded)
    kept = _trim_outliers(prices)
    n_used = len(kept)
    s = sorted(kept)
    median = round(statistics.median(kept))
    mean = round(statistics.mean(kept))
    p25, p75 = _percentile(s, 0.25), _percentile(s, 0.75)
    spread = (p75 - p25) / median if median else None

    if n_used < cfg.min_comps:
        conf = "low"
    elif spread is not None and spread > 1.0:
        conf = "low"            # prices vary >100% of median -> cohort too mixed
    elif spread is not None and spread > 0.5:
        conf = "medium"
    elif n_used >= 10:
        conf = "high"
    else:
        conf = "medium"

    return CompsStats(
        n_total=n_total, n_used=n_used, market_value=median, mean=mean,
        p25=p25, p75=p75, low=min(s), high=max(s), confidence=conf,
        spread_ratio=round(spread, 2) if spread is not None else None,
        excluded=excluded,
    )


def _stats_of(items: list[SoldListing], cfg: RecSettings) -> CompsStats:
    return _stats_from_prices([c.price for c in items], cfg, len(items), 0)


def compute_comps_stats(comps: list[SoldListing], cfg: RecSettings) -> CompsStats:
    """Blended stats over all filtered comps (kept for back-compat / fallback)."""
    filtered = filter_comps(comps, cfg)
    return _stats_from_prices([c.price for c in filtered], cfg,
                              len(comps), len(comps) - len(filtered))


def compute_markets(comps: list[SoldListing], cfg: RecSettings) -> dict:
    """Break comps into cohorts (type + raw/graded) so recs compare like-with-like."""
    filtered = filter_comps(comps, cfg)
    singles = [c for c in filtered if c.item_type == "single"]
    raw_items = [c for c in singles if not c.grade]
    graded_items = [c for c in singles if c.grade]

    by_grade: dict[str, dict] = {}
    for g in {c.grade for c in graded_items}:
        gi = [c for c in graded_items if c.grade == g]
        if len(gi) >= 3:
            st = _stats_of(gi, cfg)
            by_grade[g] = {"market_value": st.market_value, "n": st.n_used,
                           "confidence": st.confidence}

    by_type: dict[str, dict] = {}
    type_counts: dict[str, int] = {}
    for t in ("single", "sealed", "lot", "accessory"):
        ti = [c for c in filtered if c.item_type == t]
        type_counts[t] = len(ti)
        if ti:
            st = _stats_of(ti, cfg)
            if st.market_value:
                by_type[t] = {"market_value": st.market_value, "n": st.n_used,
                              "confidence": st.confidence}

    return {
        "all": compute_comps_stats(comps, cfg).to_dict(),
        "raw": _stats_of(raw_items, cfg).to_dict() if raw_items else None,
        "graded": _stats_of(graded_items, cfg).to_dict() if graded_items else None,
        "by_grade": by_grade,
        "by_type": by_type,
        "type_counts": type_counts,
        "filtered_count": len(filtered),
        "raw_count": len(raw_items),
        "graded_count": len(graded_items),
    }


def _cohort_stats(active: ActiveListing, filtered: list[SoldListing],
                  cfg: RecSettings) -> tuple[CompsStats, str]:
    """Match this listing to comps of the SAME kind. No cross-type fallback:
    a lot is never priced against single cards, so it can't look like a fake steal.
    Insufficient same-kind comps -> empty stats (NO_DATA), which is the honest answer."""
    empty = _stats_from_prices([], cfg, 0, 0)
    pool = [c for c in filtered if c.item_type == active.item_type]

    if active.item_type == "single":
        if active.grade:
            same = [c for c in pool if c.grade == active.grade]
            if len(same) >= 3:
                return _stats_of(same, cfg), f"{active.grade} single"
            graded = [c for c in pool if c.grade]
            if len(graded) >= 3:
                return _stats_of(graded, cfg), "graded single"
            return empty, f"{active.grade} single"   # graded card, no graded comps
        raw = [c for c in pool if not c.grade]
        if raw:
            return _stats_of(raw, cfg), "raw single"
        return empty, "raw single"

    # sealed / lot / accessory: need enough same-type comps to mean anything
    if len(pool) >= 3:
        return _stats_of(pool, cfg), active.item_type
    return empty, active.item_type


# --------------------------------------------------------------------------- #
# fees / all-in
# --------------------------------------------------------------------------- #
def estimate_all_in(bid: int, fees: FeeSettings) -> dict:
    service = fees.service_fee_jpy + round(bid * fees.service_fee_pct)
    subtotal = bid + service + fees.domestic_shipping_jpy + fees.intl_shipping_jpy
    payment = round(subtotal * fees.payment_fee_pct)
    total = subtotal + payment
    out = {
        "bid": bid,
        "service": service,
        "domestic_shipping": fees.domestic_shipping_jpy,
        "intl_shipping": fees.intl_shipping_jpy,
        "payment": payment,
        "total_jpy": total,
    }
    if fees.jpy_per_usd and fees.jpy_per_usd > 0:
        out["total_usd"] = round(total / fees.jpy_per_usd, 2)
    return out


# --------------------------------------------------------------------------- #
# per-listing recommendation
# --------------------------------------------------------------------------- #
@dataclass
class Recommendation:
    decision: str                     # BID | PASS | WATCH | NO_DATA
    reason: str
    max_bid: int | None               # recommended ceiling (JPY)
    market_value: int | None
    confidence: str
    current_price: int | None
    headroom: int | None              # max_bid - current_price
    deal_score: int                   # 0..100, higher = better opportunity
    all_in: dict | None               # landed-cost estimate at max_bid
    cohort: str                       # which comp cohort was used (raw/PSA10/…)
    caution: str                      # "" or a warning to verify before bidding
    relevance: float                  # 0..1 title match vs the query
    item_type: str                    # single / sealed / lot / accessory
    n_used: int = 0                   # how many sold comps backed the market value

    def to_dict(self) -> dict:
        return asdict(self)


def _round_to(value: float, step: int) -> int:
    if step <= 1:
        return round(value)
    return int(round(value / step) * step)


def _settle_factor(ends_in_seconds: int | None, bids: int) -> float:
    """How 'settled' the current price is. Low when far from close with few bids."""
    if ends_in_seconds is None:
        t = 0.5
    elif ends_in_seconds <= 3600:
        t = 1.0
    elif ends_in_seconds <= 6 * 3600:
        t = 0.85
    elif ends_in_seconds <= 24 * 3600:
        t = 0.6
    elif ends_in_seconds <= 72 * 3600:
        t = 0.4
    else:
        t = 0.3
    if bids >= 10:
        b = 1.0
    elif bids >= 5:
        b = 0.85
    elif bids >= 1:
        b = 0.65
    else:
        b = 0.45
    return max(t, b)  # ending very soon OR heavily bid => price is meaningful


def recommend(active: ActiveListing, filtered: list[SoldListing],
              rec: RecSettings, fees: FeeSettings,
              ref_terms: list[str] | None = None) -> Recommendation:
    stats, cohort = _cohort_stats(active, filtered, rec)
    mv = stats.market_value
    cur = active.current_price or 0
    grade_lbl = f" [{active.grade}]" if active.grade else ""
    rel = match.relevance(active.title, ref_terms or [])

    if mv is None:
        return Recommendation(
            "NO_DATA", "No usable sold comps for this search — refine the query.",
            None, None, stats.confidence, active.current_price, None, 0, None,
            cohort, "", rel, active.item_type, n_used=stats.n_used)

    max_bid = _round_to(mv * rec.target_factor, rec.bid_increment)
    headroom = max_bid - cur
    settle = _settle_factor(active.ends_in_seconds, active.bids)
    cohort_txt = f"{cohort} ¥{mv:,}"

    # plausibility: a price far under comps usually means a different/lesser item
    suspicious = cur > 0 and stats.low is not None and (
        cur < 0.30 * mv or cur < 0.6 * stats.low
    )
    caution = ""

    if cur >= mv:
        decision = "PASS"
        reason = f"Current ¥{cur:,} already at/above {cohort_txt}{grade_lbl}."
    elif headroom <= 0:
        decision = "PASS"
        reason = (f"Current ¥{cur:,} ≥ ceiling ¥{max_bid:,} "
                  f"({int(rec.target_factor*100)}% of {cohort_txt}).")
    else:
        decision = "BID"
        reason = (f"Bid up to ¥{max_bid:,} ({int(rec.target_factor*100)}% of "
                  f"{cohort_txt}{grade_lbl}); ¥{headroom:,} over current ¥{cur:,}.")

    # downgrades / cautions (only matter for would-be BIDs)
    if decision == "BID":
        if stats.confidence == "low":
            decision = "WATCH"
            caution = "Comps thin/volatile — eyeball the listing."
        elif rel < 0.25:
            decision = "WATCH"
            caution = f"Weak title match ({int(rel*100)}%) — may be a different card. Verify."
        elif suspicious:
            decision = "WATCH"
            caution = ("Current price is far below comps — likely a different card, "
                       "condition, or lot. Verify it's the same item.")
        elif settle < 0.5:
            decision = "WATCH"
            caution = "Auction is early with few bids — price will likely rise; revisit near close."
        elif active.item_type != "single" and active.item_type in ("lot", "accessory"):
            caution = f"This is a {active.item_type}, not a single card — priced vs other {active.item_type}s."

    # deal score: discount vs market, tempered by confidence, settledness, plausibility, relevance
    discount = max(0.0, (mv - cur) / mv) if mv else 0.0
    conf_w = {"high": 1.0, "medium": 0.8, "low": 0.5, "none": 0.0}[stats.confidence]
    score = min(100.0, discount * 100) * conf_w * settle
    if suspicious:
        score *= 0.3
    if rel < 0.25:
        score *= 0.25
    elif rel < 0.5:
        score *= 0.7
    deal_score = int(round(score))

    return Recommendation(
        decision=decision,
        reason=reason,
        max_bid=max_bid,
        market_value=mv,
        confidence=stats.confidence,
        current_price=active.current_price,
        headroom=headroom,
        deal_score=deal_score,
        all_in=estimate_all_in(max_bid, fees),
        cohort=cohort,
        caution=caution,
        relevance=rel,
        item_type=active.item_type,
        n_used=stats.n_used,
    )


def recommend_buynow(listing, filtered: list[SoldListing],
                     rec: RecSettings, fees: FeeSettings,
                     ref_terms: list[str] | None = None) -> dict:
    """Recommendation for a FIXED-PRICE (buy-now) listing.

    Unlike an auction there's no bidding and no time-decay: the deal is simply the
    asking price vs the matched-cohort market value. Returns a dict (BUY / PASS /
    WATCH / NO_DATA) with the spread and an all-in landed cost at the asking price.
    `listing` needs .item_type, .grade, .price_jpy, .title (BuyNowListing fits)."""
    stats, cohort = _cohort_stats(listing, filtered, rec)
    mv = stats.market_value
    price = listing.price_jpy or 0
    grade_lbl = f" [{listing.grade}]" if listing.grade else ""
    rel = match.relevance(listing.title, ref_terms or [])
    base = {
        "market_value": mv, "confidence": stats.confidence, "price": listing.price_jpy,
        "cohort": cohort, "relevance": rel, "item_type": listing.item_type,
        "n_used": stats.n_used, "all_in": estimate_all_in(price, fees) if price else None,
    }

    if mv is None or not price:
        return {**base, "decision": "NO_DATA", "spread": None, "margin_pct": None,
                "deal_score": 0, "caution": "",
                "reason": "No usable sold comps for this search — refine the query."}

    spread = mv - price
    margin_pct = round(spread / price * 100) if price else 0
    suspicious = stats.low is not None and (price < 0.30 * mv or price < 0.6 * stats.low)
    caution = ""

    if price >= mv:
        decision = "PASS"
        reason = f"Asking ¥{price:,} at/above {cohort} value ¥{mv:,}{grade_lbl}."
    else:
        decision = "BUY"
        reason = f"¥{price:,} vs {cohort} ¥{mv:,}{grade_lbl} — +¥{spread:,} ({margin_pct}%) under market."

    if decision == "BUY":
        if stats.confidence == "low":
            decision, caution = "WATCH", "Comps thin/volatile — eyeball the listing."
        elif rel < 0.25:
            decision, caution = "WATCH", f"Weak title match ({int(rel*100)}%) — may be a different card. Verify."
        elif suspicious:
            decision, caution = "WATCH", ("Price far below comps — likely a different card, "
                                          "condition, or a lot. Verify it's the same item.")
        elif listing.item_type in ("lot", "accessory"):
            caution = f"This is a {listing.item_type}, not a single card — priced vs other {listing.item_type}s."

    discount = max(0.0, spread / mv) if mv else 0.0
    conf_w = {"high": 1.0, "medium": 0.8, "low": 0.5, "none": 0.0}[stats.confidence]
    score = min(100.0, discount * 100) * conf_w
    if suspicious:
        score *= 0.3
    if rel < 0.25:
        score *= 0.25
    elif rel < 0.5:
        score *= 0.7

    return {**base, "decision": decision, "reason": reason, "spread": spread,
            "margin_pct": margin_pct, "deal_score": int(round(score)), "caution": caution}
