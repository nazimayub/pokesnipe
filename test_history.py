"""Verify price-history records across runs and get_history returns a usable series."""
import io, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
from main import Api

api = Api()
w = api.add_watch({"name": "HIST TEST", "query": "リザードンVMAX SSR 308",
                   "require_keywords": ["308", "SSR"], "include_types": ["single"],
                   "max_results": 15})
for i in range(2):
    r = api.run_watch(w["id"])
    print(f"run {i+1}: count={r['count']} raw_market={(r['markets'].get('raw') or {}).get('market_value')}")
hist = api.get_history(w["id"])
print("history points:", len(hist))
for h in hist:
    print("  ", h["ts"], "raw=", h["raw"], "market=", h["market"], "active=", h["active"], "conf=", h["confidence"])
assert len(hist) >= 2, "expected >=2 history points"
api.delete_watch(w["id"])
print("history after delete:", len(api.get_history(w["id"])))
print("\nHISTORY OK")
