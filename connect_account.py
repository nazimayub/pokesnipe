"""One-time: connect your Buyee account so PokeSnipe can read your live bids.

Opens a real browser window. Log into Buyee normally (and solve any verification),
then just CLOSE the window. Your session is saved to data/buyee_profile/ — a
persistent browser profile that PokeSnipe reuses headlessly afterwards. PokeSnipe
never sees or stores your password; only the resulting browser session is kept.

Run it in your own terminal so you can use the window:
    .venv\\Scripts\\python.exe connect_account.py
(or from Claude Code:  ! .venv\\Scripts\\python.exe connect_account.py )
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

# Windows consoles (cp1252/cp932) choke on the → / ✅ characters below; force UTF-8.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

PROFILE = Path(__file__).resolve().parent / "data" / "buyee_profile"
LOGIN_URL = "https://buyee.jp/signup/login"


def main() -> None:
    PROFILE.mkdir(parents=True, exist_ok=True)
    print("Opening a browser window…")
    print("→ Log into your Buyee account (complete any email/2FA check),")
    print("→ then simply CLOSE the browser window. Your session will be saved.\n")
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            str(PROFILE),
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
            locale="ja-JP",
            viewport={"width": 1280, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:  # noqa: BLE001
            print(f"(could not open the login page directly: {e}\n"
                  " navigate to buyee.jp and sign in manually — that's fine.)")
        print("Waiting… close the browser window once you're logged in.")
        # Persistent context writes cookies to PROFILE as you browse; we just wait
        # until you close the window (which disconnects the browser).
        while True:
            try:
                if not ctx.pages:
                    break
                time.sleep(1)
            except Exception:  # noqa: BLE001 - browser closed
                break
        try:
            ctx.close()
        except Exception:  # noqa: BLE001
            pass
    print(f"\n✅ Saved your Buyee session to {PROFILE}")
    print("Tell PokeSnipe you're connected and I'll pull your live bids.")


if __name__ == "__main__":
    main()
