"""Diagnostic harness: run many real scenarios, surface engine weaknesses."""
import io, sys, time, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
from app import scraper
from app.core import run_watch
from app.store import DEFAULTS

GRADE_RE = re.compile(r"(psa\s?\d{1,2}|bgs\s?\d{1,2}|cgc\s?\d{1,2}|ars\s?\d{1,2}|鑑定|gem\s?mint|psa|bgs)", re.I)
SEALED_RE = re.compile(r"(box|ボックス|未開封|シュリンク|bb|booster|パック|シール)", re.I)

SCEN = [
    {"label": "broad charizard", "watch": {"query": "ポケモンカード リザードン", "max_results": 40, "ends_within_hours": 48}},
    {"label": "raw VMAX SSR (require)", "watch": {"query": "リザードンVMAX SSR 308", "require_keywords": ["308","SSR"], "exclude_keywords": ["PSA","BGS","鑑定"], "max_results": 30, "ends_within_hours": 120}},
    {"label": "graded pikachu", "watch": {"query": "ピカチュウ プロモ psa10", "require_keywords": ["PSA10"], "max_results": 30, "ends_within_hours": 120}},
    {"label": "mew ex sar", "watch": {"query": "ミュウ ex sar", "max_results": 30, "ends_within_hours": 120}},
    {"label": "no-results nonsense", "watch": {"query": "zzzqqq存在しないカードxyz123", "max_results": 20}},
    {"label": "sealed box", "watch": {"query": "ポケモンカード 黒炎の支配者 BOX 未開封", "max_results": 30, "ends_within_hours": 168}},
]

def grade_pct(comps):
    if not comps: return 0
    g = sum(1 for c in comps if GRADE_RE.search(c.title))
    return round(100*g/len(comps))

for sc in SCEN:
    w = {**{"sort":"end_soon"}, **sc["watch"]}
    t0 = time.time()
    try:
        raw_comps = scraper.fetch_comps((w.get("comps_query") or w["query"]))
    except Exception as e:
        raw_comps = []
    res = run_watch(w, DEFAULTS["settings"])
    dt = time.time()-t0
    print("="*72)
    print(f"[{sc['label']}]  query={w['query']!r}  ({dt:.1f}s)")
    if res["error"]:
        print("  ERROR:", res["error"]); continue
    s = res["stats"]
    if s and s["market_value"]:
        print(f"  market=¥{s['market_value']:,} conf={s['confidence']} n={s['n_used']}/{s['n_total']} spread={s['spread_ratio']} range=¥{s['low']:,}-¥{s['high']:,}")
    else:
        print("  comps: NONE usable")
    m = res.get("markets") or {}
    rawm, gm = m.get("raw"), m.get("graded")
    print(f"  cohorts: raw={rawm and ('¥%d/n%d'%(rawm['market_value'],rawm['n_used']))} "
          f"graded={gm and ('¥%d/n%d'%(gm['market_value'],gm['n_used']))} by_grade={ {k:v['market_value'] for k,v in (m.get('by_grade') or {}).items()} }")
    if res.get("comps_error"): print("  comps_error:", res["comps_error"])
    print(f"  raw comps graded%={grade_pct(raw_comps)}  (mixing graded+raw skews market)")
    rows = res["listings"]
    dec = {}; types = {}
    for r in rows:
        dec[r["rec"]["decision"]] = dec.get(r["rec"]["decision"],0)+1
        t = r["rec"]["item_type"]; types[t] = types.get(t,0)+1
    print(f"  active={res['count']} decisions={dec} types={types}")
    tc = (res.get('markets') or {}).get('type_counts')
    print(f"  comp type_counts={tc}")
    print("  top5 by deal_score:")
    for r in rows[:5]:
        cp = r["current_price"]; secs=r["ends_in_seconds"]; rc=r["rec"]
        print(f"     score={rc['deal_score']:>3} {rc['decision']:<5} {rc['item_type']:<9} rel={rc['relevance']:.2f} cur=¥{(cp or 0):,} ends={secs and round(secs/3600)}h bids={r['bids']}  {r['title'][:40]}")
