"""Frozen estimates published Dec 26. Scenarios only, never confirmed dates."""

from datetime import date

SOURCE = "https://www.simianx.ai/stories/magnificent-7-earnings-dates-results-tracker"
ESTIMATES = {
    "AMZN": "2027-02-04",
    "TSLA": "2027-01-27",
    "MSFT": "2027-01-27",
    "META": "2027-01-27",
    "AAPL": "2027-01-28",
    "NVDA": "2027-02-24",
}


def event_day(symbol, asof):
    """ACT/365 days from close, assuming an after-close announcement."""
    if symbol not in ESTIMATES or asof < date(2026, 12, 28):
        return None
    gap = (date.fromisoformat(ESTIMATES[symbol]) - asof).days
    return gap + 1 / 24 if gap >= 0 else None
