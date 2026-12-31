"""Local total-variance interpolation with a screened strike and maturity domain."""

from math import log, sqrt

import numpy as np
from scipy.interpolate import CubicSpline, make_smoothing_spline


def local_smile(training, days):
    # Choose the least smoothing that passes on the training interval alone.
    for lam in (0.0, 1e-9, 1e-8, 1e-7, 1e-6, 1e-5, 1e-4):
        lookup = _candidate(training, days, lam)
        if lookup is not None:
            return lookup
    return None


def _candidate(training, days, lam):
    left = training.loc[training.days < days, "days"].max()
    right = training.loc[training.days > days, "days"].min()
    if not 0 < left < days < right:
        return None
    smiles = []
    forwards = []
    for d in (left, right):
        g = training[training.days == d].sort_values("log_moneyness")
        if len(g) < 5:
            return None
        y = g.total_variance.to_numpy()
        if lam:
            y = make_smoothing_spline(g.log_moneyness.to_numpy(), y, lam=lam)(g.log_moneyness)
        smiles.append(CubicSpline(g.log_moneyness, y, bc_type="natural", extrapolate=False))
        forwards.append(log(g.forward.iloc[0]))
    low = max(s.x[0] for s in smiles)
    high = min(s.x[-1] for s in smiles)
    if low >= high:
        return None
    k = np.unique(np.clip(np.r_[np.linspace(low, high, 1001), smiles[0].x, smiles[1].x], low, high))
    a, b = [np.array([s(k, i) for i in range(3)]) for s in smiles]
    if np.any(a[0] <= 0) or np.any(b[0] < a[0]):
        return None
    u = (days - left) / (right - left)
    for weight in np.r_[np.linspace(0, 1, 21), u]:
        w, v, c = (1 - weight) * a + weight * b
        density = (1 - k * v / (2 * w)) ** 2 - v * v / 4 * (1 / w + 0.25) + c / 2
        if not np.all(np.isfinite(density) & (density > 0)):
            return None

    def lookup(strike):
        x = log(strike) - ((1 - u) * forwards[0] + u * forwards[1])
        if not low <= x <= high:
            return None
        return sqrt(365 * ((1 - u) * smiles[0](x) + u * smiles[1](x)) / days)

    return lookup
