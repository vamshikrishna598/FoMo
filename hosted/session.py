"""Lifecycle for the hosted desk's anonymous yfinance client.

Called only from the dedicated market worker. No browser or login cookies.
"""

import logging
from tempfile import TemporaryDirectory
from time import monotonic

import yfinance as yf

log = logging.getLogger(__name__)
_cache = None
_next_reset = 0.0


def initialize():
    global _cache
    _cache = TemporaryDirectory(prefix="fomo-market-")
    yf.set_tz_cache_location(_cache.name)


def renew():
    """Reset the paired session and cache, once per minute across all tickers."""
    global _next_reset
    now = monotonic()
    if now < _next_reset:
        return "cooldown"
    if _cache is None or yf.__version__ != "1.9.0":
        return "unavailable"
    _next_reset = now + 60
    try:
        # yfinance 1.9.0 retains the crumb on a plain session replacement.
        # Its strategy switch alone can also restore an old cookie from disk.
        client = yf.data.YfData()
        with client._cookie_lock:
            if client._logged_in:
                return "unavailable"
            old = client._session
            yf.cache.get_cookie_cache().store("curlCffi", None)
            client._session = yf.data.new_session()
            client._cookie = None
            client._crumb = None
            client._cookie_strategy = "basic"
        old.close()
        return "renewed"
    except Exception as exc:
        log.warning("Anonymous session refresh failed (%s)", type(exc).__name__)
        return "unavailable"


def rejected(trace):
    for events in [trace.get("listing", [])] + [
        c.get("requests", []) for c in trace.get("chains", {}).values()
    ]:
        for event in events:
            if event.get("http") == 401 and event.get("reason") in {
                "invalid_crumb",
                "invalid_cookie",
                "missing_cookie",
                "missing_crumb",
            }:
                return event["reason"]
    return None
