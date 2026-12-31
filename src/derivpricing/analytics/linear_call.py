"""Convex linear fallback for pricing. Raw total-variance interpolation remains diagnostic."""

import numpy as np
from scipy.special import ndtr

from .volatility_research import validate_call_price_grid


def call_slice(group):
    frame = group.sort_values("log_moneyness")
    k = frame.log_moneyness.to_numpy(float)
    w = frame.total_variance.to_numpy(float)
    if len(k) < 2 or np.any(w <= 0) or not np.isfinite(w).all():
        raise ValueError("Insufficient or invalid volatility quotes")
    x = np.exp(k)
    z = np.sqrt(w)
    d = -k / z + z / 2
    y = ndtr(d) - x * ndtr(d - z)
    # Include the known zero-strike intercept when testing the first slope.
    if len(k) >= 3:
        checks = validate_call_price_grid(x, y, forward=1.0, expiry=1.0)
        if not checks["valid"]:
            raise ValueError("Unsafe linear price slice. Check quotes or use a screened SVI fit.")
    slope = np.diff(np.r_[1.0, y]) / np.diff(np.r_[0.0, x])
    if (
        not np.isfinite(slope).all()
        or np.any(slope < -1 - 1e-10)
        or np.any(slope > 1e-10)
        or np.any(np.diff(slope) < -1e-10)
    ):
        raise ValueError("Unsafe linear call slopes")
    return x, y, float(frame.forward.iloc[0])


def pricing_iv(engine, days, strike):
    """Interpolate forward-normalized calls. Decline crossed or nonconvex inputs."""
    df = engine.vols_df
    dates = np.sort(df.days.unique())
    if not len(dates) or not dates[0] <= days <= dates[-1] or strike <= 0:
        return None
    left, right = dates[dates <= days][-1], dates[dates >= days][0]
    parts = [call_slice(df[df.days == d]) for d in np.unique([left, right])]
    x, y, f = parts[0]
    v, z, g = parts[-1]
    u = (days - left) / (right - left) if right > left else 0.0
    target = strike / (f * (g / f) ** u)
    low, high = max(x[0], v[0]), min(x[-1], v[-1])
    if target < low - 1e-12 or target > high + 1e-12:
        return None
    # Linear call differences attain extrema at the combined knots.
    knots = np.union1d(x, v)
    knots = knots[(knots >= low) & (knots <= high)]
    if np.any(np.interp(knots, v, z) < np.interp(knots, x, y) - 1e-12):
        raise ValueError("Linear call surfaces cross in maturity")
    price = (1 - u) * np.interp(target, x, y) + u * np.interp(target, v, z)
    return engine.implied_volatility(
        1.0, float(target), float(days / 365), "call", float(price), 0.0
    )
