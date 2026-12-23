"""Independent European local-volatility PDE benchmark.

This module deliberately lives in the validation package.  It is not used by
production pricing and therefore does not introduce a second production
local-vol feature.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import exp, log
from typing import Callable

import numpy as np
from scipy.integrate import quad
from scipy.linalg import solve_banded

NumberOrCurve = float | Callable[[float], float]
LocalVol = Callable[[float, float], float]


@dataclass(frozen=True)
class LocalVolPDEResult:
    price: float
    spot_grid: np.ndarray
    final_values: np.ndarray
    diagnostics: dict[str, float | int | str | bool]


def _curve_value(curve: NumberOrCurve, time: float) -> float:
    value = float(curve(time)) if callable(curve) else float(curve)
    if not np.isfinite(value):
        raise ValueError("Rate and dividend curves must be finite.")
    return value


def _integral(curve: NumberOrCurve, start: float, end: float) -> float:
    if end <= start:
        return 0.0
    if callable(curve):
        return float(
            quad(
                lambda time: _curve_value(curve, float(time)),
                start,
                end,
                epsabs=1e-11,
                epsrel=1e-11,
            )[0]
        )
    return float(curve) * (end - start)


def _operator(vol: np.ndarray, rate: float, dividend: float, dx: float):
    diffusion = 0.5 * vol * vol / (dx * dx)
    drift = (rate - dividend - 0.5 * vol * vol) / (2.0 * dx)
    lower = diffusion - drift
    diagonal = -2.0 * diffusion - rate
    upper = diffusion + drift
    return lower[1:-1], diagonal[1:-1], upper[1:-1]


def european_local_vol_pde(
    spot: float,
    strike: float,
    time: float,
    option_type: str,
    rate: NumberOrCurve,
    dividend: NumberOrCurve,
    local_volatility: LocalVol,
    *,
    space_steps: int = 801,
    time_steps: int = 400,
    domain_width: float = 4.0,
    scheme: str = "rannacher",
    vol_is_variance: bool = False,
) -> LocalVolPDEResult:
    """Price a European option with a log-spot finite-difference benchmark.

    ``local_volatility(t, S)`` receives physical time from valuation (zero)
    to expiry (``time``). Values are used as returned: invalid or nonpositive
    local volatility raises rather than being clipped.
    """
    if option_type not in {"call", "put"}:
        raise ValueError("option_type must be 'call' or 'put'.")
    if not all(np.isfinite(value) for value in (spot, strike, time, domain_width)):
        raise ValueError("Spot, strike, time and domain width must be finite.")
    if min(spot, strike, domain_width) <= 0 or time < 0:
        raise ValueError("Require positive spot, strike and width and nonnegative time.")
    if space_steps < 8 or space_steps % 2 == 0:
        raise ValueError("space_steps must be odd and at least 8.")
    if time_steps < 2:
        raise ValueError("time_steps must be at least 2.")
    if scheme not in {"cn", "rannacher"}:
        raise ValueError("scheme must be 'cn' or 'rannacher'.")

    if time == 0:
        values = np.asarray([max(spot - strike, 0.0) if option_type == "call"
                             else max(strike - spot, 0.0)])
        return LocalVolPDEResult(
            float(values[0]),
            values,
            values,
            {"scheme": scheme, "domain_width": domain_width, "time_steps": 0,
             "spot_inside_domain": True},
        )

    target = log(spot)
    x = np.linspace(target - domain_width, target + domain_width, space_steps)
    spots = np.exp(x)
    dx = float(x[1] - x[0])
    values = np.maximum(spots - strike, 0.0) if option_type == "call" else np.maximum(
        strike - spots, 0.0
    )
    dt = time / time_steps

    def boundary(elapsed: float) -> tuple[float, float]:
        physical_start = time - elapsed
        integrated_r = _integral(rate, physical_start, time)
        integrated_q = _integral(dividend, physical_start, time)
        discounted_strike = strike * exp(-integrated_r)
        if option_type == "call":
            return 0.0, spots[-1] * exp(-integrated_q) - discounted_strike
        return discounted_strike - spots[0] * exp(-integrated_q), 0.0

    def advance(u: np.ndarray, elapsed: float, step: float, theta: float) -> np.ndarray:
        remaining_midpoint = elapsed + 0.5 * step
        midpoint = time - remaining_midpoint
        rate_value = _curve_value(rate, midpoint)
        dividend_value = _curve_value(dividend, midpoint)
        raw_vol = np.asarray(
            [local_volatility(midpoint, float(value)) for value in spots], dtype=float
        )
        if not np.isfinite(raw_vol).all() or np.any(raw_vol <= 0):
            raise ValueError(
                "Local volatility must be finite and strictly positive throughout "
                "the requested domain; values are never clipped."
            )
        vol = np.sqrt(raw_vol) if vol_is_variance else raw_vol
        lower, diagonal, upper = _operator(vol, rate_value, dividend_value, dx)

        new_elapsed = elapsed + step
        old_left, old_right = boundary(elapsed)
        new_left, new_right = boundary(new_elapsed)
        u = u.copy()
        u[0], u[-1] = old_left, old_right
        rhs = (
            u[1:-1]
            + (1.0 - theta)
            * step
            * (
                lower * u[:-2] + diagonal * u[1:-1] + upper * u[2:]
            )
        )
        matrix = np.zeros((3, space_steps - 2))
        matrix[0, 1:] = -theta * step * upper[:-1]
        matrix[1, :] = 1.0 - theta * step * diagonal
        matrix[2, :-1] = -theta * step * lower[1:]
        rhs[0] += theta * step * lower[0] * new_left
        rhs[-1] += theta * step * upper[-1] * new_right
        result = np.empty_like(u)
        result[0], result[-1] = new_left, new_right
        result[1:-1] = solve_banded((1, 1), matrix, rhs)
        if not np.isfinite(result).all():
            raise ArithmeticError("Nonfinite local-vol PDE result.")
        return result

    elapsed = 0.0
    if scheme == "rannacher":
        half_step = dt / 2.0
        for _ in range(4):
            values = advance(values, elapsed, half_step, 1.0)
            elapsed += half_step
            if elapsed >= time:
                break
    while elapsed < time - dt * 1e-12:
        step = min(dt, time - elapsed)
        values = advance(values, elapsed, step, 0.5)
        elapsed += step

    price = float(np.interp(log(spot), x, values))
    center = np.searchsorted(spots, spot)
    distance_to_boundary = min(center * dx, (space_steps - center - 1) * dx)
    diagnostics: dict[str, float | int | str | bool] = {
        "scheme": scheme,
        "time_steps": time_steps,
        "space_steps": space_steps,
        "log_domain": float(domain_width),
        "log_distance_to_boundary": float(distance_to_boundary),
        "spot_inside_domain": bool(spots[0] < spot < spots[-1]),
        "strike_inside_domain": bool(spots[0] < strike < spots[-1]),
        "left_boundary": float(values[0]),
        "right_boundary": float(values[-1]),
        "minimum_grid_value": float(np.min(values)),
    }
    return LocalVolPDEResult(price, spots, values, diagnostics)


def validate_boundary_stability(
    *args,
    widths: tuple[float, ...] = (3.0, 4.0, 5.0),
    tolerance: float = 1e-3,
    **kwargs,
) -> dict[str, float | bool | tuple[float, ...]]:
    """Compare nested domains; this check never alters or clips the PDE result."""
    base_steps = int(kwargs.pop("space_steps", 801))
    if not widths or base_steps < 8:
        raise ValueError("Require at least one width and at least 8 space steps.")
    first_width = widths[0]
    runs = []
    for width in widths:
        steps = max(9, int(round(base_steps * width / first_width)))
        if steps % 2 == 0:
            steps += 1
        runs.append(
            european_local_vol_pde(
                *args, domain_width=width, space_steps=steps, **kwargs
            )
        )
    prices = tuple(run.price for run in runs)
    spread = max(prices) - min(prices)
    return {
        "widths": widths,
        "prices": prices,
        "spread": float(spread),
        "stable": bool(spread <= tolerance),
    }


def benchmark_european_option(
    option,
    spot: float,
    rate: NumberOrCurve,
    dividend: NumberOrCurve,
    local_volatility: LocalVol,
    **kwargs,
) -> LocalVolPDEResult:
    """Optional validation diagnostic for an existing EuropeanOption-like input."""
    return european_local_vol_pde(
        spot=spot,
        strike=float(option.strike),
        time=float(option.days) / 365.0,
        option_type=option.option_type,
        rate=rate,
        dividend=dividend,
        local_volatility=local_volatility,
        **kwargs,
    )
