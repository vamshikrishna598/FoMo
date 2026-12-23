"""Independent normalized forward-call PDE for local volatility diagnostics."""

import numpy as np
from scipy.linalg import solve_banded


def forward_call(grids, years, forward, strike, discount, *, size=4001, width=1.5,
                 wing_scale=1.0):
    """Solve C_t = sigma^2 (C_kk - C_k)/2 in log-forward strike k.

    Grids are equally spaced in time. Use two backward Euler half steps
    at startup, then Crank-Nicolson. Wing stresses taper over 0.05 log units.
    """
    k = np.linspace(-width, width, size)
    target = np.log(strike / forward)
    if not grids or abs(target) >= width or wing_scale <= 0 or size < 5:
        raise ValueError("Invalid grid, wing stress or strike outside the PDE domain")
    h = k[1] - k[0]
    dt = years / len(grids)
    c = np.maximum(1 - np.exp(k), 0.)
    bands = np.zeros((3, size))
    bands[1] = 1.
    for i, (nodes, vols) in enumerate(grids):
        v = np.interp(k[1:-1], nodes, vols)
        if wing_scale != 1.:
            distance = np.abs(k[1:-1] - np.clip(k[1:-1], nodes[0], nodes[-1]))
            v *= 1 + (wing_scale-1) * np.minimum(distance/.05, 1.)
        weight = .25 * dt * (v/h)**2
        lower = weight * (1 + h/2)
        upper = weight * (1 - h/2)
        bands[0, 2:] = -upper
        bands[1, 1:-1] = 1 + 2*weight
        bands[2, :-2] = -lower
        if i == 0:
            c = solve_banded((1, 1), bands, c)
        else:
            c[1:-1] += lower*(c[:-2]-c[1:-1]) + upper*(c[2:]-c[1:-1])
        c = solve_banded((1, 1), bands, c)
    return float(discount * forward * np.interp(target, k, c))
