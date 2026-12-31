"""Vectorized volatility research and smile analytics.

Volatilities are decimals, time is in years, and moneyness is
``log(strike / forward)`` unless noted otherwise.  The functions are
market-data agnostic and do not acquire or synthesize observations.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import exp
from typing import Callable, Iterable, Mapping, Sequence

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.optimize import brentq
from scipy.special import ndtr, ndtri

_FloatArray = NDArray[np.float64]


def _finite(name: str, value: ArrayLike) -> _FloatArray:
    result = np.asarray(value, dtype=float)
    if not np.all(np.isfinite(result)):
        raise ValueError(f"{name} must contain only finite values")
    return result


def _positive_scalar(name: str, value: float) -> float:
    result = float(value)
    if not np.isfinite(result) or result <= 0:
        raise ValueError(f"{name} must be positive and finite")
    return result


def log_returns(prices: ArrayLike, axis: int = -1) -> _FloatArray:
    """Return consecutive log returns along *axis*."""

    values = _finite("prices", prices)
    if values.ndim == 0:
        raise ValueError("prices must have at least one dimension")
    if np.any(values <= 0):
        raise ValueError("prices must be positive")
    if values.shape[axis] < 2:
        raise ValueError("prices must contain at least two observations")
    return np.diff(np.log(values), axis=axis)


def realized_variance(
    returns: ArrayLike,
    annualization: float = 252.0,
    *,
    axis: int = -1,
    demean: bool = False,
    ddof: int = 0,
) -> _FloatArray | float:
    """Compute annualized realized variance from log-return observations.

    By default this uses the standard sum-of-squares estimator, rather than
    applying a sample mean correction.  Set ``demean=True`` for a
    sample-style standard-deviation estimator.
    """

    values = _finite("returns", returns)
    scale = _positive_scalar("annualization", annualization)
    if values.ndim == 0:
        raise ValueError("returns must have at least one dimension")
    if not isinstance(ddof, (int, np.integer)) or ddof < 0:
        raise ValueError("ddof must be a nonnegative integer")
    observations = values.shape[axis]
    if observations <= ddof:
        raise ValueError("not enough return observations for the requested ddof")
    if demean:
        values = values - np.mean(values, axis=axis, keepdims=True)
    result = scale * np.sum(values * values, axis=axis) / (observations - ddof)
    return float(result) if np.ndim(result) == 0 else result


def realized_volatility(
    returns: ArrayLike,
    annualization: float = 252.0,
    *,
    axis: int = -1,
    demean: bool = False,
    ddof: int = 0,
) -> _FloatArray | float:
    """Compute annualized realized volatility from finite log returns."""

    variance = realized_variance(
        returns,
        annualization,
        axis=axis,
        demean=demean,
        ddof=ddof,
    )
    result = np.sqrt(variance)
    return float(result) if np.ndim(result) == 0 else np.asarray(result, dtype=float)


def realized_volatility_from_prices(
    prices: ArrayLike,
    annualization: float = 252.0,
    *,
    axis: int = -1,
    demean: bool = False,
    ddof: int = 0,
) -> _FloatArray | float:
    """Compute realized volatility from positive price observations."""

    return realized_volatility(
        log_returns(prices, axis=axis),
        annualization,
        axis=axis,
        demean=demean,
        ddof=ddof,
    )


def rolling_realized_volatility(
    returns: ArrayLike,
    window: int,
    annualization: float = 252.0,
    *,
    demean: bool = False,
    ddof: int = 0,
) -> _FloatArray:
    """Return all annualized realized volatilities for one rolling window."""

    values = _finite("returns", returns)
    if values.ndim != 1:
        raise ValueError("returns must be one-dimensional")
    if not isinstance(window, (int, np.integer)) or window <= 0:
        raise ValueError("window must be a positive integer")
    if window > values.size:
        raise ValueError("window cannot exceed the number of returns")
    if not isinstance(ddof, (int, np.integer)) or ddof < 0 or ddof >= window:
        raise ValueError("ddof must be nonnegative and smaller than window")
    windows = np.lib.stride_tricks.sliding_window_view(values, int(window))
    return np.asarray(
        realized_volatility(
            windows,
            annualization,
            axis=-1,
            demean=demean,
            ddof=ddof,
        ),
        dtype=float,
    )


def rolling_volatility_cone(
    returns: ArrayLike,
    windows: Iterable[int],
    annualization: float = 252.0,
    *,
    quantiles: Iterable[float] = (0.05, 0.25, 0.50, 0.75, 0.95),
    demean: bool = False,
    ddof: int = 0,
) -> _FloatArray:
    """Return a volatility cone with windows on rows and quantiles on columns."""

    values = _finite("returns", returns)
    if values.ndim != 1:
        raise ValueError("returns must be one-dimensional")
    requested_windows = np.asarray(list(windows))
    requested_quantiles = np.asarray(list(quantiles), dtype=float)
    if requested_windows.ndim != 1 or requested_windows.size == 0:
        raise ValueError("windows must be a nonempty one-dimensional sequence")
    if requested_quantiles.ndim != 1 or requested_quantiles.size == 0:
        raise ValueError("quantiles must be a nonempty one-dimensional sequence")
    if not np.all(np.isfinite(requested_quantiles)):
        raise ValueError("quantiles must be finite")
    if np.any((requested_quantiles < 0) | (requested_quantiles > 1)):
        raise ValueError("quantiles must lie in [0, 1]")
    if not np.issubdtype(requested_windows.dtype, np.integer):
        raise ValueError("windows must contain integers")
    if np.any(requested_windows <= 0):
        raise ValueError("windows must be positive")

    rows = []
    for window in requested_windows:
        if int(window) > values.size:
            raise ValueError("a cone window exceeds the number of returns")
        rolling = rolling_realized_volatility(
            values,
            int(window),
            annualization,
            demean=demean,
            ddof=ddof,
        )
        rows.append(np.quantile(rolling, requested_quantiles))
    return np.asarray(rows, dtype=float)


def _term_variance(expiries: ArrayLike, volatilities: ArrayLike) -> tuple[_FloatArray, _FloatArray]:
    times = _finite("expiries", expiries)
    vols = _finite("volatilities", volatilities)
    if times.ndim != 1 or vols.ndim != 1 or times.shape != vols.shape:
        raise ValueError("expiries and volatilities must be matching one-dimensional arrays")
    if times.size < 2:
        raise ValueError("at least two expiries are required")
    if np.any(times <= 0) or np.any(vols < 0):
        raise ValueError("expiries must be positive and volatilities nonnegative")
    if np.any(np.diff(times) <= 0):
        raise ValueError("expiries must be strictly increasing")
    return times, vols * vols * times


def forward_variance_matrix(
    expiries: ArrayLike,
    volatilities: ArrayLike,
    *,
    calendar_tolerance: float = 1e-12,
) -> _FloatArray:
    """Return annualized forward variance between each pair of expiries.

    The upper triangle ``[i, j]`` is the variance from expiry ``i`` to
    expiry ``j``.  The lower triangle and diagonal are undefined and contain
    ``NaN``.  Decreasing total variance raises rather than returning an
    economically invalid matrix.
    """

    tolerance = float(calendar_tolerance)
    if not np.isfinite(tolerance) or tolerance < 0:
        raise ValueError("calendar_tolerance must be finite and nonnegative")
    times, total_variance = _term_variance(expiries, volatilities)
    count = times.size
    matrix = np.full((count, count), np.nan, dtype=float)
    for start in range(count - 1):
        increments = total_variance[start + 1 :] - total_variance[start]
        if np.any(increments < -tolerance):
            raise ValueError("total variance decreases across expiries")
        forward = np.maximum(increments, 0.0) / (times[start + 1 :] - times[start])
        matrix[start, start + 1 :] = forward
    return matrix


def forward_volatility_matrix(
    expiries: ArrayLike,
    volatilities: ArrayLike,
    *,
    calendar_tolerance: float = 1e-12,
) -> _FloatArray:
    """Return the square root of :func:`forward_variance_matrix`."""

    return np.sqrt(
        forward_variance_matrix(
            expiries,
            volatilities,
            calendar_tolerance=calendar_tolerance,
        )
    )


@dataclass(frozen=True)
class SVIParameters:
    """Raw SVI total-variance parameters."""

    a: float
    b: float
    rho: float
    m: float
    sigma: float

    def __post_init__(self) -> None:
        if not np.all(np.isfinite(self.values)):
            raise ValueError("SVI parameters must be finite")
        if self.b < 0:
            raise ValueError("SVI b must be nonnegative")
        if not -1 < self.rho < 1:
            raise ValueError("SVI rho must lie strictly between -1 and 1")
        if self.sigma <= 0:
            raise ValueError("SVI sigma must be positive")
        if self.minimum_variance <= 0:
            raise ValueError("SVI parameters imply nonpositive total variance")

    @property
    def values(self) -> tuple[float, float, float, float, float]:
        return self.a, self.b, self.rho, self.m, self.sigma

    @property
    def minimum_variance(self) -> float:
        return float(self.a + self.b * self.sigma * np.sqrt(1 - self.rho**2))


SVIParams = SVIParameters


def _coerce_svi_parameters(
    parameters: SVIParameters
    | Mapping[str, float]
    | Sequence[float]
    | float,
    b: float | None = None,
    rho: float | None = None,
    m: float | None = None,
    sigma: float | None = None,
) -> SVIParameters:
    supplied = (b, rho, m, sigma)
    if any(value is not None for value in supplied):
        if any(value is None for value in supplied):
            raise ValueError("provide all of a, b, rho, m and sigma")
        return SVIParameters(float(parameters), *(float(value) for value in supplied))
    if isinstance(parameters, SVIParameters):
        return parameters
    if isinstance(parameters, Mapping):
        expected = ("a", "b", "rho", "m", "sigma")
        if not all(name in parameters for name in expected):
            raise ValueError("SVI parameter mapping is missing a required value")
        return SVIParameters(*(float(parameters[name]) for name in expected))
    if all(hasattr(parameters, name) for name in ("a", "b", "rho", "m", "sigma")):
        return SVIParameters(
            *(float(getattr(parameters, name)) for name in ("a", "b", "rho", "m", "sigma"))
        )
    values = np.asarray(parameters, dtype=float)
    if values.shape != (5,):
        raise ValueError("SVI parameters must be (a, b, rho, m, sigma)")
    return SVIParameters(*(float(value) for value in values))


def svi_total_variance(
    log_moneyness: ArrayLike,
    parameters: SVIParameters | Mapping[str, float] | Sequence[float] | float,
    b: float | None = None,
    rho: float | None = None,
    m: float | None = None,
    sigma: float | None = None,
) -> _FloatArray | float:
    """Evaluate raw SVI total variance in log-forward moneyness."""

    k = _finite("log_moneyness", log_moneyness)
    params = _coerce_svi_parameters(parameters, b, rho, m, sigma)
    x = k - params.m
    result = params.a + params.b * (params.rho * x + np.hypot(x, params.sigma))
    if np.any(result <= 0):
        raise ValueError("SVI total variance must be positive")
    return float(result) if np.ndim(result) == 0 else np.asarray(result, dtype=float)


def svi_implied_volatility(
    log_moneyness: ArrayLike,
    expiry: float,
    parameters: SVIParameters | Mapping[str, float] | Sequence[float] | float,
    b: float | None = None,
    rho: float | None = None,
    m: float | None = None,
    sigma: float | None = None,
) -> _FloatArray | float:
    """Convert raw SVI total variance to annualized implied volatility."""

    time = _positive_scalar("expiry", expiry)
    variance = svi_total_variance(log_moneyness, parameters, b, rho, m, sigma)
    result = np.sqrt(np.asarray(variance) / time)
    return float(result) if np.ndim(result) == 0 else np.asarray(result, dtype=float)


def _option_kind(option_type: str) -> str:
    kind = str(option_type).strip().lower()
    if kind not in {"call", "put"}:
        raise ValueError("option_type must be 'call' or 'put'")
    return kind


def forward_delta(
    strike: ArrayLike,
    forward: float,
    expiry: float,
    volatility: ArrayLike,
    option_type: str = "call",
) -> _FloatArray | float:
    """Black forward delta, undiscounted and signed (puts are negative)."""

    strikes = _finite("strike", strike)
    fwd = _positive_scalar("forward", forward)
    time = _positive_scalar("expiry", expiry)
    vols = _finite("volatility", volatility)
    kind = _option_kind(option_type)
    if np.any(strikes <= 0) or np.any(vols <= 0):
        raise ValueError("strike and volatility must be positive")
    d1 = (np.log(fwd / strikes) + 0.5 * vols * vols * time) / (vols * np.sqrt(time))
    result = ndtr(d1) if kind == "call" else -ndtr(-d1)
    return float(result) if np.ndim(result) == 0 else np.asarray(result, dtype=float)


def forward_delta_to_strike(
    delta: ArrayLike,
    forward: float,
    expiry: float,
    volatility: ArrayLike,
    option_type: str = "call",
) -> _FloatArray | float:
    """Invert signed Black forward delta to strike."""

    deltas = _finite("delta", delta)
    fwd = _positive_scalar("forward", forward)
    time = _positive_scalar("expiry", expiry)
    vols = _finite("volatility", volatility)
    kind = _option_kind(option_type)
    if np.any(vols <= 0):
        raise ValueError("volatility must be positive")
    if kind == "call":
        if np.any((deltas <= 0) | (deltas >= 1)):
            raise ValueError("call forward delta must lie strictly between 0 and 1")
        probability = deltas
    else:
        if np.any((deltas <= -1) | (deltas >= 0)):
            raise ValueError("put forward delta must lie strictly between -1 and 0")
        probability = -deltas
    total_vol = vols * np.sqrt(time)
    quantile = (-1 if kind == "call" else 1) * ndtri(probability)
    result = fwd * np.exp(quantile * total_vol + 0.5 * total_vol * total_vol)
    return float(result) if np.ndim(result) == 0 else np.asarray(result, dtype=float)


def strike_from_forward_delta(
    delta: ArrayLike,
    forward: float,
    expiry: float,
    volatility: ArrayLike,
    option_type: str = "call",
) -> _FloatArray | float:
    """Compatibility-friendly alias for :func:`forward_delta_to_strike`."""

    return forward_delta_to_strike(delta, forward, expiry, volatility, option_type)


def smile_delta_to_strike(
    delta: ArrayLike,
    forward: float,
    expiry: float,
    smile_volatility: Callable[[ArrayLike], ArrayLike],
    *,
    option_type: str = "call",
    log_moneyness_bounds: tuple[float, float] = (-3.0, 3.0),
) -> _FloatArray | float:
    """Solve a smile for strikes at target signed forward deltas.

    ``smile_volatility`` receives log-forward moneyness and must return
    annualized implied volatility.  Invalid or bracket-inaccessible targets
    raise rather than being extrapolated.
    """

    targets = np.atleast_1d(_finite("delta", delta))
    fwd = _positive_scalar("forward", forward)
    time = _positive_scalar("expiry", expiry)
    kind = _option_kind(option_type)
    lo, hi = (float(value) for value in log_moneyness_bounds)
    if not np.isfinite([lo, hi]).all() or lo >= hi:
        raise ValueError("log_moneyness_bounds must be finite and increasing")
    if kind == "call" and np.any((targets <= 0) | (targets >= 1)):
        raise ValueError("call forward delta must lie strictly between 0 and 1")
    if kind == "put" and np.any((targets <= -1) | (targets >= 0)):
        raise ValueError("put forward delta must lie strictly between -1 and 0")

    def residual(k: float, target: float) -> float:
        vol = _finite("smile volatility", smile_volatility(k))
        if np.ndim(vol) != 0 or float(vol) <= 0:
            raise ValueError("smile volatility must be a positive scalar")
        strike = fwd * exp(k)
        actual = forward_delta(strike, fwd, time, float(vol), kind)
        return float(actual) - target

    strikes = np.empty_like(targets, dtype=float)
    for index, target in enumerate(targets):
        left = residual(lo, float(target))
        right = residual(hi, float(target))
        if left * right > 0:
            raise ValueError("delta target is outside the smile moneyness bounds")
        if left == 0:
            log_strike = lo
        elif right == 0:
            log_strike = hi
        else:
            log_strike = brentq(residual, lo, hi, args=(float(target),), xtol=1e-12)
        strikes[index] = fwd * exp(log_strike)
    return float(strikes[0]) if np.ndim(delta) == 0 else strikes


def svi_delta_to_strike(
    delta: ArrayLike,
    forward: float,
    expiry: float,
    parameters: SVIParameters | Mapping[str, float] | Sequence[float] | float,
    b: float | None = None,
    rho: float | None = None,
    m: float | None = None,
    sigma: float | None = None,
    *,
    option_type: str = "call",
    log_moneyness_bounds: tuple[float, float] = (-3.0, 3.0),
) -> _FloatArray | float:
    """Find SVI smile strikes at signed forward deltas."""

    params = _coerce_svi_parameters(parameters, b, rho, m, sigma)

    def smile(k: ArrayLike) -> ArrayLike:
        return svi_implied_volatility(k, expiry, params)

    return smile_delta_to_strike(
        delta,
        forward,
        expiry,
        smile,
        option_type=option_type,
        log_moneyness_bounds=log_moneyness_bounds,
    )


def linear_smile_delta_to_strike(
    delta: ArrayLike,
    forward: float,
    expiry: float,
    log_moneyness: ArrayLike,
    implied_volatility: ArrayLike,
    *,
    option_type: str = "call",
    interpolation: str = "total_variance",
) -> _FloatArray | float:
    """Find delta strikes on a linearly interpolated observed smile.

    ``total_variance`` is the default and matches the existing
    :class:`volEngine` interpolation convention.  Use ``volatility`` for
    direct piecewise-linear interpolation of annualized IV.
    """

    nodes = _finite("log_moneyness", log_moneyness)
    vols = _finite("implied_volatility", implied_volatility)
    if nodes.ndim != 1 or vols.ndim != 1 or nodes.shape != vols.shape:
        raise ValueError("moneyness and volatility must be matching one-dimensional arrays")
    if nodes.size < 2 or np.any(vols <= 0) or np.any(np.diff(nodes) <= 0):
        raise ValueError("smile nodes must be increasing and volatilities positive")
    time = _positive_scalar("expiry", expiry)
    mode = str(interpolation).strip().lower()
    if mode not in {"total_variance", "volatility"}:
        raise ValueError("interpolation must be 'total_variance' or 'volatility'")
    variance_nodes = vols * vols * time

    def smile(k: ArrayLike) -> ArrayLike:
        values = np.asarray(k, dtype=float)
        if np.any((values < nodes[0]) | (values > nodes[-1])):
            raise ValueError("cannot extrapolate the linear smile")
        if mode == "total_variance":
            return np.sqrt(np.interp(values, nodes, variance_nodes) / time)
        return np.interp(values, nodes, vols)

    return smile_delta_to_strike(
        delta,
        forward,
        time,
        smile,
        option_type=option_type,
        log_moneyness_bounds=(float(nodes[0]), float(nodes[-1])),
    )


def risk_reversal(put_volatility: ArrayLike, call_volatility: ArrayLike) -> _FloatArray | float:
    """Return call-minus-put volatility (the standard RR quote)."""

    put = _finite("put_volatility", put_volatility)
    call = _finite("call_volatility", call_volatility)
    result = call - put
    return float(result) if np.ndim(result) == 0 else np.asarray(result, dtype=float)


def butterfly(
    put_volatility: ArrayLike,
    atm_volatility: ArrayLike,
    call_volatility: ArrayLike,
) -> _FloatArray | float:
    """Return the average wing volatility minus ATM volatility."""

    put = _finite("put_volatility", put_volatility)
    atm = _finite("atm_volatility", atm_volatility)
    call = _finite("call_volatility", call_volatility)
    result = 0.5 * (put + call) - atm
    return float(result) if np.ndim(result) == 0 else np.asarray(result, dtype=float)


rr = risk_reversal
bf = butterfly


def smile_skew(
    left_volatility: ArrayLike,
    right_volatility: ArrayLike,
    *,
    left_moneyness: float = -0.1,
    right_moneyness: float = 0.1,
) -> _FloatArray | float:
    """Return the finite-difference first derivative of the smile."""

    left = _finite("left_volatility", left_volatility)
    right = _finite("right_volatility", right_volatility)
    distance = float(right_moneyness) - float(left_moneyness)
    if not np.isfinite(distance) or distance == 0:
        raise ValueError("moneyness points must be finite and distinct")
    result = (right - left) / distance
    return float(result) if np.ndim(result) == 0 else np.asarray(result, dtype=float)


def smile_curvature(
    left_volatility: ArrayLike,
    center_volatility: ArrayLike,
    right_volatility: ArrayLike,
    *,
    width: float = 0.1,
) -> _FloatArray | float:
    """Return central smile curvature for equally spaced moneyness points."""

    left = _finite("left_volatility", left_volatility)
    center = _finite("center_volatility", center_volatility)
    right = _finite("right_volatility", right_volatility)
    step = float(width)
    if not np.isfinite(step) or step <= 0:
        raise ValueError("width must be positive and finite")
    result = (left - 2.0 * center + right) / (step * step)
    return float(result) if np.ndim(result) == 0 else np.asarray(result, dtype=float)


def risk_reversal_butterfly(
    put_volatility: ArrayLike,
    atm_volatility: ArrayLike,
    call_volatility: ArrayLike,
) -> tuple[_FloatArray | float, _FloatArray | float]:
    """Return risk reversal and butterfly quotes together."""

    return (
        risk_reversal(put_volatility, call_volatility),
        butterfly(put_volatility, atm_volatility, call_volatility),
    )


def skew(
    left_volatility: ArrayLike,
    right_volatility: ArrayLike,
    *,
    left_moneyness: float = -0.1,
    right_moneyness: float = 0.1,
) -> _FloatArray | float:
    """Alias for :func:`smile_skew`."""

    return smile_skew(left_volatility, right_volatility,
                       left_moneyness=left_moneyness, right_moneyness=right_moneyness)


def curvature(
    left_volatility: ArrayLike,
    center_volatility: ArrayLike,
    right_volatility: ArrayLike,
    *,
    width: float = 0.1,
) -> _FloatArray | float:
    """Alias for :func:`smile_curvature`."""

    return smile_curvature(left_volatility, center_volatility, right_volatility, width=width)


def svi_call_prices(
    strikes: ArrayLike,
    forward: float,
    expiry: float,
    parameters: SVIParameters | Mapping[str, float] | Sequence[float] | float,
    b: float | None = None,
    rho: float | None = None,
    m: float | None = None,
    sigma: float | None = None,
    *,
    risk_free_rate: float = 0.0,
) -> _FloatArray | float:
    """Price European calls from raw SVI using the Black forward formula."""

    k_strikes = _finite("strikes", strikes)
    fwd = _positive_scalar("forward", forward)
    time = _positive_scalar("expiry", expiry)
    rate = float(risk_free_rate)
    if np.any(k_strikes <= 0) or not np.isfinite(rate):
        raise ValueError("strikes must be positive and risk_free_rate finite")
    params = _coerce_svi_parameters(parameters, b, rho, m, sigma)
    vol = np.asarray(svi_implied_volatility(np.log(k_strikes / fwd), time, params))
    discount = exp(-rate * time)
    total_vol = vol * np.sqrt(time)
    d1 = (np.log(fwd / k_strikes) + 0.5 * total_vol * total_vol) / total_vol
    d2 = d1 - total_vol
    price = discount * (fwd * ndtr(d1) - k_strikes * ndtr(d2))
    return float(price) if np.ndim(price) == 0 else np.asarray(price, dtype=float)


def validate_call_price_grid(
    strikes: ArrayLike,
    prices: ArrayLike,
    *,
    forward: float,
    expiry: float,
    risk_free_rate: float = 0.0,
    tolerance: float = 1e-10,
) -> dict[str, object]:
    """Validate finite values, no-arbitrage bounds, monotonicity and convexity."""

    k = _finite("strikes", strikes)
    c = _finite("prices", prices)
    fwd = _positive_scalar("forward", forward)
    time = _positive_scalar("expiry", expiry)
    rate = float(risk_free_rate)
    tol = float(tolerance)
    if k.ndim != 1 or c.ndim != 1 or k.shape != c.shape or k.size < 3:
        raise ValueError("strike and price grids must match and contain at least three points")
    if np.any(k <= 0) or np.any(np.diff(k) <= 0):
        raise ValueError("strikes must be positive and strictly increasing")
    if not np.isfinite(rate) or not np.isfinite(tol) or tol < 0:
        raise ValueError("risk_free_rate and a nonnegative tolerance are required")
    discount = exp(-rate * time)
    lower = np.maximum(discount * (fwd - k), 0.0)
    upper = discount * fwd
    first = np.diff(c) / np.diff(k)
    second = 2 * np.diff(first) / (k[2:] - k[:-2])
    checks = {
        "finite": bool(np.all(np.isfinite(c))),
        "price_bounds": bool(np.all((c >= lower - tol) & (c <= upper + tol))),
        "monotone_nonincreasing": bool(np.all(first <= tol)),
        "vertical": bool(np.all(first >= -discount - tol)),
        "convex": bool(np.all(np.diff(first) >= -tol)),
        "minimum_price_slope": float(np.min(first)),
        "maximum_price_slope": float(np.max(first)),
        "minimum_curvature": float(np.min(second)),
        "valid": True,
    }
    checks["valid"] = bool(
        checks["finite"]
        and checks["price_bounds"]
        and checks["monotone_nonincreasing"]
        and checks["vertical"]
        and checks["convex"]
    )
    return checks


def risk_neutral_density_from_svi(
    strikes: ArrayLike,
    forward: float,
    expiry: float,
    parameters: SVIParameters | Mapping[str, float] | Sequence[float] | float,
    b: float | None = None,
    rho: float | None = None,
    m: float | None = None,
    sigma: float | None = None,
    *,
    risk_free_rate: float = 0.0,
    validate: bool = True,
    tolerance: float = 1e-10,
) -> _FloatArray:
    """Analytic Breeden–Litzenberger density for raw SVI, including both endpoints."""
    strikes = _finite("strikes", strikes)
    if (strikes.ndim != 1 or strikes.size < 5 or np.any(strikes <= 0)
            or np.any(np.diff(strikes) <= 0)):
        raise ValueError("strikes must be a positive increasing grid with at least five points")
    f = _positive_scalar("forward", forward)
    _positive_scalar("expiry", expiry)
    if not np.isfinite(risk_free_rate) or not np.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Invalid rate or tolerance")
    from .svi_guard import denominator

    params = _coerce_svi_parameters(parameters, b, rho, m, sigma)
    x = np.log(strikes / f)
    w = svi_total_variance(x, params)
    g = denominator(params.values, x)
    d2 = -x / np.sqrt(w) - np.sqrt(w) / 2
    density = g * np.exp(-0.5*d2**2) / (strikes*np.sqrt(2*np.pi*w))
    if validate and (not np.isfinite(density).all() or np.any(g < -tolerance)):
        raise ValueError("SVI implies a negative or nonfinite density")
    return density


def risk_neutral_density_from_call_prices(
    strikes: ArrayLike,
    call_prices: ArrayLike,
    *,
    expiry: float,
    forward: float | None = None,
    risk_free_rate: float = 0.0,
    validate: bool = True,
    tolerance: float = 1e-10,
) -> _FloatArray:
    """Estimate an undiscounted density from a finite call-price grid."""

    k = _finite("strikes", strikes)
    calls = _finite("call_prices", call_prices)
    time = _positive_scalar("expiry", expiry)
    rate = float(risk_free_rate)
    if k.ndim != 1 or calls.ndim != 1 or k.shape != calls.shape or k.size < 5:
        raise ValueError("strikes and call_prices must be matching grids")
    if np.any(k <= 0) or np.any(np.diff(k) <= 0):
        raise ValueError("strikes must be positive and strictly increasing")
    if not np.isfinite(rate):
        raise ValueError("risk_free_rate must be finite")
    if validate and forward is not None:
        checks = validate_call_price_grid(
            k,
            calls,
            forward=forward,
            expiry=time,
            risk_free_rate=rate,
            tolerance=tolerance,
        )
        if not checks["valid"]:
            raise ValueError("call grid violates static no-arbitrage constraints")
    density = np.gradient(np.gradient(calls, k, edge_order=2), k, edge_order=2)
    density *= exp(rate * time)
    if validate and np.any(density < -float(tolerance)):
        raise ValueError("call prices imply a negative risk-neutral density")
    return np.asarray(density, dtype=float)


def svi_arbitrage_checks(
    log_moneyness: ArrayLike,
    parameters: SVIParameters | Mapping[str, float] | Sequence[float] | float,
    b: float | None = None,
    rho: float | None = None,
    m: float | None = None,
    sigma: float | None = None,
    *,
    tolerance: float = 1e-10,
) -> dict[str, object]:
    """Check raw-SVI positivity and the finite-grid butterfly condition."""

    k = _finite("log_moneyness", log_moneyness)
    tol = float(tolerance)
    if k.ndim != 1 or k.size < 3 or np.any(np.diff(k) <= 0):
        raise ValueError("log_moneyness must be a strictly increasing grid")
    if not np.isfinite(tol) or tol < 0:
        raise ValueError("tolerance must be finite and nonnegative")
    params = _coerce_svi_parameters(parameters, b, rho, m, sigma)
    x = k - params.m
    root = np.hypot(x, params.sigma)
    w = np.asarray(svi_total_variance(k, params))
    dw = params.b * (params.rho + x / root)
    d2w = params.b * params.sigma**2 / root**3
    denominator = (
        (1.0 - k * dw / (2.0 * w)) ** 2
        - 0.25 * dw * dw * (1.0 / w + 0.25)
        + 0.5 * d2w
    )
    minimum = float(np.min(denominator))
    checks = {
        "finite": bool(np.all(np.isfinite(np.r_[k, w, dw, d2w, denominator]))),
        "positive_variance": bool(np.all(w > tol)),
        "butterfly": bool(np.all(denominator >= -tol)),
        "minimum_g": minimum,
        "valid": False,
    }
    checks["valid"] = bool(checks["finite"] and checks["positive_variance"] and checks["butterfly"])
    return checks


def validate_svi_arbitrage(
    log_moneyness: ArrayLike,
    parameters: SVIParameters | Mapping[str, float] | Sequence[float] | float,
    b: float | None = None,
    rho: float | None = None,
    m: float | None = None,
    sigma: float | None = None,
    *,
    tolerance: float = 1e-10,
) -> dict[str, object]:
    """Raise on an invalid finite-grid SVI smile and otherwise return checks."""

    checks = svi_arbitrage_checks(
        log_moneyness, parameters, b, rho, m, sigma, tolerance=tolerance
    )
    if not checks["valid"]:
        raise ValueError("SVI smile violates static no-arbitrage constraints")
    return checks


def validate_svi_surface_calendar(
    expiries: ArrayLike,
    parameters: Sequence[SVIParameters | Mapping[str, float] | Sequence[float]],
    log_moneyness: ArrayLike,
    *,
    tolerance: float = 1e-12,
) -> dict[str, object]:
    """Check increasing SVI total variance at common log moneyness."""

    times = _finite("expiries", expiries)
    grid = _finite("log_moneyness", log_moneyness)
    smiles = list(parameters)
    tol = float(tolerance)
    if times.ndim != 1 or grid.ndim != 1 or len(smiles) != times.size:
        raise ValueError("expiries, parameters and one-dimensional moneyness must align")
    if times.size < 2 or np.any(times <= 0) or grid.size < 1 or np.any(np.diff(times) <= 0):
        raise ValueError("expiries must be strictly increasing and contain at least two values")
    if not np.isfinite(tol) or tol < 0:
        raise ValueError("tolerance must be finite and nonnegative")
    total_variance = np.vstack(
        [np.asarray(svi_total_variance(grid, _coerce_svi_parameters(params))) for params in smiles]
    )
    increments = np.diff(total_variance, axis=0)
    valid = bool(np.all(increments >= -tol))
    return {
        "finite": bool(np.all(np.isfinite(total_variance))),
        "calendar": valid,
        "minimum_increment": float(np.min(increments)),
        "valid": valid and bool(np.all(np.isfinite(total_variance))),
    }


vectorized_realized_volatility = realized_volatility
volatility_cone = rolling_volatility_cone
svi_variance = svi_total_variance
svi_volatility = svi_implied_volatility
linear_delta_to_strike = linear_smile_delta_to_strike
smile_risk_reversal = risk_reversal
smile_butterfly = butterfly
svi_risk_neutral_density = risk_neutral_density_from_svi
delta_to_strike = forward_delta_to_strike


__all__ = [
    "SVIParameters",
    "SVIParams",
    "bf",
    "butterfly",
    "curvature",
    "delta_to_strike",
    "forward_delta",
    "forward_delta_to_strike",
    "forward_variance_matrix",
    "forward_volatility_matrix",
    "linear_delta_to_strike",
    "linear_smile_delta_to_strike",
    "log_returns",
    "realized_variance",
    "realized_volatility",
    "realized_volatility_from_prices",
    "risk_neutral_density_from_call_prices",
    "risk_neutral_density_from_svi",
    "risk_reversal",
    "risk_reversal_butterfly",
    "rolling_realized_volatility",
    "rolling_volatility_cone",
    "rr",
    "skew",
    "smile_butterfly",
    "smile_curvature",
    "smile_delta_to_strike",
    "smile_risk_reversal",
    "smile_skew",
    "strike_from_forward_delta",
    "svi_arbitrage_checks",
    "svi_call_prices",
    "svi_delta_to_strike",
    "svi_implied_volatility",
    "svi_risk_neutral_density",
    "svi_total_variance",
    "svi_variance",
    "svi_volatility",
    "validate_call_price_grid",
    "validate_svi_arbitrage",
    "validate_svi_surface_calendar",
    "vectorized_realized_volatility",
    "volatility_cone",
]
