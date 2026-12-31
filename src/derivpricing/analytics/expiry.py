"""Interpolation with a single scheduled announcement, expressed in calendar days."""

from math import isfinite


def variance_weight(left, right, t, first, last, event_day=None):
    """Use one nondecreasing clock across every strike in a maturity bracket.

    first and last are total ATM variances. Assign only the excess over
    continuation of the left average variance rate to the announcement.
    This reparametrizes an already screened SVI blend without changing its
    set of possible smiles. Forward carry always runs on calendar time.
    """
    if not all(map(isfinite, (left, right, t, first, last))) or not (
        0 < left < right and left <= t <= right and 0 < first <= last + 1e-12
    ):
        raise ValueError("Invalid variance bracket")
    u = (t - left) / (right - left)
    if event_day is None:
        return u
    if not isfinite(event_day) or event_day <= 0:
        raise ValueError("Invalid event time")
    if not left < event_day <= right or last <= first:
        return u
    fraction = max(0.0, 1 - (right - left) * first / (left * (last - first)))
    return (1 - fraction) * u + fraction * float(t >= event_day)
