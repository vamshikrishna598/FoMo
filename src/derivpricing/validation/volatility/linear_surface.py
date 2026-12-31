"""Independent total-variance checks for the linear volatility surface."""

from __future__ import annotations

import numpy as np

from ..schema import BenchmarkStrength, TestCategory, ValidationResult, timed_validation


def independent_linear_total_variance(
    day: float,
    strike: float,
    quote_days: np.ndarray,
    quote_strikes: np.ndarray,
    quote_volatilities: np.ndarray,
    quote_forwards: np.ndarray,
) -> float:
    """Interpolate piecewise linearly in log-forward moneyness and then total variance."""
    days = np.asarray(quote_days, dtype=float)
    strikes = np.asarray(quote_strikes, dtype=float)
    vols = np.asarray(quote_volatilities, dtype=float)
    forwards = np.asarray(quote_forwards, dtype=float)
    if not all(np.isfinite(values).all() for values in (days, strikes, vols, forwards)):
        raise ValueError("linear surface inputs must be finite")
    if min(vols) <= 0:
        raise ValueError("linear surface volatilities must be positive")
    unique_days = np.unique(days)
    if len(unique_days) < 2 or unique_days.min() > day or unique_days.max() < day:
        raise ValueError("target day is outside the quoted maturity range")
    unique_days = np.unique(
        [unique_days[unique_days <= day][-1], unique_days[unique_days >= day][0]]
    )
    smile_variance = []
    forward_curve = np.log([float(forwards[days == expiry][0]) for expiry in unique_days])
    target_forward = float(np.exp(np.interp(day, unique_days, forward_curve)))
    for expiry in unique_days:
        mask = days == expiry
        order = np.argsort(strikes[mask])
        source_k = np.log(strikes[mask][order] / float(forwards[mask][0]))
        source_w = (vols[mask][order] ** 2) * expiry / 365.0
        target_k = np.log(strike / target_forward)
        if target_k < source_k[0] - 1e-12 or target_k > source_k[-1] + 1e-12:
            raise ValueError("target strike is outside a quoted smile")
        smile_variance.append(float(np.interp(target_k, source_k, source_w)))
    if len(unique_days) == 2 and not (smile_variance[1] >= smile_variance[0] - 1e-12):
        raise ValueError("quoted total variance decreases with maturity")
    variance = float(np.interp(day, unique_days, smile_variance))
    return float(np.sqrt(variance * 365.0 / day))


def validate_linear_surface(
    engine: object,
    day: float,
    strike: float,
    *,
    volatility_tolerance: float = 1e-9,
) -> ValidationResult:
    """Compare the production linear surface to explicit strike/variance interpolation."""
    frame = engine.vols_df
    with timed_validation() as timer:
        reference = independent_linear_total_variance(
            day,
            strike,
            frame.days.to_numpy(float),
            frame.strike.to_numpy(float),
            frame.iv_mid.to_numpy(float),
            frame.forward.to_numpy(float),
        )
        production = engine.interpolate_volsurface(day, strike)
    return ValidationResult.from_values(
        instrument="volatility_surface",
        model="linear_total_variance",
        pricing_engine="volEngine.interpolate_volsurface",
        test_category=TestCategory.MARKET_CONSISTENCY,
        benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
        reference_methodology="independent fixed-moneyness linear total-variance interpolation",
        production_result=production,
        reference_result=reference,
        absolute_tolerance=volatility_tolerance,
        input_parameters={"days": day, "strike": strike},
        runtime_ms=timer.elapsed_ms,
        explanation="Production and independent linear interpolation agree.",
    )
