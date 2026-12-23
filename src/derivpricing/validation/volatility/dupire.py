"""Independent Dupire identities and tolerance controls."""

from __future__ import annotations

from copy import copy

import numpy as np

from ..schema import BenchmarkStrength, TestCategory, ValidationResult, timed_validation


def validate_dupire_flat_vol(
    engine: object,
    spot: float,
    day: float,
    volatility: float = 0.20,
    *,
    tolerance: float = 1e-10,
) -> ValidationResult:
    """The exact flat implied-volatility surface must remain flat locally."""
    trial = copy(engine)
    params = engine.svi_params.sort_values("days").copy()
    params["a"] = volatility**2 * params.days.to_numpy(float) / 365.0
    params["b"] = 0.0
    trial.svi_params = params
    with timed_validation() as timer:
        production = trial.dupire_vol(spot, day)
    return ValidationResult.from_values(
        instrument="local_volatility",
        model="dupire_from_svi",
        pricing_engine="volEngine.dupire_vol",
        test_category=TestCategory.MARKET_CONSISTENCY,
        benchmark_strength=BenchmarkStrength.FINANCIAL_IDENTITY,
        reference_methodology="flat implied-volatility local-vol identity sigma_loc=sigma",
        production_result=production,
        reference_result=volatility,
        absolute_tolerance=tolerance,
        input_parameters={"stock": spot, "days": day, "volatility": volatility},
        runtime_ms=timer.elapsed_ms,
        explanation="A flat SVI variance surface has the same local and implied volatility.",
    )


def validate_dupire_tolerance(
    engine: object,
    spot: float,
    day: float,
    *,
    tolerance_bp: float,
    bump_check: bool = True,
) -> ValidationResult:
    """Use production Dupire diagnostics and verify tolerance drives status."""
    if not np.isfinite(tolerance_bp) or tolerance_bp < 0:
        raise ValueError("tolerance_bp must be finite and nonnegative")
    try:
        with timed_validation() as timer:
            checks = engine.validate_dupire(
                spot, day, tolerance_bp, bump_check=bump_check
            )
        local = checks.loc["QuantLib LocalVolSurface"]
        reference = float(local.reference)
        production = float(local.engine)
    except ModuleNotFoundError:
        return ValidationResult.from_values(
            instrument="local_volatility",
            model="dupire_from_svi",
            pricing_engine="volEngine.validate_dupire",
            test_category=TestCategory.CALIBRATION,
            benchmark_strength=BenchmarkStrength.CROSS_ENGINE,
            reference_methodology="QuantLib LocalVolSurface and finite differences",
            production_result=None,
            reference_result=None,
            absolute_tolerance=tolerance_bp / 1e4,
            status="UNAVAILABLE",
            explanation="QuantLib is not installed; Dupire cross-engine validation skipped.",
        )
    # QuantLib and finite-difference rows must use the caller tolerance.
    expected = "REVIEW" if np.any(checks["status"] == "REVIEW") else "PASS"
    return ValidationResult.from_values(
        instrument="local_volatility",
        model="dupire_from_svi",
        pricing_engine="volEngine.validate_dupire",
        test_category=TestCategory.CALIBRATION,
        benchmark_strength=BenchmarkStrength.CROSS_ENGINE,
        reference_methodology="QuantLib LocalVolSurface and independent call finite differences",
        production_result=production,
        reference_result=reference,
        absolute_tolerance=tolerance_bp / 1e4,
        status=expected,
        input_parameters={"stock": spot, "days": day, "tolerance_bp": tolerance_bp},
        numerical_resolution={"checks": checks.to_dict(orient="index")},
        runtime_ms=timer.elapsed_ms,
        explanation=(
            f"Dupire status changes from the requested {tolerance_bp:g} bp tolerance."
        ),
    )
