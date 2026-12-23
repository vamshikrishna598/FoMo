"""Calibration-fit metrics, including explicit holdout reporting."""

from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np

from ..schema import BenchmarkStrength, TestCategory, ValidationResult, timed_validation


def calibration_metrics(
    observed: Sequence[float],
    predicted: Sequence[float],
    *,
    bids: Sequence[float] | None = None,
    asks: Sequence[float] | None = None,
) -> dict[str, float | int | None]:
    """Calculate independent IV and optional quote-spread fit metrics."""
    target = np.asarray(observed, dtype=float)
    model = np.asarray(predicted, dtype=float)
    if target.shape != model.shape or target.size == 0:
        raise ValueError("observed and predicted must be matching nonempty sequences")
    valid = np.isfinite(target) & np.isfinite(model)
    if not np.any(valid):
        raise ValueError("calibration metrics require at least one finite pair")
    errors = 100.0 * (model[valid] - target[valid])
    result: dict[str, float | int | None] = {
        "count": int(valid.sum()),
        "iv_rmse_pts": float(np.sqrt(np.mean(errors**2))),
        "iv_mae_pts": float(np.mean(np.abs(errors))),
        "iv_max_abs_pts": float(np.max(np.abs(errors))),
        "iv_bias_pts": float(np.mean(errors)),
        "finite_fraction": float(valid.mean()),
    }
    if bids is not None and asks is not None:
        bid = np.asarray(bids, dtype=float)
        ask = np.asarray(asks, dtype=float)
        if bid.shape != target.shape or ask.shape != target.shape:
            raise ValueError("bids and asks must match observations")
        usable = valid & np.isfinite(bid) & np.isfinite(ask) & (ask >= bid)
        result["inside_pct"] = float(
            100.0
            * np.mean((model[usable] >= bid[usable]) & (model[usable] <= ask[usable]))
        ) if np.any(usable) else None
    return result


def validate_holdout_calibration(
    observed_fit: Sequence[float],
    predicted_fit: Sequence[float],
    observed_holdout: Sequence[float],
    predicted_holdout: Sequence[float],
    *,
    fit_tolerance_pts: float,
    holdout_tolerance_pts: float,
    calibrator: Callable[[], object] | None = None,
) -> ValidationResult:
    """Score fit and held-out slices; an optional calibrator is timed and invoked once."""
    with timed_validation() as timer:
        if calibrator is not None:
            calibrator()
        fit = calibration_metrics(observed_fit, predicted_fit)
        holdout = calibration_metrics(observed_holdout, predicted_holdout)
    fit_value = float(fit["iv_rmse_pts"])
    holdout_value = float(holdout["iv_rmse_pts"])
    status = (
        "PASS"
        if fit_value <= fit_tolerance_pts and holdout_value <= holdout_tolerance_pts
        else "FAIL"
    )
    return ValidationResult.from_values(
        instrument="volatility_surface",
        model="calibration",
        pricing_engine="caller_supplied_calibrator",
        test_category=TestCategory.CALIBRATION,
        benchmark_strength=BenchmarkStrength.CALIBRATION_FIT,
        reference_methodology="independent in-sample and held-out IV error metrics",
        production_result=holdout_value,
        reference_result=0.0,
        absolute_tolerance=holdout_tolerance_pts,
        status=status,
        input_parameters={"fit_count": fit["count"], "holdout_count": holdout["count"]},
        numerical_resolution={"fit": fit, "holdout": holdout},
        runtime_ms=timer.elapsed_ms,
        explanation=(
            f"In-sample RMSE {fit_value:g} pts; held-out RMSE "
            f"{holdout_value:g} pts."
        ),
    )
