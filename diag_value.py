"""Live accuracy check: for each watch card, show the JP sold-comps median (+ comp count
and confidence), the TCGplayer US value, and the two compared in USD."""
import httpx
from app import core, store, fx, tcg
import monitor

rate, _ = fx.usd_to_jpy()
print(f"FX: 1 USD = ¥{rate:.1f}\n")
cfg = store.load()
mcfg = monitor.get_config()

with httpx.Client(headers=tcg.HEADERS, timeout=20, follow_redirects=True) as tc:
    for w in mcfg["watch"]:
        print(f"=== {w['name']} ===")
        watch = {"query": w["yq"], "require_keywords": w.get("req", []),
                 "exclude_keywords": w.get("exc", []), "max_results": 40, "sort": "end_soon"}
        res = core.run_watch(watch, cfg["settings"])
        st = res.get("stats") or {}
        mv = st.get("market_value")
        n = st.get("n_used", 0)
        conf = st.get("confidence")
        if mv:
            print(f"  JP sold comps: ¥{mv:,} = ${mv/rate:,.0f}  ({n} comps, {conf} confidence)")
        else:
            print(f"  JP sold comps: none ({conf})")
        tv = tcg.market_value(w.get("tq", ""), w.get("num", ""), tc)
        if tv.get("reliable"):
            print(f"  TCGplayer US:  ${tv['price']:,.2f}  (basis={tv.get('basis')}, {tv.get('listings')} listings)")
            if mv:
                diff = (mv/rate - tv["price"]) / tv["price"] * 100
                print(f"  -> JP comps are {diff:+.0f}% vs US TCGplayer")
        else:
            print(f"  TCGplayer US:  no reliable price ({tv.get('error') or tv.get('basis')})")
        print(f"  live active listings: {res['count']}\n")
