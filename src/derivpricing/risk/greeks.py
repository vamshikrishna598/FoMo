"""Finite-difference and full-revaluation portfolio sensitivities."""

from __future__ import annotations

from math import isfinite
from typing import Any, Callable, Mapping

import numpy as np

from derivpricing.portfolio import FrozenMarketContext, PortfolioEngine

from ._common import RiskTarget, as_engine, target_tickers
from .scenarios import MarketScenario, bump_and_revalue, scenario_value


def finite_difference(
    function: Callable[[float], float],
    point: float = 0.0,
    h: float | None = None,
    *,
    step: float | None = None,
    order: int = 1,
    scheme: str = "central",
) -> float:
    """Differentiate a scalar function with stable central stencils.

    ``h`` and ``step`` are equivalent aliases. For one-sided first and second
    derivatives, ``scheme='forward'`` and ``scheme='backward'`` are supported.
    """
    value = float(point)
    if h is None and step is None:
        width = max(1e-5, abs(value) * 1e-4)
    elif h is not None and step is not None:
        raise ValueError("provide either h or step, not both")
    else:
        width = float(step if h is None else h)
    if not isfinite(width) or width <= 0:
        raise ValueError("step must be finite and positive")
    if order not in (1, 2, 3, 4):
        raise ValueError("order must be between one and four")
    mode = str(scheme).lower()

    if mode == "central":
        if order == 1:
            coefficients = [(-2, 1), (-1, -8), (1, 8), (2, -1)]
            denominator = 12.0 * width
        elif order == 2:
            coefficients = [(-2, -1), (-1, 16), (0, -30), (1, 16), (2, -1)]
            denominator = 12.0 * width**2
        elif order == 3:
            coefficients = [(-2, -1), (-1, 2), (1, -2), (2, 1)]
            denominator = 2.0 * width**3
        else:
            coefficients = [(-2, 1), (-1, -4), (0, 6), (1, -4), (2, 1)]
            denominator = width**4
    elif mode in ("forward", "backward"):
        sign = 1.0 if mode == "forward" else -1.0
        samples = [float(function(value + sign * index * width)) for index in range(5)]
        offsets = np.arange(5) * sign * width
        coefficients = np.polynomial.polynomial.polyfit(offsets, samples, 4)
        derivative = np.polynomial.polynomial.polyder(coefficients, m=order)
        return float(np.polynomial.polynomial.polyval(0.0, derivative))
    else:
        raise ValueError("scheme must be 'central', 'forward', or 'backward'")

    result = sum(coefficient * float(function(value + offset * width))
                 for offset, coefficient in coefficients)
    return float(result / denominator)


finite_difference_derivative = finite_difference


def mixed_derivative(
    function: Callable[[float, float], float],
    x: float,
    y: float,
    hx: float,
    hy: float | None = None,
) -> float:
    """Central mixed second derivative of a scalar bivariate function."""
    width_y = float(hx if hy is None else hy)
    if hx <= 0 or width_y <= 0:
        raise ValueError("steps must be positive")
    return float(
        (
            function(x + hx, y + width_y)
            - function(x + hx, y - width_y)
            - function(x - hx, y + width_y)
            + function(x - hx, y - width_y)
        )
        / (4.0 * hx * width_y)
    )


def portfolio_greeks(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
    *,
    spot_step: float = 1e-3,
    vol_step: float = 1e-4,
    rate_step: float = 1e-4,
    dividend_step: float = 1e-4,
    relative_spot: bool = True,
    higher_order: bool = True,
    tickers: tuple[str, ...] | None = None,
) -> dict[str, dict[str, float] | float]:
    """Compute portfolio sensitivities by independent full revaluation."""
    base_engine = as_engine(engine)
    names = tuple(tickers) if tickers is not None else target_tickers(target, base_engine)

    def bump(factor: str, amount: float, ticker: str, relative: bool = False) -> float:
        return bump_and_revalue(
            target, base_engine, factor, amount, ticker=ticker, relative=relative
        )

    result: dict[str, dict[str, float] | float] = {}
    for greek in ("delta", "gamma", "vega", "rho", "dividend_delta"):
        result[greek] = {}
    if higher_order:
        result["speed"] = {}
        result["vomma"] = {}
        result["vanna"] = {}

    base = float(base_engine.value(target))
    for ticker in names:
        market = base_engine.context.market(ticker)
        ds = float(spot_step)
        if relative_spot:
            ds = float(spot_step)
        elif abs(ds) < 1e-12:
            ds = max(float(market.spot) * 1e-4, 1e-6)
        spot_up = bump("spot", ds, ticker, relative_spot)
        spot_down = bump("spot", -ds, ticker, relative_spot)
        vol_up = bump("vol", vol_step, ticker)
        vol_down = bump("vol", -vol_step, ticker)

        delta_scale = float(market.spot) if relative_spot else 1.0
        result["delta"][ticker] = (spot_up - spot_down) / (2.0 * ds * delta_scale)
        if not relative_spot:
            result["delta"][ticker] = (spot_up - spot_down) / (2.0 * ds)
        result["gamma"][ticker] = (
            (spot_up - 2.0 * base + spot_down)
            / ((ds * delta_scale) ** 2)
        )
        result["vega"][ticker] = (vol_up - vol_down) / (2.0 * vol_step)
        result["rho"][ticker] = (
            bump("rate", rate_step, ticker)
            - bump("rate", -rate_step, ticker)
        ) / (2.0 * rate_step)
        dividend = float(base_engine.context.market(ticker).get_dividend_yield(365))
        if dividend >= dividend_step:
            result["dividend_delta"][ticker] = (
                bump("dividend_yield", dividend_step, ticker)
                - bump("dividend_yield", -dividend_step, ticker)
            ) / (2.0 * dividend_step)
        else:
            result["dividend_delta"][ticker] = (
                bump("dividend_yield", dividend_step, ticker) - base
            ) / dividend_step

        if higher_order:
            result["vomma"][ticker] = (
                vol_up - 2.0 * base + vol_down
            ) / vol_step**2
            spot_up2 = bump("spot", 2.0 * ds, ticker, relative_spot)
            spot_down2 = bump("spot", -2.0 * ds, ticker, relative_spot)
            xstep = ds * delta_scale
            result["speed"][ticker] = (
                spot_up2 - 2.0 * spot_up + 2.0 * spot_down - spot_down2
            ) / (2.0 * xstep**3)

            combined = MarketScenario(
                name="spot-vol-up",
                spot={ticker: ds},
                vol={ticker: vol_step},
                relative={"spot": relative_spot, "vol": False},
            )
            combined_up_down = MarketScenario(
                name="spot-up-vol-down",
                spot={ticker: ds},
                vol={ticker: -vol_step},
                relative={"spot": relative_spot, "vol": False},
            )
            combined_down_up = MarketScenario(
                name="spot-down-vol-up",
                spot={ticker: -ds},
                vol={ticker: vol_step},
                relative={"spot": relative_spot, "vol": False},
            )
            combined_down_down = MarketScenario(
                name="spot-down-vol-down",
                spot={ticker: -ds},
                vol={ticker: -vol_step},
                relative={"spot": relative_spot, "vol": False},
            )
            result["vanna"][ticker] = (
                scenario_value(target, base_engine, combined)
                - scenario_value(target, base_engine, combined_up_down)
                - scenario_value(target, base_engine, combined_down_up)
                + scenario_value(target, base_engine, combined_down_down)
            ) / (4.0 * xstep * vol_step)
    if len(names) == 1:
        only = names[0]
        return {
            greek: values[only] if isinstance(values, Mapping) else values
            for greek, values in result.items()
        }
    return result


compute_portfolio_greeks = portfolio_greeks
portfolio_sensitivities = portfolio_greeks


__all__ = [
    "compute_portfolio_greeks",
    "finite_difference",
    "finite_difference_derivative",
    "mixed_derivative",
    "portfolio_greeks",
    "portfolio_sensitivities",
]
