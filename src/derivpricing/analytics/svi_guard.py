"""Bounds for the Dupire denominator of linearly interpolated raw SVI."""

from functools import lru_cache

import numpy as np

MARGIN = 0.01


def derivatives(p, k):
    a, b, rho, m, s = p
    x = k - m
    h = np.hypot(x, s)
    return np.array([a + b * (rho*x + h), b * (rho + x/h), b*s*s/h**3])


def denominator(p, k):
    w, v, c = derivatives(p, k)
    return (1 - k*v/(2*w))**2 - v*v/4 * (1/w + .25) + c/2


def _bounds(p, lo, hi):
    """Upper bounds for k w'/2w and the slope penalty, lower bound for w''."""
    _, _, rho, m, s = p
    w = derivatives(p, np.clip(m - rho*s/np.sqrt(1-rho*rho), lo, hi))[0]
    _, vl, cl = derivatives(p, lo)
    _, vr, cr = derivatives(p, hi)
    # Slopes increase, curvature is unimodal, and w is convex.
    ratio = np.maximum(0, np.maximum(lo*vl, hi*vr)) / (2*w)
    penalty = np.maximum(vl*vl, vr*vr) * (1/w + .25) / 4
    return ratio, penalty, np.minimum(cl, cr)


def safe_interval(p, low, high, previous=None, short=False):
    """Check all strikes and time fractions by subdividing inconclusive cells.

    For a positive linear blend of variances the slope/variance ratio lies
    between endpoint ratios. The penalty is convex in (w, w'), so its chord
    is an upper bound. At the short end w scales from zero and the limiting
    ratio is unchanged. Fail closed when refinement cannot establish the margin.
    """
    edges = np.linspace(low, high, 129)
    lo, hi = edges[:-1], edges[1:]
    for _ in range(9):
        r, penalty, curvature = _bounds(p, lo, hi)
        extra = curvature/2 - penalty
        if previous is not None:
            other, cost, second = _bounds(previous, lo, hi)
            r = np.maximum(r, other)
            extra = np.minimum(extra, second/2 - cost)
        elif short:
            extra = np.minimum(extra, 0)
        lower = np.maximum(0, 1-r)**2 + extra
        mask = ~(lower >= MARGIN)
        if not mask.any():
            return True
        if mask.sum() > 512:
            return False
        a, b = lo[mask], hi[mask]
        mid = (a+b)/2
        lo, hi = np.r_[a, mid], np.r_[mid, b]
    return False

@lru_cache(maxsize=256)
def safe_extension(first, last, low, high, fraction):
    """Screen the whole requested extrapolated slice, including narrow SVI vertices."""
    nodes = [np.linspace(low, high, 1025)]
    for _, _, _, m, sigma in (first, last):
        offsets = sigma * np.geomspace(.01, 1000, 80)
        nodes.append(np.clip(np.r_[m, m-offsets, m+offsets], low, high))
    k = np.unique(np.concatenate(nodes))
    left, right = derivatives(first, k), derivatives(last, k)
    w, slope, curvature = right + fraction * (right - left)
    if np.any(right[0] < left[0] - 1e-12) or np.any(w <= 0):
        return False
    g = (1-k*slope/(2*w))**2 - slope**2/4*(1/w+.25) + curvature/2
    return bool(np.all(np.isfinite(g) & (g >= 0)))
