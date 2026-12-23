"""Independent Brent/Black-Scholes-Merton implied-volatility validation."""

from __future__ import annotations

from math import exp, log, sqrt

import numpy as np
from scipy.optimize import brentq
from scipy.special import ndtr

from ..schema import BenchmarkStrength, TestCategory, ValidationResult, timed_validation


def independent_bsm_price(
    spot: float,
    strike: float,
    time: float,
    volatility: float,
    rate: float,
    dividend_yield: float = 0.0,
    option_type: str = "call",
) -> float:
    """Price a European option from an independent closed-form implementation."""
    values = (spot, strike, time, volatility, rate, dividend_yield)
    if not np.isfinite(values).all() or min(spot, strike) <= 0 or min(time, volatility) < 0:
        raise ValueError("BSM inputs must be finite, with positive spot/strike")
    sign = 1.0 if option_type == "call" else -1.0
    if option_type not in {"call", "put"}:
        raise ValueError("option_type must be 'call' or 'put'")
    discounted_forward = spot * exp((rate - dividend_yield) * time)
    if time == 0.0 or volatility == 0.0:
        return exp(-rate * time) * max(sign * (discounted_forward - strike), 0.0)
    width = volatility * sqrt(time)
    d1 = (log(spot / strike) + (rate - dividend_yield + 0.5 * volatility**2) * time) / width
    d2 = d1 - width
    return float(
        sign
        * (
            spot * exp(-dividend_yield * time) * ndtr(sign * d1)
            - strike * exp(-rate * time) * ndtr(sign * d2)
        )
    )


def brent_implied_volatility(
    spot: float,
    strike: float,
    time: float,
    market_price: float,
    rate: float,
    dividend_yield: float = 0.0,
    option_type: str = "call",
    *,
    upper: float = 8.0,
    price_tolerance: float = 1e-10,
) -> float:
    """Invert BSM with Brent, requiring a no-arbitrage price and residual."""
    bounds = (
        independent_bsm_price(spot, strike, time, 0.0, rate, dividend_yield, option_type),
        independent_bsm_price(spot, strike, time, upper, rate, dividend_yield, option_type),
    )
    if not bounds[0] < market_price < bounds[1]:
        raise ValueError("market_price is not inside the positive-IV BSM bounds")

    def residual(volatility: float) -> float:
        return independent_bsm_price(
            spot, strike, time, volatility, rate, dividend_yield, option_type
        ) - market_price

    volatility = float(
        brentq(residual, 0.0, upper, xtol=1e-12, rtol=4 * np.finfo(float).eps)
    )
    if abs(residual(volatility)) > price_tolerance:
        raise ArithmeticError("Brent IV inversion did not meet the price residual")
    return volatility


def validate_implied_volatility(
    spot: float,
    strike: float,
    time: float,
    market_price: float,
    *,
    rate: float,
    dividend_yield: float = 0.0,
    option_type: str = "call",
    volatility_tolerance: float = 2e-7,
    price_tolerance: float = 1e-8,
) -> ValidationResult:
    """Compare production IV to an independent Brent/BSM inversion."""
    from derivpricing.analytics.implied_vol import volEngine

    with timed_validation() as timer:
        reference = brent_implied_volatility(
            spot,
            strike,
            time,
            market_price,
            rate,
            dividend_yield,
            option_type,
            price_tolerance=price_tolerance,
        )
        production = volEngine.implied_volatility(
            spot, strike, time, option_type, market_price, rate, dividend_yield
        )
        residual = (
            abs(
                independent_bsm_price(
                    spot,
                    strike,
                    time,
                    float(production),
                    rate,
                    dividend_yield,
                    option_type,
                )
                - market_price
            )
            if production is not None
            else None
        )
    if production is None or residual is None:
        status = "UNAVAILABLE"
    elif residual > price_tolerance:
        status = "FAIL"
    else:
        status = "PASS" if abs(float(production) - reference) <= volatility_tolerance else "FAIL"
    return ValidationResult.from_values(
        instrument="european_option",
        model="black_scholes_merton",
        pricing_engine="volEngine.implied_volatility",
        test_category=TestCategory.CONVERGENCE,
        benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
        reference_methodology="independent BSM + scipy.optimize.brentq",
        production_result=production,
        reference_result=reference,
        absolute_tolerance=volatility_tolerance,
        input_parameters={
            "spot": spot,
            "strike": strike,
            "time": time,
            "market_price": market_price,
            "rate": rate,
            "dividend_yield": dividend_yield,
            "option_type": option_type,
        },
        numerical_resolution={"price_residual": residual, "price_tolerance": price_tolerance},
        runtime_ms=timer.elapsed_ms,
        status=status,
        explanation=(
            "Production IV agrees with independent Brent inversion and reprices "
            f"within {price_tolerance:g}."
            if status == "PASS"
            else "Production IV failed the independent volatility or price-residual check."
        ),
    )
