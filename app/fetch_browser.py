"""Headless-Chromium fetcher for Buyee buy-now pages.

Buyee serves an anti-bot interstitial (HTTP 202, ~2KB, JS challenge) to plain
HTTP clients, so the fixed-price marketplaces (Mercari / PayPay Flea / Rakuma)
can only be read through a real browser that runs the challenge JS. Yahoo
Auctions does NOT need this — app/scraper.py reads it with plain httpx.

Threading: Playwright's *sync* objects are bound to the thread that created them,
but the bot drives scrapes via asyncio.to_thread (a pool of different threads).
So ALL Playwright work is funnelled onto one dedicated worker thread via a
single-slot executor; callers submit and block for the result. This keeps a
reusable Chromium safe to share across concurrent scans and slash commands.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# One dedicated thread for every Playwright call (created lazily on first use).
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pw")
_pw = None        # the sync_playwright() driver
_browser = None   # the launched Chromium instance (reused across calls)


def _get_browser(headless: bool):
    global _pw, _browser
    if _browser is not None:
        return _browser
    from playwright.sync_api import sync_playwright
    _pw = sync_playwright().start()
    _browser = _pw.chromium.launch(
        headless=headless,
        args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
    )
    return _browser


def _do_fetch(url: str, headless: bool, wait_selector: str | None,
              timeout_ms: int, settle_ms: int) -> str | None:
    try:
        browser = _get_browser(headless)
        ctx = browser.new_context(
            user_agent=_UA, locale="ja-JP",
            viewport={"width": 1366, "height": 900},
            extra_http_headers={"Accept-Language": "ja,en-US;q=0.9"},
        )
        try:
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=settle_ms)
            except Exception:  # noqa: BLE001 - networkidle is best-effort
                pass
            if wait_selector:
                try:
                    page.wait_for_selector(wait_selector, timeout=settle_ms)
                except Exception:  # noqa: BLE001 - no results is a valid outcome
                    pass
            return page.content()
        finally:
            ctx.close()
    except Exception as e:  # noqa: BLE001
        print(f"  [browser] error: {e}")
        return None


def fetch(url: str, *, headless: bool = True, wait_selector: str | None = "a[href*='/item/']",
          timeout_ms: int = 45000, settle_ms: int = 8000) -> str | None:
    """Return fully-rendered HTML for `url` (or None). Safe to call from any thread."""
    return _executor.submit(_do_fetch, url, headless, wait_selector, timeout_ms, settle_ms).result()


def _do_shutdown() -> None:
    global _pw, _browser
    if _browser is not None:
        try:
            _browser.close()
        except Exception:  # noqa: BLE001
            pass
        _browser = None
    if _pw is not None:
        try:
            _pw.stop()
        except Exception:  # noqa: BLE001
            pass
        _pw = None


def shutdown() -> None:
    """Close Chromium and stop the Playwright driver (on the worker thread)."""
    try:
        _executor.submit(_do_shutdown).result(timeout=30)
    except Exception:  # noqa: BLE001
        pass
