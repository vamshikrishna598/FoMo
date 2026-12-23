"""Adaptive, continuous-range diagnostics for raw-SVI surfaces."""

from __future__ import annotations

from typing import Callable, Mapping

import numpy as np
from scipy.optimize import minimize_scalar, shgo

from ..schema import BenchmarkStrength, TestCategory, ValidationResult, timed_validation


def _parameters(value: object) -> tuple[float, float, float, float, float]:
    if isinstance(value, Mapping):
        return tuple(float(value[name]) for name in ("a", "b", "rho", "m", "sigma"))  # type: ignore[return-value]
    if all(hasattr(value, name) for name in ("a", "b", "rho", "m", "sigma")):
        return tuple(float(getattr(value, name)) for name in ("a", "b", "rho", "m", "sigma"))  # type: ignore[return-value]
    raw = np.asarray(value, dtype=float)
    if raw.shape != (5,):
        raise ValueError("SVI parameters must contain a, b, rho, m, sigma")
    return tuple(raw)  # type: ignore[return-value]


def _svi_functions(parameters: object) -> tuple[Callable[[float], float], Callable[[float], float]]:
    a, b, rho, m, sigma = _parameters(parameters)

    def variance(k: float) -> float:
        x = float(k) - m
        return a + b * (rho * x + np.hypot(x, sigma))

    def butterfly(k: float) -> float:
        x = float(k) - m
        root = np.hypot(x, sigma)
        w = variance(k)
        dw = b * (rho + x / root)
        ddw = b * sigma**2 / root**3
        return float(
            (1.0 - k * dw / (2.0 * w)) ** 2
            - 0.25 * dw**2 * (1.0 / w + 0.25)
            + 0.5 * ddw
        )

    return variance, butterfly


def _adaptive_minimum(
    function: Callable[[float], float],
    lo: float,
    hi: float,
    *,
    value_tolerance: float,
    initial_points: int,
    max_points: int,
) -> tuple[float, float, int]:
    previous: float | None = None
    points = initial_points
    while True:
        grid = np.linspace(lo, hi, points)
        values = np.asarray([function(float(k)) for k in grid])
        candidates = [(float(values[0]), float(lo)), (float(values[-1]), float(hi))]
        # Optimize every local basin rather than assuming the uniform grid's
        # smallest point is the continuous minimum.
        for index in np.flatnonzero(
            (values[1:-1] <= values[:-2]) & (values[1:-1] <= values[2:])
        ):
            index += 1
            optimum = minimize_scalar(
                function,
                bounds=(grid[index - 1], grid[index + 1]),
                method="bounded",
                options={"xatol": max((hi - lo) / max_points, 1e-12)},
            )
            if optimum.success:
                candidates.append((float(optimum.fun), float(optimum.x)))
        if points >= 65:
            global_optimum = shgo(
                lambda point: function(float(point[0])),
                [(lo, hi)],
                n=max(64, points),
                iters=1,
                sampling_method="simplicial",
            )
            if global_optimum.success and global_optimum.x is not None:
                candidates.append(
                    (float(global_optimum.fun), float(global_optimum.x[0]))
                )
        minimum, location = min(candidates)
        if (
            previous is not None
            and abs(minimum - previous) <= value_tolerance
            and points >= 257
            or points >= max_points
        ):
            return minimum, location, points
        previous = minimum
        points = min(points * 4 + 1, max_points)


def adaptive_butterfly_minimum(
    parameters: object,
    lo: float,
    hi: float,
    *,
    tolerance: float = 1e-10,
    initial_points: int = 17,
    max_points: int = 4097,
) -> dict[str, float | int]:
    """Estimate the continuous SVI butterfly denominator minimum adaptively."""
    if lo >= hi or initial_points < 3 or max_points < initial_points:
        raise ValueError("invalid adaptive SVI range or resolution")
    _, function = _svi_functions(parameters)
    minimum, location, points = _adaptive_minimum(
        function, lo, hi, value_tolerance=tolerance, initial_points=initial_points,
        max_points=max_points,
    )
    return {"minimum_g": minimum, "location": location, "grid_points": points}


def adaptive_calendar_minimum(
    earlier: object,
    later: object,
    lo: float,
    hi: float,
    *,
    tolerance: float = 1e-12,
    initial_points: int = 17,
    max_points: int = 4097,
) -> dict[str, float | int]:
    """Find the minimum later-minus-earlier total variance increment."""
    first, _ = _svi_functions(earlier)
    second, _ = _svi_functions(later)
    minimum, location, points = _adaptive_minimum(
        lambda k: second(k) - first(k),
        lo,
        hi,
        value_tolerance=tolerance,
        initial_points=initial_points,
        max_points=max_points,
    )
    return {"minimum_increment": minimum, "location": location, "grid_points": points}


def validate_svi_butterfly(
    parameters: object,
    lo: float,
    hi: float,
    *,
    tolerance: float = 1e-10,
    production_check: object | None = None,
) -> ValidationResult:
    """Validate butterfly arbitrage over an adaptively refined interval."""
    with timed_validation() as timer:
        diagnostics = adaptive_butterfly_minimum(
            parameters, lo, hi, tolerance=max(tolerance / 10.0, 1e-12)
        )
    valid = diagnostics["minimum_g"] >= -tolerance
    production = (
        float(production_check)
        if production_check is not None and np.isscalar(production_check)
        else None
    )
    return ValidationResult.from_values(
        instrument="volatility_surface",
        model="raw_svi",
        pricing_engine="svi total variance",
        test_category=TestCategory.MARKET_CONSISTENCY,
        benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
        reference_methodology="adaptive grid refinement plus bounded local minimization",
        production_result=production,
        reference_result=float(diagnostics["minimum_g"]),
        absolute_tolerance=tolerance,
        status="PASS" if valid else "FAIL",
        input_parameters={"log_moneyness": [lo, hi], "parameters": _parameters(parameters)},
        numerical_resolution=diagnostics,
        metadata={"scope": "continuous finite validation interval; not a proof beyond bounds"},
        runtime_ms=timer.elapsed_ms,
        explanation=(
            "No butterfly violation found on the adaptive finite interval."
            if valid
            else "Adaptive SVI diagnostics found a negative butterfly denominator."
        ),
    )


def validate_svi_calendar(
    earlier: object,
    later: object,
    lo: float,
    hi: float,
    *,
    tolerance: float = 1e-12,
    production_increment: float | None = None,
) -> ValidationResult:
    """Validate total-variance calendar order with adaptive interval search."""
    with timed_validation() as timer:
        diagnostics = adaptive_calendar_minimum(earlier, later, lo, hi, tolerance=tolerance)
    valid = diagnostics["minimum_increment"] >= -tolerance
    return ValidationResult.from_values(
        instrument="volatility_surface",
        model="raw_svi",
        pricing_engine="svi total variance",
        test_category=TestCategory.MARKET_CONSISTENCY,
        benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
        reference_methodology="adaptive grid refinement plus bounded local minimization",
        production_result=production_increment,
        reference_result=float(diagnostics["minimum_increment"]),
        absolute_tolerance=tolerance,
        status="PASS" if valid else "FAIL",
        input_parameters={"log_moneyness": [lo, hi]},
        numerical_resolution=diagnostics,
        metadata={"scope": "continuous finite validation interval; not a proof beyond bounds"},
        runtime_ms=timer.elapsed_ms,
        explanation=(
            "Total variance is nondecreasing over the adaptive finite interval."
            if valid
            else "A calendar-arbitrage violation was found."
        ),
    )
