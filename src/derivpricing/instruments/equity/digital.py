"""European digital options. Explicit decimal inputs, ACT/365, continuous carry."""
from dataclasses import dataclass
from math import exp, isfinite, log, pi, sqrt

import numpy as np
from scipy.special import ndtr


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
class DigitalOption:
    strike: float
    days: int
    option_type: str
    payout_type: str = "cash"
    payout: float = 1.0  # dollars for cash, shares for asset

    def __post_init__(self):
        if self.option_type not in ("call", "put") or self.payout_type not in ("cash", "asset"):
            raise ValueError("Use call/put and cash/asset.")
        if not all(map(isfinite, (self.strike, self.days, self.payout))):
            raise ValueError("Contract inputs must be finite.")
        if self.strike <= 0 or self.days < 0 or self.payout < 0:
            raise ValueError("Require positive strike and nonnegative days and payout.")

    @property
    def sign(self):
        return 1 if self.option_type == "call" else -1

    def payoff(self, terminal_spot):
        """Strict trigger. Equality pays zero for both calls and puts."""
        s = np.asarray(terminal_spot, dtype=float)
        hit = self.sign * (s - self.strike) > 0
        return self.payout * hit * (s if self.payout_type == "asset" else 1.)

    @staticmethod
    def _check(spot, rate, vol, q):
        if not all(map(isfinite, (spot, rate, vol, q))) or spot <= 0 or vol < 0:
            raise ValueError("Require finite inputs, positive spot and nonnegative volatility.")

    def _terms(self, spot, rate, vol, q):
        t = self.days / 365
        width = vol * sqrt(t)
        d2 = (log(spot / self.strike) + (rate-q-vol**2/2)*t) / width
        if self.payout_type == "cash":
            return self.payout * exp(-rate*t), d2
        return self.payout * spot * exp(-q*t), d2 + width

    def price_bsm(self, spot, rate, vol, q=0.):
        self._check(spot, rate, vol, q)
        t = self.days / 365
        if not t or not vol:
            return float(exp(-rate*t) * self.payoff(spot * exp((rate-q)*t)))
        scale, d = self._terms(spot, rate, vol, q)
        return float(scale * ndtr(self.sign * d))

    def price_mc(self, spot, rate, vol, paths=100_000, seed=42, q=0.):
        """Exact terminal GBM simulation. CI uses a normal approximation."""
        self._check(spot, rate, vol, q)
        if not isinstance(paths, (int, np.integer)) or paths < 2:
            raise ValueError("Use at least two paths.")
        if not self.days or not vol:
            return MonteCarloResult(self.price_bsm(spot, rate, vol, q), 0., paths)
        t = self.days / 365
        z = np.random.default_rng(seed).standard_normal(paths)
        s = spot * np.exp((rate-q-vol**2/2)*t + vol*sqrt(t)*z)
        pv = exp(-rate*t) * self.payoff(s)
        return MonteCarloResult(float(pv.mean()), float(pv.std(ddof=1)/sqrt(paths)), paths)

    def price_spread(self, spot, rate, vol, width=1., q=0.):
        """Replicate cash with a centered vanilla spread, then use asset parity."""
        self._check(spot, rate, vol, q)
        if not 0 < width < 2*self.strike or not self.days or not vol:
            raise ValueError("Use 0 < width < 2K and positive maturity and volatility.")
        t = self.days / 365
        w = vol * sqrt(t)
        def vanilla(k):
            d2 = (log(spot/k)+(rate-q)*t)/w - w/2
            return self.sign * (spot*exp(-q*t)*ndtr(self.sign*(d2+w))
                                - k*exp(-rate*t)*ndtr(self.sign*d2))
        lo, hi = self.strike-width/2, self.strike+width/2
        cash = self.sign * (vanilla(lo)-vanilla(hi)) / width
        asset = self.strike * cash + self.sign * vanilla(self.strike)
        return float(self.payout * (cash if self.payout_type == "cash" else asset))

    def price_from_market(self, market=None, ticker=None, engine="bsm", vol_model="svi", vol=None,
                          paths=100_000, seed=42, width=1.0, spot=None, rate=None,
                          dividend_yield=None):
        from derivpricing.instruments.equity.market_adapter import (
            resolve_market,
            single_market_inputs,
        )

        market = resolve_market(market, ticker)
        spot, rate, volatility, q = single_market_inputs(
            market, self.days, strike=self.strike, vol_model=vol_model, vol=vol,
            spot=spot, rate=rate, dividend_yield=dividend_yield
        )
        if engine == "bsm":
            return self.price_bsm(spot, rate, volatility, q)
        if engine == "mc":
            return self.price_mc(spot, rate, volatility, paths, seed, q)
        if engine == "spread":
            return self.price_spread(spot, rate, volatility, width, q)
        raise ValueError("Digital engine must be bsm, mc or spread")

    def greeks_from_market(self, market=None, ticker=None, vol_model="svi", vol=None,
                           *, spot=None, rate=None, dividend_yield=None):
        from derivpricing.instruments.equity.market_adapter import (
            resolve_market,
            single_market_inputs,
        )

        market = resolve_market(market, ticker)
        spot, rate, volatility, q = single_market_inputs(
            market, self.days, strike=self.strike, vol_model=vol_model, vol=vol,
            spot=spot, rate=rate, dividend_yield=dividend_yield
        )
        return self.greeks(spot, rate, volatility, q)

    def greeks(self, spot, rate, vol, q=0.):
        """Analytical fixed-vol sensitivities. Vega per point, theta/day, rho/bp."""
        self._check(spot, rate, vol, q)
        if not self.days or not vol:
            raise ValueError("Greeks require positive maturity and volatility.")
        scale, d = self._terms(spot, rate, vol, q)
        t = self.days / 365
        w = vol*sqrt(t)
        asset = int(self.payout_type == "asset")
        value = scale * ndtr(self.sign*d)
        slope = scale * self.sign * exp(-d*d/2) / sqrt(2*pi)
        drift = rate-q+(asset-.5)*vol**2
        return dict(
            delta=(asset*value + slope/w)/spot,
            gamma=slope*((2*asset-1)/w - d/w**2)/spot**2,
            vega=slope*((2*asset-1)*sqrt(t)-d/vol)/100,
            theta=((q if asset else rate)*value - slope*(drift/w-d/(2*t)))/365,
            rho=(slope*t/w - (1-asset)*t*value)/10_000,
        )
