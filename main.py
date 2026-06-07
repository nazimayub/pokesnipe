"""Buyee Bid Finder — desktop app entry point.

Launches a native window (Edge WebView2) with an HTML/JS UI bridged to the
Python scraping + recommendation engine via pywebview's js_api.

Run:  .venv\\Scripts\\python.exe main.py
"""
from __future__ import annotations

import sys
import threading
import webbrowser
from pathlib import Path

import webview

from app import core, store

UI_DIR = Path(__file__).resolve().parent / "app" / "ui"


class Api:
    """Methods here are callable from JS as window.pywebview.api.<name>(...)."""

    def __init__(self):
        self._lock = threading.Lock()
        self.cfg = store.load()

    # --- config / watches ------------------------------------------------- #
    def get_config(self):
        with self._lock:
            self.cfg = store.load()
            return self.cfg

    def add_watch(self, watch):
        with self._lock:
            return store.add_watch(self.cfg, watch or {})

    def update_watch(self, watch_id, patch):
        with self._lock:
            return store.update_watch(self.cfg, watch_id, patch or {})

    def delete_watch(self, watch_id):
        with self._lock:
            return store.delete_watch(self.cfg, watch_id)

    def update_settings(self, patch):
        with self._lock:
            return store.update_settings(self.cfg, patch or {})

    # --- runs ------------------------------------------------------------- #
    def run_watch(self, watch_id):
        cfg = store.load()
        watch = next((w for w in cfg["watches"] if w["id"] == watch_id), None)
        if not watch:
            return {"error": "watch not found", "listings": [], "stats": None}
        return core.run_watch(watch, cfg["settings"])

    def run_all(self):
        cfg = store.load()
        return core.run_watches(cfg["watches"], cfg["settings"])

    def run_adhoc(self, watch):
        """Run a search without saving it (the quick-search box)."""
        cfg = store.load()
        return core.run_watch(watch or {}, cfg["settings"])

    def get_history(self, watch_id):
        return store.get_history(watch_id)

    # --- hand-off --------------------------------------------------------- #
    def open_url(self, url):
        if isinstance(url, str) and url.startswith("http"):
            webbrowser.open(url)
            return True
        return False


def main():
    api = Api()
    index = UI_DIR / "index.html"
    if not index.exists():
        print("UI not found at", index, file=sys.stderr)
        sys.exit(1)
    webview.create_window(
        "PokeSnipe — Pokémon auction sniper",
        url=str(index),
        js_api=api,
        width=1280,
        height=860,
        min_size=(940, 640),
        background_color="#0f1115",
    )
    webview.start()


if __name__ == "__main__":
    main()
