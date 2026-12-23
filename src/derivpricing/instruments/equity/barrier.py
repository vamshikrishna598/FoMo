"""Single-barrier European options under flat GBM. Zero rebate, ACT/365."""

from dataclasses import dataclass, replace
from math import exp, isfinite, log, sqrt

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.linalg import solve_banded
from scipy.special import log_ndtr, ndtr


@dataclass(frozen=True)
class MonteCarloResult:
    price: float
    standard_error: float
    paths: int

    @property
    def ci95(self):
        radius = 1.96 * self.standard_error
        return self.price - radius, self.price + radius


@dataclass(frozen=True)
class BarrierOption:
    strike: float
    days: int
    option_type: str
    barrier: float
    barrier_type: str = "down_out"
    already_hit: bool = False

    def __post_init__(self):
        if self.option_type not in ("call", "put"):
            raise ValueError("Use call or put.")
        if self.barrier_type not in ("down_out", "down_in", "up_out", "up_in"):
            raise ValueError("Use down_out, down_in, up_out or up_in.")
        if not all(map(isfinite, (self.strike, self.barrier, self.days))):
            raise ValueError("Contract inputs must be finite.")
        if min(self.strike, self.barrier) <= 0 or self.days < 0:
            raise ValueError("Require positive strike and barrier and nonnegative days.")

    @property
    def direction(self):
        # Signed log distance from the barrier is positive while alive.
        return 1 if self.barrier_type.startswith("down") else -1

    @property
    def knock_in(self):
        return self.barrier_type.endswith("in")

    def _hit(self, spot):
        return self.already_hit or self.direction * (spot - self.barrier) <= 0

    @staticmethod
    def _check(spot, rate, vol, q):
        if not all(map(isfinite, (spot, rate, vol, q))) or spot <= 0 or vol < 0:
            raise ValueError("Require finite inputs, positive spot and nonnegative volatility.")

    def _intrinsic(self, s):
        sign = 1 if self.option_type == "call" else -1
        return np.maximum(sign * (np.asarray(s) - self.strike), 0.0)

    def payoff(self, terminal_spot, hit):
        """hit records any earlier touch. The expiry price is also observed."""
        touched = np.logical_or(hit, self._hit(np.asarray(terminal_spot)))
        return self._intrinsic(terminal_spot) * (touched == self.knock_in)

    def _vanilla(self, s, r, v, q, t):
        if not t or not v:
            return float(exp(-r * t) * self._intrinsic(s * exp((r - q) * t)))
        sign = 1 if self.option_type == "call" else -1
        w = v * sqrt(t)
        d2 = (log(s / self.strike) + (r - q) * t) / w - w / 2
        return float(
            sign
            * (
                s * exp(-q * t) * ndtr(sign * (d2 + w))
                - self.strike * exp(-r * t) * ndtr(sign * d2)
            )
        )

    def price_analytic(self, spot, rate, vol, q=0.0):
        """Continuous monitoring via reflection of the log-price density."""
        self._check(spot, rate, vol, q)
        t = self.days / 365
        vanilla = self._vanilla(spot, rate, vol, q, t)
        if self._hit(spot):
            return vanilla if self.knock_in else 0.0
        if not t or not vol:
            end = spot * exp((rate - q) * t)
            return float(exp(-rate * t) * self.payoff(end, False))

        # Integrate the payoff only where it is ITM and the barrier is alive.
        d = self.direction
        sign = 1 if self.option_type == "call" else -1
        x = d * log(spot / self.barrier)
        k = d * log(self.strike / self.barrier)
        lo, hi = (max(0.0, k), np.inf) if sign * d > 0 else (0.0, k)
        if hi <= lo:
            return vanilla if self.knock_in else 0.0
        w = vol * sqrt(t)

        def surviving_mass(mu):
            # Normal interval probability minus its reflected image.
            def log_mass(start):
                a = (lo - start - mu * t) / w
                b = (hi - start - mu * t) / w
                if a > 0:
                    a, b = -b, -a
                u, v = log_ndtr(b), log_ndtr(a)
                if v >= u:
                    return -np.inf
                return u + log(-np.expm1(v - u))

            direct = log_mass(x)
            image = log_mass(-x) - 2 * mu * x / vol**2
            return max(0.0, exp(direct) - exp(image))

        cash = self.strike * exp(-rate * t) * surviving_mass(d * (rate - q - vol**2 / 2))
        asset = spot * exp(-q * t) * surviving_mass(d * (rate - q + vol**2 / 2))
        out = min(vanilla, max(0.0, sign * (asset - cash)))
        return vanilla - out if self.knock_in else out

    def price_mc(self, spot, rate, vol, paths=100_000, seed=42, steps=30, q=0.0, bridge=True):
        """Equal time steps. bridge=False observes only grid dates and inception."""
        self._check(spot, rate, vol, q)
        if (
            not all(isinstance(n, (int, np.integer)) for n in (steps, paths))
            or steps < 1
            or paths < 2
        ):
            raise ValueError("Use positive integer steps and at least two paths.")
        if not self.days or not vol:
            return MonteCarloResult(self.price_analytic(spot, rate, vol, q), 0.0, paths)
        t = self.days / 365
        dt = t / steps
        rng = np.random.default_rng(seed)
        x = np.full(paths, self.direction * log(spot / self.barrier))
        survival = np.full(paths, 0.0 if self._hit(spot) else 1.0)
        for _ in range(steps):
            y = x + self.direction * (
                (rate - q - vol**2 / 2) * dt + vol * sqrt(dt) * rng.standard_normal(paths)
            )
            if bridge:
                # Conditional no-touch probability given both log endpoints.
                product = np.maximum(x, 0.0) * np.maximum(y, 0.0)
                survival *= -np.expm1(-2 * product / (vol**2 * dt))
            else:
                survival *= y > 0
            x = y
        terminal = self.barrier * np.exp(self.direction * x)
        weight = 1 - survival if self.knock_in else survival
        pv = exp(-rate * t) * self._intrinsic(terminal) * weight
        return MonteCarloResult(float(pv.mean()), float(pv.std(ddof=1) / sqrt(paths)), paths)

    def price_pde(self, spot, rate, vol, space_steps=600, time_steps=400, q=0.0):
        """Crank-Nicolson on signed log distance. Zero absorbing boundary."""
        self._check(spot, rate, vol, q)
        if not all(isinstance(n, (int, np.integer)) and n >= 4 for n in (space_steps, time_steps)):
            raise ValueError("Use at least four steps on each axis.")
        if self._hit(spot) or not self.days or not vol:
            return self.price_analytic(spot, rate, vol, q)
        t = self.days / 365
        d = self.direction
        mu = d * (rate - q - vol**2 / 2)
        x = d * log(spot / self.barrier)
        k = d * log(self.strike / self.barrier)
        length = max(x, k) + abs(mu) * t + 8 * vol * sqrt(t)
        grid = np.linspace(0.0, length, space_steps + 1)
        stock = self.barrier * np.exp(d * grid)
        values = self._intrinsic(stock)
        values[0] = 0.0
        dx = length / space_steps
        dt = t / time_steps
        drift = mu / dx
        diffusion = max((vol / dx) ** 2, abs(drift))
        a, c = dt * (diffusion - drift) / 4, dt * (diffusion + drift) / 4
        b = a + c + rate * dt / 2
        matrix = np.zeros((3, space_steps - 1))
        matrix[0, 1:], matrix[1], matrix[2, :-1] = -c, 1 + b, -a
        # Two implicit half steps damp the initial jump at the barrier.
        for i in range(time_steps + 1):
            rhs = values[1:-1].copy()
            if i >= 2:
                rhs += a * values[:-2] - b * values[1:-1] + c * values[2:]
            tau = dt * (0.5 if i == 0 else i)
            values[-1] = self._vanilla(stock[-1], rate, vol, q, tau)
            rhs[-1] += c * values[-1]
            values[1:-1] = solve_banded((1, 1), matrix, rhs)
        vanilla = self._vanilla(spot, rate, vol, q, t)
        out = float(np.clip(CubicSpline(grid, values)(x), 0, vanilla))
        return vanilla - out if self.knock_in else out

    def price_from_market(
        self,
        market=None,
        ticker=None,
        engine="analytic",
        vol_model="svi",
        vol=None,
        paths=100_000,
        seed=42,
        steps=30,
        bridge=True,
        spot=None,
        rate=None,
        dividend_yield=None,
    ):
        from derivpricing.instruments.equity.market_adapter import (
            resolve_market,
            single_market_inputs,
        )

        market = resolve_market(market, ticker)
        spot, rate, volatility, q = single_market_inputs(
            market,
            self.days,
            strike=self.strike,
            vol_model=vol_model,
            vol=vol,
            spot=spot,
            rate=rate,
            dividend_yield=dividend_yield,
        )
        if engine == "analytic":
            return self.price_analytic(spot, rate, volatility, q)
        if engine == "mc":
            return self.price_mc(spot, rate, volatility, paths, seed, steps, q, bridge)
        if engine == "pde":
            return self.price_pde(spot, rate, volatility, q=q)
        raise ValueError("Barrier engine must be analytic, mc or pde")

    def greeks_from_market(
        self,
        market=None,
        ticker=None,
        vol_model="svi",
        vol=None,
        *,
        spot=None,
        rate=None,
        dividend_yield=None,
    ):
        from derivpricing.instruments.equity.market_adapter import (
            resolve_market,
            single_market_inputs,
        )

        market = resolve_market(market, ticker)
        spot, rate, volatility, q = single_market_inputs(
            market,
            self.days,
            strike=self.strike,
            vol_model=vol_model,
            vol=vol,
            spot=spot,
            rate=rate,
            dividend_yield=dividend_yield,
        )
        return self.greeks(spot, rate, volatility, q)

    def greeks(self, spot, rate, vol, q=0.0):
        """Continuous barrier, fixed volatility. Vega/point, theta/day, rho/bp."""
        self._check(spot, rate, vol, q)
        if vol <= 0.001 or self.days < 1:
            raise ValueError("Use vol > .001 and at least one day.")
        if not self.already_hit and spot == self.barrier:
            raise ValueError("At the trigger, set already_hit=True for post-touch risk.")
        h = spot * 0.001
        if not self._hit(spot):
            h = min(h, abs(spot - self.barrier) / 3)

        def price(s=spot, r=rate, v=vol):
            return self.price_analytic(s, r, v, q)

        base, up, down = price(), price(spot + h), price(spot - h)
        return dict(
            delta=(up - down) / (2 * h),
            gamma=(up - 2 * base + down) / h**2,
            vega=(price(v=vol + 0.001) - price(v=vol - 0.001)) * 5,
            theta=replace(self, days=self.days - 1).price_analytic(spot, rate, vol, q) - base,
            rho=(price(r=rate + 0.0001) - price(r=rate - 0.0001)) / 2,
        )
