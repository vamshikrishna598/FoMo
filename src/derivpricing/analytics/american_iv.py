"""Cash-dividend American IV using an escrowed CRR tree and a European control."""

from math import exp, expm1, isfinite, sqrt

import numpy as np
from scipy.optimize import brentq

from derivpricing.models.black_scholes import BlackScholesModel


def adjusted_spot(spot, days, rate, dividends):
    if not all(map(isfinite, (spot, days, rate))) or spot <= 0 or days <= 0:
        raise ValueError("Invalid spot, rate or time")
    for day, cash in dividends:
        if not isfinite(day) or not isfinite(cash) or day <= 0 or cash < 0:
            raise ValueError("Expected future cash dividends")
        if day <= days:
            spot -= cash * exp(-rate * day / 365)
    if spot <= 0:
        raise ValueError("Dividends exceed spot")
    return spot


def american_price(spot, strike, days, rate, side, vol, dividends=(), steps=320):
    """Exercise before each cash drop. Dividend dates measured in days from close."""
    dividends = tuple(dividends)
    s = adjusted_spot(spot, days, rate, dividends)
    if (
        not isfinite(strike)
        or strike <= 0
        or not isfinite(vol)
        or vol <= 0
        or side not in ("call", "put")
        or steps < 2
    ):
        raise ValueError("Invalid contract or grid")
    t = days / 365
    bs = BlackScholesModel(s, strike, rate, vol, t)
    if side == "call" and s == spot and rate >= 0:
        return bs.BSM_call()
    sign = 1 if side == "call" else -1
    euro = bs.BSM_call() if sign == 1 else bs.BSM_put()
    # Align integer ex-days exactly on an integer-day contract.
    if float(days).is_integer() and s != spot:
        steps = int(days) * int(np.ceil(steps / days))
    dt = t / steps
    h = vol * sqrt(dt)
    if abs(rate * dt) >= h:
        raise ValueError("Tree grid too coarse")
    p = expm1(rate * dt + h) / expm1(2 * h)
    discount = exp(-rate * dt)
    times = np.arange(steps + 1) * dt
    cash = np.zeros(steps + 1)
    for day, amount in dividends:
        if day <= days:
            i = int(np.floor(day * steps / days + 1e-9))
            cash[: i + 1] += amount * np.exp(-rate * (day / 365 - times[: i + 1]))
    levels = s * np.exp(np.arange(-steps, steps + 1) * h)
    plain = np.maximum(sign * (levels[::2] - strike), 0.0)
    early = np.maximum(plain, sign * (levels[::2] + cash[-1] - strike))
    for i in range(steps - 1, -1, -1):
        plain = discount * ((1 - p) * plain[:-1] + p * plain[1:])
        hold = discount * ((1 - p) * early[:-1] + p * early[1:])
        early = np.maximum(hold, sign * (levels[steps - i : steps + i + 1 : 2] + cash[i] - strike))
    return max(sign * (spot - strike), float(euro + early[0] - plain[0]))


def american_iv(spot, strike, days, rate, side, premium, dividends=()):
    dividends = tuple(dividends)
    if not isfinite(premium) or premium <= max(0, (1 if side == "call" else -1) * (spot - strike)):
        raise ValueError("No positive time value")

    def residual(v):
        return american_price(spot, strike, days, rate, side, v, dividends) - premium

    return brentq(residual, max(0.005, 1.01 * abs(rate) * sqrt(days / 365 / 320)), 4, xtol=1e-8)
