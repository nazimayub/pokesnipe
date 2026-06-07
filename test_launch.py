"""Launch the real window, confirm it loads the UI, then auto-close. Verifies WebView2 init."""
import time, threading, sys
from pathlib import Path
import webview
from main import Api

ok = {"loaded": False}

def driver(window):
    time.sleep(3.5)
    try:
        # confirm the DOM actually rendered our app
        title = window.evaluate_js("document.querySelector('.title')?.textContent")
        watches = window.evaluate_js("typeof window.pywebview!=='undefined' && !!window.pywebview.api")
        ok["loaded"] = (title == "PokeSnipe")
        ok["api_bridge"] = bool(watches)
        print("rendered title:", title, "| api bridge present:", watches)
    except Exception as e:
        print("evaluate_js error:", e)
    finally:
        window.destroy()

index = Path(__file__).resolve().parent / "app" / "ui" / "index.html"
win = webview.create_window("Buyee Bid Finder — launch test", url=str(index),
                            js_api=Api(), width=1100, height=760)
webview.start(driver, win)
print("LAUNCH TEST:", "PASS" if ok.get("loaded") else "FAIL")
sys.exit(0 if ok.get("loaded") else 1)
