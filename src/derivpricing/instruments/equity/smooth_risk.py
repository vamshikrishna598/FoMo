"""Deterministic two-name valuation for stable finite-difference sensitivities."""

from math import exp, log, pi, sqrt

import numpy as np
from scipy.fft import irfft2, rfft2
from scipy.special import ndtr


def basket_value(weights, strike, side, days, spots, vols, rate, yields, rho):
    """Integrate the common log shock analytically and the residual by quadrature."""
    from scipy.integrate import quad

    if days == 0:
        return max((1 if side == "call" else -1) * (np.dot(weights, spots) - strike), 0.0)
    t = days / 365
    u, v = vols * sqrt(t)
    a, b = weights * spots * np.exp((rate - yields) * t - 0.5 * vols**2 * t)
    distance = sqrt((u - v) ** 2 + 2 * u * v * (1 - rho))
    x = u * (u - v * rho) / distance
    y = x - distance
    width = u * v * sqrt(1 - rho * rho) / distance
    sign = 1 if side == "call" else -1

    def integrand(z):
        f = (a * exp(x * z) + b * exp(y * z)) * exp(0.5 * width**2)
        d = log(f / strike) / width + 0.5 * width
        return exp(-0.5 * z * z) * sign * (f * ndtr(sign * d) - strike * ndtr(sign * (d - width)))

    bound = 10 + max(abs(x), abs(y))
    value, _ = quad(integrand, -bound, bound, epsabs=1e-10, epsrel=1e-10, limit=160)
    return exp(-rate * t) * value / sqrt(2 * pi)


def _above(grid, level):
    """Half-line integral weights, including the fractional boundary cell."""
    index = grid.searchsorted(level)
    weights = (grid >= level).astype(float)
    if 1 <= index < len(grid) - 2:
        # Integrate a local cubic from the barrier to the next node, then
        # apply the Euler-Maclaurin correction to the remaining half-line.
        d = (grid[index] - level) / (grid[1] - grid[0])
        moments = np.array([d - 0.5, -d * d / 2 - 1 / 12, d**3 / 3, -(d**4) / 4])
        weights[index - 1 : index + 3] += np.linalg.solve(
            np.vander([-1.0, 0.0, 1.0, 2.0], increasing=True).T, moments
        )
    return weights


class NoteGrid:
    """Forward density solver for two-name notes with maturity-only knock-in.

    Hold the log grid fixed for all bumps. Propagate probability and unpaid
    coupon mass separately. The Gaussian transition is applied in Fourier space.
    """

    def __init__(self, note, spots, vols, rho, rate, yields, bump, size=320):
        self.note = note
        self.rho = rho
        self.dt = np.diff(np.r_[0, note.observation_days]) / 365
        horizon = self.dt.sum()
        self.initial = np.array(note.initial_spots)
        self.center = np.log(spots / self.initial)
        half = 9 * (vols + 0.01) * sqrt(horizon) + abs(rate - yields - 0.5 * vols**2) * horizon
        half += -log(1 - bump) + (0.01 * vols + 0.0011) * horizon
        self.h = 2 * half / size
        self.resolved = (
            min(vols) > 0.01
            and np.min((vols - 0.01) * sqrt(self.dt.min() * (1 - abs(rho))) / self.h) > 1.9
        )
        self.grids = [m + h * (np.arange(size) - size // 2) for m, h in zip(self.center, self.h)]
        self.fx = 2 * pi * np.fft.fftfreq(size, self.h[0])[:, None]
        self.fy = 2 * pi * np.fft.rfftfreq(size, self.h[1])[None, :]
        self.gates = {}

    def above(self, ratio):
        if ratio not in self.gates:
            self.gates[ratio] = np.outer(*[_above(grid, log(ratio)) for grid in self.grids])
        return self.gates[ratio]

    def value(self, spots, vols, rate, yields):
        note = self.note
        drift = rate - yields - 0.5 * vols**2
        a, b = self.fx * vols[0], self.fy * vols[1]
        generator = -0.5 * (a * a + b * b + 2 * self.rho * a * b) - 1j * (
            self.fx * drift[0] + self.fy * drift[1]
        )
        shift = np.log(spots / self.initial) - self.center
        phase = np.exp(-1j * (self.fx * shift[0] + self.fy * shift[1]))
        eligible = self.above(note.coupon_barrier)
        pv = 0.0
        transitions = {}
        for i, dt in enumerate(self.dt):
            if dt not in transitions:
                transitions[dt] = np.exp(dt * generator)
            kernel = transitions[dt]
            if i == 0:
                alive = np.fft.fftshift(irfft2(phase * kernel))
                owed = alive * note.missed_coupons
            else:
                alive = irfft2(rfft2(alive) * kernel)
                if note.memory:
                    owed = irfft2(rfft2(owed) * kernel)
            df = exp(-rate * note.observation_days[i] / 365)
            units = alive + owed if note.memory else alive
            pv += df * note.coupon * np.sum(units * eligible)
            if i == len(self.dt) - 1:
                worst = np.minimum(self.grids[0][:, None], self.grids[1][None, :])
                loss = (1 - self.above(min(1.0, note.knock_in))) * (-np.expm1(np.minimum(worst, 0)))
                pv += df * np.sum(alive * (1 - loss))
            else:
                call = self.above(note.call_barrier[i]) if i + 1 >= note.first_call else 0.0
                pv += df * np.sum(alive * call)
                alive = alive * (1 - call)
                if note.memory:
                    # Joint continuation is the complement of the lower barrier.
                    gate = (
                        min(note.coupon_barrier, note.call_barrier[i])
                        if i + 1 >= note.first_call
                        else note.coupon_barrier
                    )
                    owed = units * (1 - self.above(gate))
        return float(pv * note.notional)
