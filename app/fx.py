"""Live USD->JPY rate from a free, no-key endpoint (so the currency conversion is a
real current number, not a hard-coded assumption)."""
from __future__ import annotations

import httpx

_ENDPOINTS = [
    ("https://open.er-api.com/v6/latest/USD", lambda j: j["rates"]["JPY"]),
    ("https://api.exchangerate.host/latest?base=USD&symbols=JPY", lambda j: j["rates"]["JPY"]),
]


def usd_to_jpy() -> tuple[float, str]:
    """Return (jpy_per_usd, source_url). Raises if all endpoints fail."""
    last = None
    for url, pick in _ENDPOINTS:
        try:
            r = httpx.get(url, timeout=15)
            r.raise_for_status()
            rate = float(pick(r.json()))
            if rate > 0:
                return rate, url
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError(f"could not fetch live FX rate: {last}")


if __name__ == "__main__":
    rate, src = usd_to_jpy()
    print(f"1 USD = {rate} JPY  ({src})")
