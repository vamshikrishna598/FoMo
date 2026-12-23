"""Historical volatility and market research calculations."""

from math import sqrt

import numpy as np
import pandas as pd

from derivpricing.analytics.volatility_research import (
    realized_volatility,
    rolling_realized_volatility,
    rolling_volatility_cone,
)


def adjusted_history(frame):
    if "Adj Close" in frame:
        close = pd.to_numeric(frame["Adj Close"], errors="coerce")
    elif "Close" in frame:
        close = pd.to_numeric(frame["Close"], errors="coerce")
    else:
        raise ValueError("Historical frame requires Adj Close or Close.")
    series = close.dropna()
    if len(series) < 2:
        raise ValueError("At least two historical adjusted closes are required.")
    return series


def research_summary(frame, ticker):
    closes = adjusted_history(frame)
    log_returns = np.diff(np.log(closes.to_numpy(float)))
    dates = closes.index[1:]
    returns = pd.Series(log_returns, index=dates)
    windows = (10, 20, 30, 60, 90)
    rolling = {
        window: float(
            rolling_realized_volatility(
                log_returns,
                window,
                annualization=252,
            )[-1]
        )
        if len(returns) >= window
        else None
        for window in windows
    }
    cone = rolling_volatility_cone(
        log_returns, windows=windows, annualization=252
    ).tolist()
    current = rolling[20]
    expected_moves = {}
    for days in (7, 30, 90, 180, 365):
        observations = max(2, min(len(returns), round(days * 252 / 365)))
        vol = float(
            realized_volatility(
                log_returns[-observations:],
                annualization=252,
            )
        )
        spot = float(closes.iloc[-1])
        move = spot * vol * sqrt(days / 365)
        expected_moves[str(days)] = {
            "days": days,
            "volatility": vol,
            "dollars": move,
            "percent": move / spot,
            "lower": spot - move,
            "upper": spot + move,
        }
    rolling_variance = pd.Series(returns).rolling(20).std() * sqrt(252)
    return {
        "ticker": ticker,
        "observations": int(len(closes)),
        "start": str(closes.index[0]),
        "end": str(closes.index[-1]),
        "spot": float(closes.iloc[-1]),
        "prices": [
            {"date": str(index), "close": float(value)}
            for index, value in closes.items()
        ],
        "returns": [
            {"date": str(index), "log_return": float(value)}
            for index, value in returns.items()
        ],
        "realized_volatility": rolling,
        "rolling_20d": [
            {"date": str(index), "volatility": float(value)}
            for index, value in rolling_variance.dropna().items()
        ],
        "volatility_of_volatility": (
            float(rolling_variance.dropna().std())
            if len(rolling_variance.dropna()) > 1
            else None
        ),
        "return_rv_correlation": (
            float(
                pd.DataFrame(
                    {
                        "return": returns,
                        "rv_change": rolling_variance.diff(),
                    }
                ).dropna().corr().iloc[0, 1]
            )
            if len(returns) > 21
            else None
        ),
        "cone": cone,
        "current_20d": current,
        "expected_moves": expected_moves,
    }


def multi_ticker_history(series):
    return [
        {
            "ticker": ticker,
            "date": str(index),
            "close": float(value),
            "rv20": rv,
        }
        for ticker, frame in series.items()
        for index, value, rv in zip(
            frame.index,
            frame["close"],
            frame["rv20"],
        )
    ]
