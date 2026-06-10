"""PokeSnipe dashboard — a colorful browser UI over the same engine the bot uses.

Run:  .venv\\Scripts\\python.exe -m streamlit run dashboard.py
"""
from __future__ import annotations

import html as _html
import json
from pathlib import Path
from urllib.parse import quote

import streamlit as st

from app import cards, core, fx, scraper, store

DATA = Path(__file__).resolve().parent / "data"
MCONFIG = DATA / "monitor_config.json"
EXC_RAW = ["PSA", "BGS", "鑑定", "CGC"]

st.set_page_config(page_title="PokeSnipe", page_icon="🐉", layout="wide")

st.markdown("""
<style>
  @import url('https://fonts.googleapis.com/css2?family=Baloo+2:wght@600;700;800&family=Nunito:wght@400;600;700;800&display=swap');
  html, body, [class*="css"], .stMarkdown, p, span, div { font-family:'Nunito',sans-serif; }
  .block-container { padding-top: 1.6rem; max-width: 1200px; }
  .stApp { background:
      radial-gradient(1200px 500px at 10% -5%, #2a75bb22, transparent),
      radial-gradient(900px 500px at 95% 0%, #ff535022, transparent), #0e1014; }
  .ps-hero-wrap { background:linear-gradient(120deg,#2a75bb33,#ff535033 50%,#ffcb0533);
      border:1px solid #2c3242; border-radius:20px; padding:16px 24px; margin-bottom:8px;
      box-shadow:0 6px 24px #00000040; }
  .ps-hero { font-family:'Baloo 2',cursive; font-size:2.5rem; font-weight:800; line-height:1.1;
      background:linear-gradient(90deg,#ffcb05,#ff5350 55%,#2a9bff);
      -webkit-background-clip:text; background-clip:text; -webkit-text-fill-color:transparent; }
  .ps-sub { color:#aeb6c2; font-weight:600; }
  div[data-testid="stMetric"] { background:#16181f; border:1px solid #2a2f3a;
      border-radius:16px; padding:12px 18px; box-shadow:0 3px 0 #0000004d; }
  div[data-testid="stMetricValue"] { font-family:'Baloo 2',cursive; color:#ffcb05; }
  button[data-baseweb="tab"] { font-family:'Baloo 2',cursive; font-weight:700; font-size:1.02rem; }
  button[data-baseweb="tab"][aria-selected="true"] { color:#ffcb05; }
  .stTabs [data-baseweb="tab-highlight"] { background:#ffcb05; height:3px; border-radius:3px; }
  h2, h3 { font-family:'Baloo 2',cursive !important; }
  .ps-pill { display:inline-block; padding:5px 13px; margin:3px 5px 3px 0; border-radius:999px;
      font-size:.82rem; font-weight:700; color:#fff;
      background:linear-gradient(120deg,#2a75bb,#3b8bff); }
  .ps-stars { font-size:1.15rem; letter-spacing:1px; color:#ffcb05; }
  .ps-badge { display:inline-block; padding:3px 13px; border-radius:999px;
      font-weight:800; font-size:.85rem; font-family:'Baloo 2',cursive; }
  .ps-link { color:#7cc0ff; text-decoration:none; font-weight:800; font-size:.85rem; }
</style>
""", unsafe_allow_html=True)

DECISION_STYLE = {
    "BID": ("🟢", "#2ecc71"), "BUY": ("🟢", "#2ecc71"),
    "WATCH": ("🟡", "#f1c40f"),
    "PASS": ("🔴", "#e74c3c"), "NO_DATA": ("⚪", "#95a5a6"),
}
CONF_STARS = {"high": 5.0, "medium": 3.5, "low": 1.5, "none": 0.0}


def esc(s) -> str:
    return _html.escape(str(s or ""))


def stars(v: float) -> str:
    v = max(0.0, min(5.0, v))
    n = int(round(v))
    return "★" * n + "☆" * (5 - n)


@st.cache_data(ttl=600, show_spinner=False)
def get_fx() -> float | None:
    try:
        rate, _ = fx.usd_to_jpy()
        return rate
    except Exception:  # noqa: BLE001
        return None


def usd(jpy, rate) -> str:
    if jpy is None:
        return "—"
    return f"${jpy / rate:,.0f}" if rate else f"¥{jpy:,.0f}"


def load_watches() -> list[dict]:
    try:
        return json.loads(MCONFIG.read_text(encoding="utf-8")).get("watch", [])
    except Exception:  # noqa: BLE001
        return []


def save_watches(watch: list[dict]) -> None:
    try:
        cfg = json.loads(MCONFIG.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        cfg = {"watch": []}
    cfg["watch"] = watch
    MCONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def settings():
    return store.load()["settings"]


def comps_url(query: str) -> str:
    return f"{scraper.CLOSED_URL}?p={quote(query)}&va={quote(query)}"


def mini(label: str, s5: float) -> str:
    """Compact inline factor: 'label ★★★☆☆'."""
    return (f"<span style='margin-right:16px; white-space:nowrap'>{label} "
            f"<span class='ps-stars' style='font-size:.95rem'>{stars(s5)}</span></span>")


def render_factors(row: dict, rec: dict, is_buynow: bool) -> None:
    """Inline multi-factor breakdown — always visible, so the overall star is never a mystery."""
    mv = rec.get("market_value")
    price = row.get("price_jpy") if is_buynow else row.get("current_price")
    discount = max(0.0, (mv - price) / mv) if (mv and price) else 0.0
    value_5 = min(5.0, discount / 0.5 * 5.0)                 # 50%+ under market -> 5★
    conf_5 = CONF_STARS.get(rec.get("confidence"), 0.0)
    match_5 = float(rec.get("relevance") or 0.0) * 5.0
    grade = row.get("grade") or "raw"

    st.markdown(mini("💰 Value", value_5) + mini("📊 Confidence", conf_5)
                + mini("🎯 Match", match_5), unsafe_allow_html=True)
    margin = (mv - price) if (mv and price) else None
    st.caption(
        f"💰 {discount*100:.0f}% under market"
        + (f" (≈¥{margin:,})" if margin else "")
        + f"  ·  📊 {rec.get('n_used', 0)} sold comps ({rec.get('confidence', '—')})"
        + f"  ·  🎯 {float(rec.get('relevance') or 0)*100:.0f}% title match"
        + f"  ·  🃏 {grade}")


def render_listing(row: dict, rate: float | None) -> None:
    rec = row.get("rec") or {}
    decision = rec.get("decision", "—")
    emoji, color = DECISION_STYLE.get(decision, ("", "#888888"))
    is_buynow = "price_jpy" in row
    price = row.get("price_jpy") if is_buynow else row.get("current_price")
    overall = (rec.get("deal_score", 0)) / 20.0  # 0..5

    with st.container(border=True):
        c1, c2 = st.columns([1, 5])
        with c1:
            if row.get("image_url"):
                st.image(row["image_url"], use_container_width=True)
        with c2:
            st.markdown(
                f"<span class='ps-badge' style='background:{color}26;color:{color}'>{emoji} "
                f"{decision}</span> &nbsp;<span class='ps-stars'>{stars(overall)}</span> "
                f"<b>{overall:.1f}/5</b>", unsafe_allow_html=True)
            st.markdown(f"**{row.get('title', '')[:140]}**")
            m = st.columns(4)
            m[0].metric("Price", usd(price, rate))
            m[1].metric("Market", usd(rec.get("market_value"), rate))
            if is_buynow:
                pct = rec.get("margin_pct")
                m[2].metric("Margin", usd(rec.get("spread"), rate),
                            f"{pct}%" if pct is not None else None)
                m[3].metric("Where", row.get("marketplace", "—"))
            else:
                m[2].metric("Max bid", usd(rec.get("max_bid"), rate))
                m[3].metric("Bids", str(row.get("bids", 0)))

            n = rec.get("n_used", 0)
            if row.get("_comps_url") and n:
                st.markdown(
                    f"<span style='color:#9aa0aa'>Market = median of {n} sold Yahoo auctions.</span> "
                    f"<a class='ps-link' href='{row['_comps_url']}' target='_blank'>"
                    f"🔍 verify these comps →</a>", unsafe_allow_html=True)
            elif not n:
                st.caption("No reliable sold comps for this one.")

            render_factors(row, rec, is_buynow)
            if rec.get("caution"):
                st.warning(rec["caution"], icon="⚠️")
            link = row.get("buyee_url") or row.get("yahoo_url")
            if link:
                st.link_button("Open on Buyee →", link)


def scan_watches(kind: str) -> list[dict]:
    s = settings()
    rows: list[dict] = []
    for wc in load_watches():
        types = wc.get("types", "auctions")
        want = (kind == "auctions" and types in ("auctions", "both")) or \
               (kind == "listings" and types in ("listings", "both"))
        if not want:
            continue
        base = {"query": wc["yq"], "require_keywords": wc.get("req", []),
                "exclude_keywords": wc.get("exc", []), "max_results": 40, "sort": "end_soon"}
        try:
            fn = core.run_buynow_watch if kind == "listings" else core.run_watch
            for r in fn(base, s).get("listings", []):
                r["_card"] = wc["name"]
                r["_comps_url"] = comps_url(wc["yq"])
                rows.append(r)
        except Exception as e:  # noqa: BLE001
            st.warning(f"{wc['name']}: {e}")
    rows.sort(key=lambda r: (r.get("rec") or {}).get("deal_score", 0), reverse=True)
    return rows


def watch_filter_box(key: str) -> str:
    names = ["All cards"] + [w["name"] for w in load_watches()]
    return st.selectbox("Filter by card", names, key=key)


# =========================================================================== #
rate = get_fx()
watches = load_watches()

st.markdown("<div class='ps-hero-wrap'><div class='ps-hero'>⚡ PokeSnipe</div>"
            "<div class='ps-sub'>Japanese Pokémon-card deal finder — auctions + buy-now, "
            "priced against real sold comps.</div></div>", unsafe_allow_html=True)
st.write("")

home, t_auc, t_list, t_bids, t_watch = st.tabs(
    ["🏠 Home", "🔨 Auctions", "🏷️ Listings", "💰 My Bids", "📋 Watch list"])

# ---- HOME ----------------------------------------------------------------- #
with home:
    st.metric("⭐ Watch cards", len(watches))
    st.write("")
    q = st.columns([4, 1, 1])
    quick = q[0].text_input("Quick search", placeholder="メガダークライex 114/081",
                            label_visibility="collapsed")
    qkind = q[1].selectbox("Type", ["Auctions", "Buy-now"], label_visibility="collapsed")
    if q[2].button("🔎 Search", use_container_width=True) and quick.strip():
        st.session_state["quick"] = (quick.strip(), qkind)
    if st.session_state.get("quick"):
        qq, qk = st.session_state["quick"]
        watch = {"query": qq, "require_keywords": [], "exclude_keywords": EXC_RAW,
                 "max_results": 40, "sort": "end_soon"}
        with st.spinner("Searching…"):
            res = (core.run_buynow_watch(watch, settings()) if qk == "Buy-now"
                   else core.run_watch(watch, settings()))
        for row in res.get("listings", [])[:6]:
            row["_comps_url"] = comps_url(qq)
            render_listing(row, rate)

    st.divider()
    st.markdown("### 📋 Your watch list")
    wfilter = st.text_input("Filter", placeholder="🔎 filter cards…",
                            label_visibility="collapsed", key="wl_filter")
    shown = [w for w in watches if wfilter.lower() in w["name"].lower()] if wfilter else watches
    if not shown:
        st.caption("No matching cards." if watches else "No cards yet — add some in Watch list.")
    st.markdown("".join(f"<span class='ps-pill'>{esc(w['name'])}</span>" for w in shown),
                unsafe_allow_html=True)

# ---- AUCTIONS (auto-refresh + per-card filter) ---------------------------- #
with t_auc:
    st.markdown("### 🔨 Auctions for your watch list")
    watch_filter_box("auc_filter")

    @st.fragment(run_every=150)
    def auctions_view():
        with st.spinner("🔄 Refreshing auctions…"):
            rows = scan_watches("auctions")
        sel = st.session_state.get("auc_filter", "All cards")
        if sel != "All cards":
            rows = [r for r in rows if r.get("_card") == sel]
        st.caption(f"🔄 Auto-updates every 150s · {len(rows)} live auction(s)")
        if not rows:
            st.info("No live auctions match right now.")
        for row in rows[:30]:
            st.caption(f"📌 {row.get('_card', '')}")
            render_listing(row, rate)

    auctions_view()

# ---- LISTINGS (auto-refresh + per-card filter) ---------------------------- #
with t_list:
    st.markdown("### 🏷️ Buy-now listings for your watch list")
    st.caption("Mercari · PayPay Flea · Rakuma (browser-powered).")
    watch_filter_box("list_filter")

    @st.fragment(run_every=300)
    def listings_view():
        with st.spinner("🔄 Refreshing buy-now…"):
            rows = scan_watches("listings")
        sel = st.session_state.get("list_filter", "All cards")
        if sel != "All cards":
            rows = [r for r in rows if r.get("_card") == sel]
        st.caption(f"🔄 Auto-updates every 300s · {len(rows)} buy-now listing(s)")
        if not rows:
            st.info("No buy-now listings match right now.")
        for row in rows[:30]:
            st.caption(f"📌 {row.get('_card', '')}")
            render_listing(row, rate)

    listings_view()

# ---- MY BIDS -------------------------------------------------------------- #
with t_bids:
    st.markdown("### 💰 My Bids")
    st.info("Coming next — tracks auctions you've bid on and shows whether you're **still "
            "winning** or **outbid**, with a recommended counter-bid.\n\n"
            "First step: connect your Buyee account once by running `connect_account.py`.",
            icon="🛠️")

# ---- WATCH LIST ----------------------------------------------------------- #
with t_watch:
    st.markdown("### Add a card — just type its ID")
    a = st.columns([2, 1, 1])
    num = a[0].text_input("Card ID", placeholder="114/081", label_visibility="collapsed")
    wtype = a[1].selectbox("Track", ["both", "auctions", "listings"], label_visibility="collapsed")
    if a[2].button("🔎 Look up", use_container_width=True) and num.strip():
        with st.spinner("Looking up…"):
            st.session_state["cand"] = cards.identify(num.strip())
            st.session_state["cand_type"] = wtype

    cand = st.session_state.get("cand")
    if cand is not None:
        if not cand:
            st.error("Couldn't find a card with that number. Double-check the ID (e.g. 114/081).")
        for i, c in enumerate(cand):
            with st.container(border=True):
                cc = st.columns([1, 4])
                if c.get("image"):
                    cc[0].image(c["image"], use_container_width=True)
                cc[1].markdown(f"### {c['name']}")
                cc[1].markdown(f"**{c['set_name']}** · {c.get('rarity', '')} · `{c['number']}`"
                               + (f" · TCG ${c['market_usd']:,.0f}" if c.get("market_usd") else ""))
                if cc[1].button("✅ Yes, add this card", key=f"add{i}", type="primary"):
                    card = cards.learn(c["set"], c["number"], jp_query=f"ポケモンカード {c['number']}",
                                       name=c["name"], tcg_query=c["tcg_query"], set_name=c["set_name"])
                    entry = cards.to_watch_entry(card, types=st.session_state.get("cand_type", "both"))
                    w = load_watches()
                    w.append(entry)
                    save_watches(w)
                    st.session_state["cand"] = None
                    st.success(f"✅ Now watching {c['name']}!")
                    st.rerun()

    st.divider()
    st.markdown(f"### Watching {len(watches)} card(s)")
    if not watches:
        st.caption("Nothing yet — look up a card above by its ID.")
    for i, wc in enumerate(watches):
        col = st.columns([6, 1])
        sid = f"{wc.get('set', '').upper()} {wc.get('num', '?')}".strip()
        col[0].markdown(f"**{wc['name']}** · `{sid}` · _{wc.get('types', 'auctions')}_")
        if col[1].button("🗑️", key=f"del{i}"):
            watches.pop(i)
            save_watches(watches)
            st.rerun()
