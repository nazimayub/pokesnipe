"""Full-stack UI integration test: launch the window, run a live search through the
real front-end, then inspect the rendered DOM. Exercises JS + bridge + engine together."""
import io, sys, time, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
from pathlib import Path
import webview
from main import Api

result = {"ok": False, "info": None, "error": None}


def driver(window):
    try:
        # 1. wait for the app shell to render
        for _ in range(25):
            if window.evaluate_js("document.querySelector('.title')?.textContent") == "PokeSnipe":
                break
            time.sleep(0.3)

        # 2. drive a real quick search through the actual UI controls
        window.evaluate_js(
            "document.getElementById('quickQuery').value='リザードンVMAX SSR 308';"
            "document.getElementById('btnQuick').click();"
        )

        # 3. poll for rendered cards (live scrape ~3-6s)
        cards = 0
        for _ in range(40):
            time.sleep(0.5)
            cards = window.evaluate_js("document.querySelectorAll('#results .card').length") or 0
            if cards:
                break

        # 4. inspect the rendered DOM
        info = window.evaluate_js("""(function(){
          var cards=[].slice.call(document.querySelectorAll('#results .card'));
          var f=cards[0]||null;
          return {
            cards: cards.length,
            compsBar: (document.getElementById('compsBar').innerText||'').replace(/\\s+/g,' ').slice(0,140),
            firstTitle: f? (f.querySelector('.card-title').innerText||'').slice(0,40):null,
            firstBadge: f? f.querySelector('.badge').textContent:null,
            firstMaxBid: f? f.querySelector('.maxbid').textContent:null,
            firstHasRelevance: f? !!f.querySelector("[class*='rel-']"):false,
            decisions: cards.map(function(c){return c.querySelector('.badge').textContent;}),
            typeFilterOptions: document.getElementById('typeFilter').options.length,
            hideWeakExists: !!document.getElementById('hideWeak')
          };
        })()""")
        result["info"] = info
        result["ok"] = bool(info and info.get("cards", 0) > 0 and info.get("firstMaxBid"))

        # 5. exercise a client-side filter (type=single) and confirm it still renders
        window.evaluate_js("var t=document.getElementById('typeFilter'); t.value='single';"
                           "t.dispatchEvent(new Event('change'));")
        time.sleep(0.5)
        result["after_filter_cards"] = window.evaluate_js("document.querySelectorAll('#results .card').length")
    except Exception as e:  # noqa: BLE001
        result["error"] = f"{type(e).__name__}: {e}"
    finally:
        window.destroy()


index = Path(__file__).resolve().parent / "app" / "ui" / "index.html"
win = webview.create_window("UI test", url=str(index), js_api=Api(), width=1200, height=820)
webview.start(driver, win)

print("UI INTEGRATION TEST")
print(json.dumps(result, ensure_ascii=False, indent=2))
print("RESULT:", "PASS" if result["ok"] else "FAIL")
sys.exit(0 if result["ok"] else 1)
