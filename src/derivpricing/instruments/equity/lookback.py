"""European full-period lookbacks. Flat GBM, ACT/365, continuous dividend yield."""

from dataclasses import dataclass, replace
from math import exp, expm1, isfinite, log, pi, sqrt

import numpy as np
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
class LookbackOption:
    strike: float | None  # None means floating strike
    days: int
    option_type: str
    historical_extreme: float | None = None  # high or low before today's observation

    def __post_init__(self):
        if self.option_type not in ("call", "put"):
            raise ValueError("Use call or put.")
        if not isfinite(self.days) or self.days < 0:
            raise ValueError("Days must be finite and nonnegative.")
        for x in (self.strike, self.historical_extreme):
            if x is not None and (not isfinite(x) or x <= 0):
                raise ValueError("Strike and past extreme must be positive when supplied.")

    @property
    def uses_high(self):
        return (self.option_type == "call") == (self.strike is not None)

    def _observe(self, spot):
        if self.historical_extreme is None:
            return spot
        return (max if self.uses_high else min)(spot, self.historical_extreme)

    @staticmethod
    def _check(spot, rate, vol, q):
        if not all(map(isfinite, (spot, rate, vol, q))) or spot <= 0 or vol < 0:
            raise ValueError("Use finite inputs, positive spot and nonnegative volatility.")

    def payoff(self, terminal_spot, running_extreme):
        """Include the terminal observation in the supplied running high or low."""
        s = np.asarray(terminal_spot)
        extreme = (np.maximum if self.uses_high else np.minimum)(running_extreme, s)
        sign = 1 if self.option_type == "call" else -1
        if self.strike is None:
            return sign * (s - extreme)
        return np.maximum(sign * (extreme - self.strike), 0.0)

    def price_analytic(self, spot, rate, vol, q=0.0):
        """Continuous monitoring. Integrate the reflected log-maximum distribution."""
        self._check(spot, rate, vol, q)
        t = self.days / 365
        df = exp(-rate * t)
        start = self._observe(spot)
        forward = spot * exp((rate - q) * t)
        if not t or not vol:
            return float(df * self.payoff(forward, start))

        # The low of log(S) is the negative high of -log(S).
        d = 1 if self.uses_high else -1
        if self.strike is None:
            threshold = start
            base = d * (start - forward)
        else:
            threshold = (max if self.uses_high else min)(start, self.strike)
            base = max(d * (start - self.strike), 0.0)
        a = d * log(threshold / spot)
        w = vol * sqrt(t)
        m = d * (rate - q - vol**2 / 2) * t

        def tail(c, mean):
            # Integral from a to infinity of exp(c*x)*N((mean-x)/w) dx.
            z = (mean - a) / w
            if abs(c) * max(w, abs(mean), abs(a)) < 1e-8:
                return (mean - a) * ndtr(z) + w * exp(-z * z / 2) / sqrt(2 * pi)
            # Both exponential moments share the same forward factor.
            u = (rate - q) * t + log_ndtr(z + c * w)
            v = c * a + log_ndtr(z)
            return exp(max(u, v)) * (-expm1(-abs(u - v))) / abs(c)

        extra = tail(d, m) + tail(2 * d * (rate - q) / vol**2, -m)
        return float(df * max(0.0, base + spot * extra))

    def price_mc(self, spot, rate, vol, paths=100_000, seed=42, steps=30, q=0.0, bridge=True):
        """Sample the relevant log extreme conditional on each pair of endpoints."""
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
        normals, extrema = [np.random.default_rng(s) for s in np.random.SeedSequence(seed).spawn(2)]
        d = 1 if self.uses_high else -1
        x = np.zeros(paths)
        best = np.full(paths, d * log(self._observe(spot) / spot))
        for _ in range(steps):
            y = x + d * (
                (rate - q - vol**2 / 2) * dt + vol * sqrt(dt) * normals.standard_normal(paths)
            )
            if bridge:
                e = extrema.exponential(size=paths)
                peak = (x + y + np.sqrt((x - y) ** 2 + 2 * vol**2 * dt * e)) / 2
            else:
                peak = y
            best = np.maximum(best, peak)
            x = y
        terminal = spot * np.exp(d * x)
        extreme = spot * np.exp(d * best)
        pv = exp(-rate * t) * self.payoff(terminal, extreme)
        return MonteCarloResult(float(pv.mean()), float(pv.std(ddof=1) / sqrt(paths)), paths)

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
        raise ValueError("Lookback engine must be analytic or mc")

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
        """Continuous monitoring. Lock today's extreme before bumping spot."""
        self._check(spot, rate, vol, q)
        if vol <= 0.001 or self.days < 1:
            raise ValueError("Use vol > .001 and at least one remaining day.")
        contract = replace(self, historical_extreme=self._observe(spot))

        def price(s=spot, r=rate, v=vol):
            return contract.price_analytic(s, r, v, q)

        h = spot * 0.001
        base, up, down = price(), price(spot + h), price(spot - h)
        return dict(
            delta=(up - down) / (2 * h),
            gamma=(up - 2 * base + down) / h**2,
            vega=(price(v=vol + 0.001) - price(v=vol - 0.001)) * 5,
            theta=replace(contract, days=self.days - 1).price_analytic(spot, rate, vol, q) - base,
            rho=(price(r=rate + 0.0001) - price(r=rate - 0.0001)) / 2,
        )
