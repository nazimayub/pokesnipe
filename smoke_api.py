"""Headless test of the js_api bridge (no GUI): exercises every method the UI calls."""
import io, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
from main import Api

api = Api()
cfg = api.get_config()
print("get_config OK -> watches:", len(cfg["watches"]),
      "| target_factor:", cfg["settings"]["rec"]["target_factor"])

w = api.add_watch({
    "name": "TEST Charizard VMAX SSR",
    "query": "リザードンVMAX SSR 308",
    "require_keywords": ["308", "SSR"],
    "exclude_keywords": ["PSA", "BGS", "鑑定"],
    "ends_within_hours": 96,
    "max_results": 20,
})
print("add_watch OK -> id:", w["id"])

api.update_settings({"fees": {"jpy_per_usd": 155, "intl_shipping_jpy": 1500}})
print("update_settings OK")

res = api.run_watch(w["id"])
s = res["stats"]
print(f"run_watch OK -> error={res['error']} count={res['count']} "
      f"market={s and s['market_value']} conf={s and s['confidence']}")
if res["listings"]:
    r0 = res["listings"][0]
    print("  sample card:", r0["rec"]["decision"], "max_bid", r0["rec"]["max_bid"],
          "all_in", r0["rec"]["all_in"]["total_jpy"],
          "usd", r0["rec"]["all_in"].get("total_usd"))
    print("  buyee:", r0["buyee_url"])

print("delete_watch OK ->", api.delete_watch(w["id"]))
print("\nALL API METHODS OK")
