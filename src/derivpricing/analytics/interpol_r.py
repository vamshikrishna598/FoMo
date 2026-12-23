import re

import numpy as np

from derivpricing.marketdata import rates as r


def interpolate_rate_curve(rate_curve, days):
    """Interpolate a supplied tenor curve without fetching market data."""
    days = float(days)
    if isinstance(rate_curve, dict):
        tenor_values = list(rate_curve.items())
    elif hasattr(rate_curve, "empty"):
        if rate_curve.empty:
            raise ValueError("No interest-rate curve is available")
        tenor_values = list(rate_curve.iloc[-1].items())
    else:
        raise TypeError("rate_curve must be a dict or pandas DataFrame")

    points = []
    days_per_unit = {
        "m": 365 / 12,
        "mo": 365 / 12,
        "month": 365 / 12,
        "y": 365,
        "yr": 365,
        "year": 365,
    }
    for tenor, rate in tenor_values:
        match = re.fullmatch(
            r"\s*(\d+(?:\.\d+)?)\s*(m|mo|month|y|yr|year)\s*",
            str(tenor).strip().lower(),
        )
        if match is None:
            continue
        try:
            unit = match.group(2)
            points.append(
                (float(match.group(1)) * days_per_unit[unit], float(rate))
            )
        except (KeyError, TypeError, ValueError):
            continue
    if not points:
        raise ValueError("No valid tenor/rate points are available")

    points.sort()
    tenor_days = np.asarray([point[0] for point in points], dtype=float)
    quoted_rates = np.asarray([point[1] for point in points], dtype=float)
    if not np.isfinite(quoted_rates).all():
        raise ValueError("Interest-rate curve contains non-finite values")
    extrapolated = days < tenor_days[0] or days > tenor_days[-1]
    if days <= tenor_days[0]:
        rate = quoted_rates[0]
    elif days >= tenor_days[-1]:
        rate = quoted_rates[-1]
    else:
        rate = float(np.interp(days, tenor_days, quoted_rates))
    return float(rate), bool(extrapolated)


def interpolate_rates(days):
    """Linearly interpolate quoted rates"""
    rates = r.fetch_treasury_yield_curve(5).iloc[-1]
    days_per_unit = {"mo": 365 / 12, "month": 365 / 12, "yr": 365}
    points = []

    for tenor, rate in rates.items():
        amount, unit = tenor.lower().split()       
        tenor_days = float(amount) * days_per_unit[unit]
        points.append((tenor_days, float(rate)))

    tenor_days, quoted_rates = zip(*sorted(points))
    if not tenor_days[0] <= days:
        import warnings

        warnings.warn(
            f"Interest rate extrapolated to {days:g} days before the first tenor.",
            RuntimeWarning,
            stacklevel=2,
        )
        return quoted_rates[0]
    elif days >= tenor_days[-1]:
        import warnings

        warnings.warn(
            f"Interest rate extrapolated to {days:g} days after the last tenor.",
            RuntimeWarning,
            stacklevel=2,
        )
        return quoted_rates[-1]

    return float(np.interp(days, tenor_days, quoted_rates))