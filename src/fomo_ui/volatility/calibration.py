"""Lazy, side-effect-free volatility calibration diagnostics.

The production :class:`MarketSnapshot` is treated as immutable here.  All
calibrations run on a shallow engine clone with copied pandas objects, which
keeps fitted parameters and diagnostics isolated from pricing requests.
"""

from __future__ import annotations

from copy import copy, deepcopy
from math import isfinite
from time import perf_counter
from typing import Any, Iterable, Mapping

import numpy as np
import pandas as pd

from .schemas import CalibrationSummaryRequest, HoldoutValidationRequest, ModelPlaygroundRequest
from .smile import smile_traces as build_smile_traces
from .surface import evaluate_grid, json_value, observed_rows, quote_frame
from .surface import surface_grid as _engine_surface_grid
from .term_structure import term_structure_traces as build_term_traces

_COPY_ATTRS = {
    "vols_df",
    "svi_params",
    "heston_fit",
    "heston_summary",
    "heston_checks",
    "heston_params",
}


def volatility_engine(snapshot: Any) -> Any:
    """Resolve either a MarketSnapshot or a volEngine-like object."""
    engine = getattr(snapshot, "vol_engine", snapshot)
    if engine is None or not isinstance(getattr(engine, "vols_df", None), pd.DataFrame):
        raise ValueError("A MarketSnapshot or initialized volEngine is required.")
    return engine


def snapshot_metadata(snapshot: Any) -> dict[str, Any]:
    """Return small, stable provenance fields without copying quote data."""
    engine = volatility_engine(snapshot)
    return {
        "ticker": getattr(snapshot, "ticker", getattr(engine, "ticker", None)),
        "as_of": str(getattr(snapshot, "as_of", getattr(engine, "as_of", None)) or "")
        or None,
        "spot": float(engine.spot) if hasattr(engine, "spot") else None,
    }


def clone_engine(snapshot: Any) -> Any:
    """Clone an engine's calibration state without sharing mutable fit data."""
    source = volatility_engine(snapshot)
    trial = copy(source)
    for name in _COPY_ATTRS:
        if hasattr(source, name):
            setattr(trial, name, deepcopy(getattr(source, name)))
    if hasattr(source, "rate_curve"):
        trial.rate_curve = deepcopy(source.rate_curve)
    return trial


def _as_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    model_dump = getattr(value, "model_dump", None)
    if model_dump is not None:
        return model_dump()
    raise TypeError("Request must be a mapping or Pydantic model.")


def _metric_rows(observed: Any, predicted: Any) -> dict[str, Any]:
    target = np.asarray(observed, dtype=float)
    model = np.asarray(predicted, dtype=float)
    valid = np.isfinite(target) & np.isfinite(model)
    if not valid.any():
        return {
            "count": 0,
            "iv_rmse_pts": None,
            "iv_mae_pts": None,
            "iv_max_abs_pts": None,
        }
    errors = 100.0 * (model[valid] - target[valid])
    return {
        "count": int(np.count_nonzero(valid)),
        "iv_rmse_pts": float(np.sqrt(np.mean(errors**2))),
        "iv_mae_pts": float(np.mean(np.abs(errors))),
        "iv_max_abs_pts": float(np.max(np.abs(errors))),
    }


def _ensure_svi(engine: Any) -> Any:
    params = getattr(engine, "svi_params", None)
    if not isinstance(params, pd.DataFrame) or params.empty:
        result = engine.calibrate_svi()
        params = engine.svi_params if result is None else result
    return params.copy()


def _svi_quotes(engine: Any) -> list[dict[str, Any]]:
    params = _ensure_svi(engine).sort_values("days")
    rows = []
    for expiry in params.itertuples():
        support = getattr(engine, "svi_quotes", engine.vols_df)
        smile = support[support.days == expiry.days].copy()
        if smile.empty:
            continue
        k = smile.log_moneyness.to_numpy(float)
        x = k - float(expiry.m)
        variance = float(expiry.a) + float(expiry.b) * (
            float(expiry.rho) * x + np.hypot(x, float(expiry.sigma))
        )
        model_iv = np.sqrt(variance * 365.0 / float(expiry.days))
        metrics = _metric_rows(smile.iv_mid.to_numpy(float), model_iv)
        rows.append(
            {
                "days": int(expiry.days),
                "parameters": {
                    "a": float(expiry.a),
                    "b": float(expiry.b),
                    "rho": float(expiry.rho),
                    "m": float(expiry.m),
                    "sigma": float(expiry.sigma),
                },
                **metrics,
            }
        )
    return rows


def svi_summary(
    snapshot: Any, *, include_grid: bool = False, **grid_options: Any
) -> dict[str, Any]:
    """Fit/read SVI on an isolated engine and return JSON-safe diagnostics."""
    trial = clone_engine(snapshot)
    started = perf_counter()
    params = _ensure_svi(trial)
    runtime_ms = (perf_counter() - started) * 1000.0
    expiries = _svi_quotes(trial)
    observed = trial.vols_df.iv_mid.to_numpy(float)
    predicted = []
    for row in trial.vols_df.itertuples():
        predicted.append(trial.get_svi_iv(float(row.days), float(row.strike)))
    checks = trial.svi_surface_checks()
    result = {
        "model": "svi",
        "status": "ok",
        "snapshot": snapshot_metadata(snapshot),
        "calibrated": True,
        "runtime_ms": runtime_ms,
        "parameters": json_value(params.to_dict(orient="records")),
        "expiries": expiries,
        "metrics": _metric_rows(observed, predicted),
        "checks": checks,
        "observed": observed_rows(trial),
    }
    if include_grid:
        grid_options.pop("model", None)
        result["grid"] = _engine_surface_grid(trial, "svi", **grid_options)
    return json_value(result)


def heston_summary(snapshot: Any, *, include_grid: bool = False, **options: Any) -> dict[str, Any]:
    """Fit/read Heston on an isolated engine and return fit diagnostics."""
    grid_options = {
        key: options.pop(key)
        for key in (
            "days",
            "strikes",
            "log_moneyness",
            "points_per_smile",
        )
        if key in options
    }
    trial = clone_engine(snapshot)
    started = perf_counter()
    params = getattr(trial, "heston_params", None)
    if params is None or options:
        params = trial.calibrate_heston(**options)
    else:
        params = dict(params)
    runtime_ms = (perf_counter() - started) * 1000.0
    checks = getattr(trial, "heston_checks", None)
    summary = getattr(trial, "heston_summary", None)
    fit = getattr(trial, "heston_fit", None)
    if checks is None or summary is None or fit is None:
        checks = {}
        summary = pd.DataFrame()
        fit = pd.DataFrame()
        for row in quote_frame(trial).itertuples():
            try:
                model_iv = trial.get_heston_iv(float(row.days), float(row.strike), params)
            except (ArithmeticError, RuntimeError, ValueError):
                model_iv = None
            prediction = {
                "days": row.days,
                "strike": row.strike,
                "iv_mid": row.iv_mid,
                "model_iv": model_iv,
            }
            fit = pd.concat([fit, pd.DataFrame([prediction])], ignore_index=True)
    valid_fit = fit.copy()
    if "model_iv" in valid_fit and "iv_mid" in valid_fit:
        metrics = _metric_rows(valid_fit.iv_mid, valid_fit.model_iv)
    else:
        metrics = _metric_rows([], [])
    result = {
        "model": "heston",
        "status": "ok",
        "snapshot": snapshot_metadata(snapshot),
        "calibrated": True,
        "runtime_ms": runtime_ms,
        "parameters": dict(params),
        "checks": checks,
        "metrics": metrics,
        "expiries": summary.reset_index().to_dict(orient="records")
        if isinstance(summary, pd.DataFrame) and not summary.empty
        else [],
        "fit": fit.to_dict(orient="records"),
        "observed": observed_rows(trial),
    }
    if include_grid:
        grid_options.pop("model", None)
        result["grid"] = _engine_surface_grid(
            trial, "heston", parameters=params, **grid_options
        )
    return json_value(result)


def dupire_summary(
    snapshot: Any,
    *,
    include_grid: bool = True,
    tolerance: float = 1e-10,
    **grid_options: Any,
) -> dict[str, Any]:
    """Evaluate Dupire local volatility from an isolated lazy SVI fit."""
    if not isfinite(tolerance) or tolerance < 0:
        raise ValueError("tolerance must be finite and nonnegative.")
    trial = clone_engine(snapshot)
    started = perf_counter()
    params = _ensure_svi(trial)
    grid = evaluate_grid(
        trial,
        lambda day, strike: trial.dupire_vol(strike, day, tolerance=tolerance),
        **grid_options,
    )
    runtime_ms = (perf_counter() - started) * 1000.0
    values = np.asarray(
        [row["volatility"] for row in grid if row["volatility"] is not None],
        dtype=float,
    )
    result = {
        "model": "dupire",
        "status": "ok",
        "snapshot": snapshot_metadata(snapshot),
        "calibrated": True,
        "runtime_ms": runtime_ms,
        "svi_parameters": params.to_dict(orient="records"),
        "metrics": {
            "points": len(grid),
            "tolerance": float(tolerance),
            "valid_points": int(values.size),
            "failed_points": len(grid) - int(values.size),
            "minimum": float(values.min()) if values.size else None,
            "maximum": float(values.max()) if values.size else None,
            "mean": float(values.mean()) if values.size else None,
        },
        "checks": trial.svi_surface_checks(),
        "observed": observed_rows(trial),
    }
    if include_grid:
        grid_options.pop("model", None)
        result["grid"] = grid
    return json_value(result)


def calibration_summary(
    snapshot: Any,
    request: CalibrationSummaryRequest | Mapping[str, Any] | str = "svi",
    **kwargs: Any,
) -> dict[str, Any]:
    """Dispatch one lazy calibration summary without calibrating other models."""
    if isinstance(request, str):
        model = request.lower()
        options = dict(kwargs)
        model = str(options.pop("model", model)).lower()
    else:
        options = _as_mapping(request)
        options.update(kwargs)
        model = str(options.pop("model", "svi")).lower()
    options.pop("ticker", None)
    options.pop("refresh", None)
    if model == "svi":
        return svi_summary(snapshot, **options)
    if model == "heston":
        return heston_summary(snapshot, **options)
    if model in {"dupire", "local_vol"}:
        return dupire_summary(snapshot, **options)
    raise ValueError(f"Unsupported volatility model: {model}")


model_summary = calibration_summary
summary = calibration_summary


def surface_grid(
    snapshot: Any,
    model: str = "svi",
    **options: Any,
) -> list[dict[str, Any]]:
    """Evaluate an isolated model grid, calibrating only the requested model."""
    trial = clone_engine(snapshot)
    name = model.lower()
    parameters = options.pop("parameters", None)
    calibration_options = options.pop("calibration_options", {}) or {}
    if name == "svi":
        if parameters is None:
            _ensure_svi(trial)
        else:
            trial.svi_params = _playground_svi_frame(
                parameters, options.get("days"), trial
            )
    elif name == "heston":
        if parameters is None:
            parameters = dict(
                getattr(trial, "heston_params", None)
                or trial.calibrate_heston(**calibration_options)
            )
        else:
            parameters = _parameters(parameters)
    elif name in {"dupire", "local_vol"}:
        if parameters is not None:
            trial.svi_params = _playground_svi_frame(parameters, options.get("days"), trial)
        else:
            _ensure_svi(trial)
    elif name not in {"linear", "observed"}:
        raise ValueError(f"Unsupported surface model: {model}")
    return json_value(
        _engine_surface_grid(
            trial,
            name,
            parameters=parameters,
            **options,
        )
    )


def _parameters(value: Any) -> Any:
    if isinstance(value, list):
        return [_as_mapping(item) for item in value]
    return _as_mapping(value)


def _playground_svi_frame(
    value: Any, days: Iterable[float] | None, engine: Any
) -> pd.DataFrame:
    raw = _parameters(value)
    rows = raw if isinstance(raw, list) else [raw]
    normalized = []
    fallback_days = sorted(set(float(day) for day in (days or [])))
    if not fallback_days:
        fallback_days = [float(day) for day in sorted(quote_frame(engine).days.unique())]
    for row in rows:
        if "days" not in row:
            normalized.extend({**row, "days": day} for day in fallback_days)
        else:
            normalized.append(row)
    required = {"days", "a", "b", "rho", "m", "sigma"}
    for row in normalized:
        missing = required.difference(row)
        if missing:
            raise ValueError(
                "SVI parameters are missing: " + ", ".join(sorted(missing))
            )
    return pd.DataFrame(normalized, columns=["days", "a", "b", "rho", "m", "sigma"])


def evaluate_playground(
    snapshot: Any,
    request: ModelPlaygroundRequest | Mapping[str, Any] | str | None = None,
    *,
    model: str | None = None,
    parameters: Any = None,
    days: Iterable[float] | None = None,
    strikes: Iterable[float] | None = None,
    log_moneyness: Iterable[float] | None = None,
    points_per_smile: int = 41,
) -> dict[str, Any]:
    """Evaluate caller-supplied SVI or Heston parameters on an isolated engine."""
    if request is not None:
        if isinstance(request, str):
            model = request
        else:
            options = _as_mapping(request)
            model = options.pop("model")
            parameters = options.pop("parameters")
            days = options.pop("days", days)
            strikes = options.pop("strikes", strikes)
            log_moneyness = options.pop("log_moneyness", log_moneyness)
            points_per_smile = options.pop("points_per_smile", points_per_smile)
    if model is None or parameters is None:
        raise ValueError("model and parameters are required.")
    name = str(model).lower()
    if name not in {"svi", "heston", "dupire", "local_vol"}:
        raise ValueError(f"Unsupported playground model: {model}")
    trial = clone_engine(snapshot)
    heston_parameters = None
    if name == "heston":
        heston_parameters = _parameters(parameters)
        required = {"v0", "kappa", "theta", "xi", "rho"}
        if set(heston_parameters) != required:
            raise ValueError("Heston parameters must contain v0, kappa, theta, xi and rho.")
    else:
        trial.svi_params = _playground_svi_frame(parameters, days, trial)
    grid = _engine_surface_grid(
        trial,
        name,
        parameters=heston_parameters,
        days=days,
        strikes=strikes,
        log_moneyness=log_moneyness,
        points_per_smile=points_per_smile,
    )
    result = {
        "model": "dupire" if name == "local_vol" else name,
        "parameters": json_value(
            heston_parameters
            if heston_parameters is not None
            else trial.svi_params.to_dict(orient="records")
        ),
        "rows": grid,
    }
    return json_value(result)


playground = evaluate_playground


def playground_traces(
    snapshot: Any,
    *,
    model: str,
    parameters: Any,
    days: Iterable[float] | None = None,
    points: int = 41,
    log_moneyness: float = 0.0,
) -> dict[str, Any]:
    """Return smile and fixed-moneyness traces for a playground parameter set."""
    result = evaluate_playground(
        snapshot,
        model=model,
        parameters=parameters,
        days=days,
        points_per_smile=points,
    )
    trial = clone_engine(snapshot)
    name = model.lower()
    heston_params = None
    if name == "heston":
        heston_params = _parameters(parameters)

        def evaluator(day, strike):
            return trial.get_heston_iv(day, strike, heston_params)
    else:
        trial.svi_params = _playground_svi_frame(parameters, days, trial)
        if name == "svi":

            def evaluator(day, strike):
                return trial.get_svi_iv(day, strike)
        else:

            def evaluator(day, strike):
                return trial.dupire_vol(strike, day)
    return {
        **result,
        "smiles": build_smile_traces(
            trial, evaluator, days=days, points=points, model=name
        ),
        "term_structure": build_term_traces(
            trial,
            evaluator,
            days=days,
            log_moneyness=log_moneyness,
            model=name,
        ),
    }


def _holdout_predictions_svi(engine: Any, day: int) -> list[dict[str, Any]]:
    held = quote_frame(engine)[quote_frame(engine).days == day].copy()
    rows = []
    for item in held.itertuples():
        try:
            model_iv = engine.get_svi_iv(float(item.days), float(item.strike))
        except (ArithmeticError, RuntimeError, ValueError) as exc:
            model_iv = None
            error = str(exc)
        else:
            error = None if model_iv is not None else "Outside fitted smile overlap."
        rows.append(
            {
                "days": float(item.days),
                "strike": float(item.strike),
                "log_moneyness": float(item.log_moneyness),
                "observed_iv": float(item.iv_mid),
                "model_iv": float(model_iv) if model_iv is not None else None,
                "error": error,
            }
        )
    return rows


def holdout_validation(
    snapshot: Any,
    request: HoldoutValidationRequest | Mapping[str, Any] | str = "heston",
    **kwargs: Any,
) -> dict[str, Any]:
    """Validate one or more held expiries using fresh isolated calibrations."""
    if isinstance(request, str):
        model = request.lower()
        options = dict(kwargs)
        model = str(options.pop("model", model)).lower()
    else:
        options = _as_mapping(request)
        options.update(kwargs)
        model = str(options.pop("model", "heston")).lower()
    holdouts = options.pop("holdout_days", kwargs.pop("holdout_day", None))
    if holdouts is None:
        holdouts = options.pop("holdout_day", None)
    if holdouts is None:
        raise ValueError("holdout_days or holdout_day is required.")
    if np.isscalar(holdouts):
        holdouts = [holdouts]
    days = [int(day) for day in holdouts]
    if not days or any(day <= 0 for day in days):
        raise ValueError("Holdout days must be positive.")
    source = volatility_engine(snapshot)
    results = []
    for holdout_day in days:
        started = perf_counter()
        try:
            trial = clone_engine(source)
            if model == "heston":
                params = trial.calibrate_heston(holdout_day=holdout_day, **options)
                fit = trial.heston_fit.copy()
                held = fit[fit["days"].to_numpy(float) == holdout_day]
                predictions = held.rename(
                    columns={"iv_mid": "observed_iv", "model_iv": "model_iv"}
                )[
                    ["days", "strike", "observed_iv", "model_iv"]
                ].to_dict(orient="records")
                metrics = _metric_rows(held.iv_mid, held.model_iv)
                checks = dict(trial.heston_checks)
            elif model == "svi":
                original = quote_frame(trial)
                held = original[original.days == holdout_day].copy()
                if held.empty:
                    raise ValueError(f"No eligible quotes for holdout day {holdout_day}.")
                trial.vols_df = original[original.days != holdout_day].copy()
                trial.svi_params = None
                _ensure_svi(trial)
                params = trial.svi_params.to_dict(orient="records")
                trial.vols_df = original
                predictions = _holdout_predictions_svi(trial, holdout_day)
                metrics = _metric_rows(
                    [row["observed_iv"] for row in predictions],
                    [row["model_iv"] for row in predictions],
                )
                checks = {"training_expiries": len(trial.svi_params)}
            else:
                raise ValueError(f"Holdout validation is unsupported for {model}.")
            results.append(
                {
                    "holdout_day": holdout_day,
                    "status": "ok",
                    "parameters": params,
                    "metrics": metrics,
                    "checks": checks,
                    "predictions": predictions,
                    "runtime_ms": (perf_counter() - started) * 1000.0,
                }
            )
        except (ArithmeticError, RuntimeError, ValueError) as exc:
            results.append(
                {
                    "holdout_day": holdout_day,
                    "status": "error",
                    "error": str(exc),
                    "runtime_ms": (perf_counter() - started) * 1000.0,
                }
            )
    return json_value({"model": model, "runs": results})


validate_holdout = holdout_validation


def smile_traces(
    snapshot: Any,
    model: str = "svi",
    *,
    days: Iterable[float] | None = None,
    points: int = 41,
    log_moneyness: Iterable[float] | None = None,
    **calibration_options: Any,
) -> list[dict[str, Any]]:
    """Build smile traces after calibrating only the requested model."""
    trial = clone_engine(snapshot)
    name = model.lower()
    params = None
    if name == "svi":
        _ensure_svi(trial)

        def evaluator(day, strike):
            return trial.get_svi_iv(day, strike)
    elif name == "linear":
        def evaluator(day, strike):
            return trial.interpolate_volsurface(day, strike)
    elif name == "heston":
        params = trial.calibrate_heston(**calibration_options)

        def evaluator(day, strike):
            return trial.get_heston_iv(day, strike, params)
    elif name in {"dupire", "local_vol"}:
        _ensure_svi(trial)

        def evaluator(day, strike):
            return trial.dupire_vol(strike, day)
    else:
        raise ValueError(f"Unsupported trace model: {model}")
    return json_value(
        build_smile_traces(
            trial,
            evaluator,
            days=days,
            points=points,
            model=name,
            log_moneyness=log_moneyness,
        )
    )


def term_structure_traces(
    snapshot: Any,
    model: str = "svi",
    *,
    days: Iterable[float] | None = None,
    log_moneyness: float = 0.0,
    **calibration_options: Any,
) -> list[dict[str, Any]]:
    """Build term-structure traces after calibrating only the requested model."""
    trial = clone_engine(snapshot)
    name = model.lower()
    if name == "svi":
        _ensure_svi(trial)

        def evaluator(day, strike):
            return trial.get_svi_iv(day, strike)
    elif name == "heston":
        params = trial.calibrate_heston(**calibration_options)

        def evaluator(day, strike):
            return trial.get_heston_iv(day, strike, params)
    elif name in {"dupire", "local_vol"}:
        _ensure_svi(trial)

        def evaluator(day, strike):
            return trial.dupire_vol(strike, day)
    else:
        raise ValueError(f"Unsupported trace model: {model}")
    return json_value(
        build_term_traces(
            trial,
            evaluator,
            days=days,
            log_moneyness=log_moneyness,
            model=name,
        )
    )
