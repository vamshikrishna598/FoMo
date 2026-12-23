"""Independent references for Phase 2 equity option validation.

This module deliberately imports neither the production option classes nor
production pricing/model helpers. QuantLib is optional and is used only as a
separate numerical library.
"""

from __future__ import annotations

from math import exp, log, sqrt
from statistics import NormalDist
from typing import Any

_NORMAL = NormalDist()


def _time(days: float) -> float:
    return float(days) / 365.0


def european_bsm(
    spot: float,
    strike: float,
    rate: float,
    volatility: float,
    days: float,
    option_type: str,
    dividend_yield: float = 0.0,
) -> float:
    """Closed-form European BSM value, independently implemented."""
    time = _time(days)
    forward = spot * exp((rate - dividend_yield) * time)
    if time == 0.0 or volatility == 0.0:
        sign = 1.0 if option_type == "call" else -1.0
        return exp(-rate * time) * max(sign * (forward - strike), 0.0)
    width = volatility * sqrt(time)
    d1 = (
        log(spot / strike)
        + (rate - dividend_yield + 0.5 * volatility * volatility) * time
    ) / width
    d2 = d1 - width
    if option_type == "call":
        return (
            spot * exp(-dividend_yield * time) * _NORMAL.cdf(d1)
            - strike * exp(-rate * time) * _NORMAL.cdf(d2)
        )
    if option_type == "put":
        return (
            strike * exp(-rate * time) * _NORMAL.cdf(-d2)
            - spot * exp(-dividend_yield * time) * _NORMAL.cdf(-d1)
        )
    raise ValueError("option_type must be 'call' or 'put'")


def european_iv(
    market_price: float,
    spot: float,
    strike: float,
    rate: float,
    days: float,
    option_type: str,
    dividend_yield: float = 0.0,
) -> float:
    """Bisection-only IV inversion using the independent BSM formula."""
    low, high = 0.0, 1.0
    while european_bsm(
        spot, strike, rate, high, days, option_type, dividend_yield
    ) < market_price:
        high *= 2.0
        if high > 32.0:
            raise ValueError("Market price cannot be bracketed through 3200% vol")
    for _ in range(100):
        middle = (low + high) / 2.0
        price = european_bsm(
            spot, strike, rate, middle, days, option_type, dividend_yield
        )
        if price < market_price:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0


def digital_bsm(
    spot: float,
    strike: float,
    rate: float,
    volatility: float,
    days: float,
    option_type: str,
    payout_type: str = "cash",
    payout: float = 1.0,
    dividend_yield: float = 0.0,
) -> float:
    """Independent closed-form cash/asset digital value."""
    time = _time(days)
    sign = 1.0 if option_type == "call" else -1.0
    forward = spot * exp((rate - dividend_yield) * time)
    if time == 0.0 or volatility == 0.0:
        hit = sign * (forward - strike) > 0.0
        underlying = forward if payout_type == "asset" else 1.0
        return payout * exp(-rate * time) * underlying * hit
    width = volatility * sqrt(time)
    d2 = (
        log(spot / strike)
        + (rate - dividend_yield - 0.5 * volatility * volatility) * time
    ) / width
    if payout_type == "cash":
        return payout * exp(-rate * time) * _NORMAL.cdf(sign * d2)
    if payout_type == "asset":
        return (
            payout
            * spot
            * exp(-dividend_yield * time)
            * _NORMAL.cdf(sign * (d2 + width))
        )
    raise ValueError("payout_type must be 'cash' or 'asset'")


def deterministic_american(
    spot: float,
    strike: float,
    rate: float,
    days: float,
    option_type: str,
    dividend_yield: float = 0.0,
) -> float:
    """Exact zero-vol exercise optimum on one deterministic stock path.

    On an in-the-money segment, the discounted payoff is a sum of two
    exponentials. Its endpoints and, where applicable, stationary point are
    sufficient for the global optimum.
    """
    expiry = _time(days)
    sign = 1.0 if option_type == "call" else -1.0
    candidates = {0.0, expiry}

    if option_type == "call":
        if rate * strike > 0.0 and dividend_yield > 0.0:
            stationary = log(rate * strike / (dividend_yield * spot)) / (
                dividend_yield - rate
            ) if dividend_yield != rate else -1.0
            if 0.0 < stationary < expiry:
                candidates.add(stationary)
    elif option_type == "put":
        if dividend_yield * spot > 0.0 and rate > 0.0:
            stationary = log(rate * strike / (dividend_yield * spot)) / (
                dividend_yield - rate
            ) if dividend_yield != rate else -1.0
            if 0.0 < stationary < expiry:
                candidates.add(stationary)
    else:
        raise ValueError("option_type must be 'call' or 'put'")

    return max(
        exp(-rate * time)
        * max(
            sign
            * (
                spot * exp((rate - dividend_yield) * time)
                - strike
            ),
            0.0,
        )
        for time in candidates
    )


def quantlib_european(
    spot: float,
    strike: float,
    rate: float,
    volatility: float,
    days: int,
    option_type: str,
    dividend_yield: float = 0.0,
) -> float:
    """QuantLib analytic European value with Actual365Fixed conventions."""
    import QuantLib as ql

    today = ql.Date(2, 1, 2025)
    ql.Settings.instance().evaluationDate = today
    maturity = today + int(days)
    day_count = ql.Actual365Fixed()
    calendar = ql.NullCalendar()
    process = _quantlib_process(
        ql, today, calendar, day_count, spot, rate, volatility, dividend_yield
    )
    side = ql.Option.Call if option_type == "call" else ql.Option.Put
    option = ql.VanillaOption(
        ql.PlainVanillaPayoff(side, strike), ql.EuropeanExercise(maturity)
    )
    option.setPricingEngine(ql.AnalyticEuropeanEngine(process))
    return float(option.NPV())


def quantlib_american(
    spot: float,
    strike: float,
    rate: float,
    volatility: float,
    days: int,
    option_type: str,
    dividend_yield: float = 0.0,
    steps: int = 2000,
) -> float:
    """QuantLib CRR American value."""
    import QuantLib as ql

    today = ql.Date(2, 1, 2025)
    ql.Settings.instance().evaluationDate = today
    maturity = today + int(days)
    day_count = ql.Actual365Fixed()
    calendar = ql.NullCalendar()
    process = _quantlib_process(
        ql, today, calendar, day_count, spot, rate, volatility, dividend_yield
    )
    side = ql.Option.Call if option_type == "call" else ql.Option.Put
    option = ql.VanillaOption(
        ql.PlainVanillaPayoff(side, strike),
        ql.AmericanExercise(today, maturity),
    )
    option.setPricingEngine(ql.BinomialVanillaEngine(process, "crr", steps))
    return float(option.NPV())


def quantlib_digital(
    spot: float,
    strike: float,
    rate: float,
    volatility: float,
    days: int,
    option_type: str,
    payout_type: str,
    payout: float = 1.0,
    dividend_yield: float = 0.0,
) -> float:
    """QuantLib analytic European digital value."""
    import QuantLib as ql

    today = ql.Date(2, 1, 2025)
    ql.Settings.instance().evaluationDate = today
    maturity = today + int(days)
    day_count = ql.Actual365Fixed()
    calendar = ql.NullCalendar()
    process = _quantlib_process(
        ql, today, calendar, day_count, spot, rate, volatility, dividend_yield
    )
    side = ql.Option.Call if option_type == "call" else ql.Option.Put
    if payout_type == "asset":
        payoff = ql.AssetOrNothingPayoff(side, strike)
        payout_multiplier = payout
    elif payout_type == "cash":
        payoff = ql.CashOrNothingPayoff(side, strike, payout)
        payout_multiplier = 1.0
    else:
        raise ValueError("payout_type must be 'cash' or 'asset'")
    option = ql.VanillaOption(payoff, ql.EuropeanExercise(maturity))
    try:
        engine = ql.AnalyticDigitalEngine(process)
    except AttributeError:
        # QuantLib's European engine accepts digital TypePayoffs in builds
        # where the dedicated wrapper is not exported.
        engine = ql.AnalyticEuropeanEngine(process)
    option.setPricingEngine(engine)
    return float(payout_multiplier * option.NPV())


def _quantlib_process(
    ql: Any,
    today: Any,
    calendar: Any,
    day_count: Any,
    spot: float,
    rate: float,
    volatility: float,
    dividend_yield: float,
) -> Any:
    return ql.BlackScholesMertonProcess(
        ql.QuoteHandle(ql.SimpleQuote(spot)),
        ql.YieldTermStructureHandle(
            ql.FlatForward(today, dividend_yield, day_count)
        ),
        ql.YieldTermStructureHandle(ql.FlatForward(today, rate, day_count)),
        ql.BlackVolTermStructureHandle(
            ql.BlackConstantVol(today, calendar, volatility, day_count)
        ),
    )
