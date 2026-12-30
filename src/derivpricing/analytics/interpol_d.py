from datetime import date, timedelta
from math import isfinite, log1p

import numpy as np

try:
    import yfinance as yf
except ModuleNotFoundError:
    yf = None  # Optional desktop source, unused by the hosted desk.

from derivpricing.marketdata.quotes import YahooFinanceQuotes


@staticmethod
def interpor_d(ticker: str, time: int) -> float:
    if time <= 0:
        raise ValueError("time must be positive, in calendar days.")

    prices = yf.Ticker(ticker).history(period="5d", auto_adjust=False)
    closes = prices["Close"].dropna()
    if closes.empty:
        raise ValueError(f"No stock price available for {ticker}.")

    spot = float(closes.iloc[-1])
    as_of = closes.index[-1].date()
    expiry = as_of + timedelta(days=time)

    # Keep dividends going ex after the quote date and through expiry.
    calendar = YahooFinanceQuotes.get_dividend_calendar(ticker)
    cashflows = {}
    for date_str, amount in calendar.items():
        ex_date = date.fromisoformat(date_str)
        if as_of < ex_date <= expiry:
            if amount is None or not isfinite(amount):
                raise ValueError(f"Missing dividend amount for {ticker} on {ex_date}.")
            cashflows[ex_date] = amount

    if not cashflows:
        return 0.0

    from derivpricing.marketdata.rates import fetch_treasury_yield_curve

    curve_frame = fetch_treasury_yield_curve(lookback_days=30)
    latest = curve_frame.iloc[-1]
    points = []
    units = {"mo": 365 / 12, "month": 365 / 12, "yr": 365, "year": 365}
    for tenor, rate in latest.items():
        parts = str(tenor).strip().lower().split()
        if len(parts) == 2:
            try:
                tenor_days = float(parts[0]) * units.get(parts[1].rstrip("s"), 365)
                points.append((tenor_days, float(rate)))
            except (TypeError, ValueError):
                continue

    if not points:
        raise ValueError("No valid Treasury curve points are available")

    points.sort()
    tenor_days = np.asarray([point[0] for point in points], dtype=float)
    curve_rates = np.asarray([point[1] for point in points], dtype=float)
    pv_dividends = sum(
        amount * np.exp(
            -float(np.interp((ex_date - as_of).days, tenor_days, curve_rates))
            * (ex_date - as_of).days / 365
        )
        for ex_date, amount in cashflows.items()
    )

    if not 0 <= pv_dividends < spot:
        raise ValueError("Dividend PV must be nonnegative and below spot.")

    return -log1p(-pv_dividends / spot) / (time / 365)