"""Surface grids and common volatility-evaluation helpers."""

from __future__ import annotations

from math import isfinite
from typing import Any, Iterable

import numpy as np
import pandas as pd


def _finite_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if isfinite(result) else None


def json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, (float, np.floating)):
        result = float(value)
        return result if isfinite(result) else None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, pd.Timestamp):
        return str(value)
    if isinstance(value, np.ndarray):
        return json_value(value.tolist())
    if isinstance(value, dict):
        return {str(key): json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    if isinstance(value, pd.Series):
        return json_value(value.to_dict())
    if isinstance(value, pd.DataFrame):
        return json_value(value.to_dict(orient="records"))
    raise TypeError(f"Volatility result is not JSON serializable: {type(value).__name__}")


def quote_frame(engine: Any) -> pd.DataFrame:
    frame = getattr(engine, "vols_df", None)
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("The snapshot has no calibrated volatility quotes.")
    required = {"days", "strike", "forward", "log_moneyness", "iv_mid"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(
            "The volatility quote surface is missing: " + ", ".join(sorted(missing))
        )
    return frame.copy()


def forward_at(engine: Any, days: float) -> float:
    frame = quote_frame(engine)
    forwards = frame.groupby("days", sort=True)["forward"].first()
    expiries = forwards.index.to_numpy(dtype=float)
    values = forwards.to_numpy(dtype=float)
    if not len(expiries):
        raise ValueError("No forwards are available.")
    if days < expiries.min() or days > expiries.max():
        raise ValueError(
            f"days={days:g} is outside the quoted range "
            f"[{expiries.min():g}, {expiries.max():g}]."
        )
    return float(np.exp(np.interp(days, expiries, np.log(values))))


def default_days(engine: Any) -> list[float]:
    return [float(value) for value in sorted(quote_frame(engine).days.unique())]


def default_log_moneyness(engine: Any, points: int) -> list[float]:
    if not 3 <= int(points) <= 501:
        raise ValueError("points_per_smile must be between 3 and 501.")
    limits = quote_frame(engine).groupby("days")["log_moneyness"].agg(["min", "max"])
    lo = float(limits["min"].max())
    hi = float(limits["max"].min())
    if lo > hi:
        raise ValueError("Quoted smiles do not have a common log-moneyness range.")
    return np.linspace(lo, hi, int(points)).astype(float).tolist()


def coordinates(
    engine: Any,
    *,
    days: Iterable[float] | None = None,
    strikes: Iterable[float] | None = None,
    log_moneyness: Iterable[float] | None = None,
    points_per_smile: int = 41,
) -> list[tuple[float, float, float, float]]:
    expiries = default_days(engine) if days is None else sorted(
        set(float(value) for value in days)
    )
    if not expiries or any(value <= 0 or not isfinite(value) for value in expiries):
        raise ValueError("days must contain positive finite values.")
    if strikes is not None and log_moneyness is not None:
        raise ValueError("Specify either strikes or log_moneyness, not both.")
    if strikes is not None:
        stocks = sorted(set(float(value) for value in strikes))
        if not stocks or any(value <= 0 or not isfinite(value) for value in stocks):
            raise ValueError("strikes must contain positive finite values.")
        result = []
        for day in expiries:
            forward = forward_at(engine, day)
            for strike in stocks:
                result.append((day, strike, float(np.log(strike / forward)), forward))
        return result
    if log_moneyness is None and len(expiries) == 1:
        frame = quote_frame(engine)
        k = frame.loc[frame.days == expiries[0], "log_moneyness"]
        if not k.empty:
            if not 3 <= int(points_per_smile) <= 501:
                raise ValueError("points_per_smile must be between 3 and 501.")
            log_moneyness = np.linspace(k.min(), k.max(), int(points_per_smile))
    money = (
        default_log_moneyness(engine, points_per_smile)
        if log_moneyness is None
        else sorted(set(float(value) for value in log_moneyness))
    )
    if not money or any(not isfinite(value) for value in money):
        raise ValueError("log_moneyness must contain finite values.")
    result = []
    for day in expiries:
        forward = forward_at(engine, day)
        for k in money:
            result.append((day, float(forward * np.exp(k)), k, forward))
    return result


def evaluate_grid(
    engine: Any,
    evaluator: Any,
    *,
    days: Iterable[float] | None = None,
    strikes: Iterable[float] | None = None,
    log_moneyness: Iterable[float] | None = None,
    points_per_smile: int = 41,
) -> list[dict[str, Any]]:
    rows = []
    for day, strike, k, forward in coordinates(
        engine,
        days=days,
        strikes=strikes,
        log_moneyness=log_moneyness,
        points_per_smile=points_per_smile,
    ):
        try:
            value = evaluator(float(day), float(strike))
            volatility = _finite_float(value)
            error = None
            if volatility is None:
                error = "The model has no finite volatility at this point."
            elif volatility <= 0:
                volatility = None
                error = "The model returned a non-positive volatility."
        except (ArithmeticError, LookupError, RuntimeError, ValueError) as exc:
            volatility, error = None, str(exc)
        rows.append(
            {
                "days": float(day),
                "strike": float(strike),
                "forward": float(forward),
                "log_moneyness": float(k),
                "volatility": volatility,
                "error": error,
            }
        )
    return rows


def surface_grid(
    engine: Any,
    model: str,
    *,
    parameters: Any = None,
    days: Iterable[float] | None = None,
    strikes: Iterable[float] | None = None,
    log_moneyness: Iterable[float] | None = None,
    points_per_smile: int = 41,
) -> list[dict[str, Any]]:
    if hasattr(engine, "vol_engine"):
        from .calibration import surface_grid as isolated_surface_grid

        return isolated_surface_grid(
            engine,
            model,
            parameters=parameters,
            days=days,
            strikes=strikes,
            log_moneyness=log_moneyness,
            points_per_smile=points_per_smile,
        )
    name = str(model).lower()
    if name == "svi":
        def evaluator(day, strike):
            return engine.get_svi_iv(day, strike)
    elif name == "linear":
        def evaluator(day, strike):
            return engine.interpolate_volsurface(day, strike)
    elif name == "heston":
        def evaluator(day, strike):
            return engine.get_heston_iv(day, strike, parameters)
    elif name in {"dupire", "local_vol"}:
        def evaluator(day, strike):
            return engine.dupire_vol(strike, day)
    elif name == "observed":
        def evaluator(day, strike):
            return observed_iv(engine, day, strike)
    else:
        raise ValueError(f"Unsupported volatility model: {model}")
    return evaluate_grid(
        engine,
        evaluator,
        days=days,
        strikes=strikes,
        log_moneyness=log_moneyness,
        points_per_smile=points_per_smile,
    )


def observed_iv(engine: Any, days: float, strike: float) -> float | None:
    frame = quote_frame(engine)
    expiry = frame.iloc[(frame.days.to_numpy(float) - days).abs().argmin()]
    smile = frame[frame.days == expiry.days].sort_values("log_moneyness")
    value = float(strike)
    if np.isclose(expiry.days, days) and np.isclose(
        smile.strike.to_numpy(float), value, rtol=0.0, atol=1e-9
    ).any():
        index = np.abs(smile.strike.to_numpy(float) - value).argmin()
        return float(smile.iloc[index].iv_mid)
    return None


def observed_rows(engine: Any) -> list[dict[str, Any]]:
    frame = quote_frame(engine).sort_values(["days", "log_moneyness"])
    columns = [
        "days",
        "strike",
        "forward",
        "log_moneyness",
        "iv_mid",
        "option_type",
    ]
    return json_value(frame[[column for column in columns if column in frame]])
