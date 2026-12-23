"""Long equity variance swap. Decimal volatilities, ACT/365, uncapped payoff."""

from dataclasses import dataclass
from math import exp, isfinite, sqrt

import numpy as np
from scipy.integrate import trapezoid
from scipy.special import ndtr


@dataclass(frozen=True)
class MonteCarloResult:
    fair_variance: float
    standard_error: float  # decimal variance
    price: float  # discounted monetary value

    @property
    def ci95(self):
        radius = 1.96 * self.standard_error
        return self.fair_variance - radius, self.fair_variance + radius


@dataclass(frozen=True)
class VarianceSwap:
    strike_vol: float  # e.g. .25 means a 25-vol strike
    days: int  # original term in calendar days
    observations: int  # number of returns, not number of prices
    notional: float = 1.0  # currency per squared volatility point
    annualization: float = 252.0

    def __post_init__(self):
        if not isinstance(self.observations, (int, np.integer)) or self.observations < 1:
            raise ValueError("Use a positive integer number of returns.")
        if not all(map(isfinite, (self.strike_vol, self.days, self.notional, self.annualization))):
            raise ValueError("Contract terms must be finite.")
        if self.strike_vol < 0 or self.days <= 0 or self.annualization <= 0 or self.notional <= 0:
            raise ValueError(
                "Use nonnegative strike and positive term, annualization and notional."
            )

    @staticmethod
    def _returns(prices):
        p = np.asarray(prices, dtype=float)
        if p.ndim != 1 or p.size < 2 or not np.isfinite(p).all() or np.any(p <= 0):
            raise ValueError("Provide at least two finite positive prices in chronological order.")
        return np.diff(np.log(p))

    def realized_variance(self, prices):
        """Annualize the available squared log returns without demeaning."""
        r = self._returns(prices)
        return float(self.annualization * np.mean(r * r))

    def payoff(self, realized_variance):
        """Undiscounted cash for the variance buyer. One variance point is .0001."""
        if not isfinite(realized_variance) or realized_variance < 0:
            raise ValueError("Use nonnegative decimal variance.")
        return self.notional * 10_000 * (realized_variance - self.strike_vol**2)

    def settle(self, prices):
        r = self._returns(prices)
        if r.size != self.observations:
            raise ValueError("Settlement requires observations + 1 prices.")
        return self.payoff(float(self.annualization * np.mean(r * r)))

    def price(self, fair_variance, rate):
        """Inception PV given expected annualized variance on the contract basis."""
        if not isfinite(rate):
            raise ValueError("Rate must be finite.")
        return exp(-rate * self.days / 365) * self.payoff(fair_variance)

    def mark_to_market(self, prices, remaining_variance, remaining_days, rate):
        """At a fixing date. Supply the starting fixing and all subsequent closes."""
        if (
            not all(map(isfinite, (remaining_variance, remaining_days, rate)))
            or remaining_variance < 0
        ):
            raise ValueError("Invalid remaining variance, days or rate.")
        r = self._returns(prices)
        left = self.observations - len(r)
        if left < 0 or not 0 <= remaining_days < self.days or (left == 0) != (remaining_days == 0):
            raise ValueError("Inconsistent return count and time remaining.")
        expected = (self.annualization * (r @ r) + left * remaining_variance) / self.observations
        return exp(-rate * remaining_days / 365) * self.payoff(float(expected))

    @staticmethod
    def _check(rate, vol, q):
        if not all(map(isfinite, (rate, vol, q))) or vol < 0:
            raise ValueError("Use finite inputs and nonnegative volatility.")

    def fair_variance(self, rate, vol, q=0.0):
        """Exact discrete strike for equally spaced GBM log returns."""
        self._check(rate, vol, q)
        dt = self.days / (365 * self.observations)
        drift = rate - q - vol**2 / 2
        return self.annualization * (vol**2 * dt + (drift * dt) ** 2)

    def price_mc(self, rate, vol, q=0.0, paths=100_000, seed=42):
        """Simulate the sum of squared returns via its exact noncentral chi-square law."""
        self._check(rate, vol, q)
        if not isinstance(paths, (int, np.integer)) or paths < 2:
            raise ValueError("Use at least two paths.")
        if vol == 0:
            fair = self.fair_variance(rate, vol, q)
            return MonteCarloResult(fair, 0.0, self.price(fair, rate))
        n = self.observations
        dt = self.days / (365 * n)
        drift = rate - q - vol**2 / 2
        noncentrality = n * dt * (drift / vol) ** 2
        draws = np.random.default_rng(seed).noncentral_chisquare(n, noncentrality, paths)
        rv = self.annualization * vol**2 * dt * draws / n
        fair = float(rv.mean())
        return MonteCarloResult(fair, float(rv.std(ddof=1) / sqrt(paths)), self.price(fair, rate))

    def strip_variance(self, forward, rate, strikes, otm_prices):
        """Continuous annualized variance from discounted European OTM quotes.

        Sorted puts below F, calls above F, either at F. If F is missing,
        interpolate a call at F after converting the nearest put by parity.
        No extrapolation beyond quoted strikes.
        """
        k, prices = np.asarray(strikes, float), np.asarray(otm_prices, float)
        if not isfinite(forward) or forward <= 0 or not isfinite(rate):
            raise ValueError("Require positive forward and finite rate.")
        if k.ndim != 1 or k.shape != prices.shape or len(k) < 3:
            raise ValueError("Supply matching one-dimensional arrays with at least three strikes.")
        if not np.isfinite([k, prices]).all() or np.any(prices < 0) or np.any(k <= 0):
            raise ValueError("Invalid strikes or premiums.")
        if np.any(np.diff(k) <= 0) or not k[0] < forward < k[-1]:
            raise ValueError("Use increasing unique strikes spanning the forward.")
        t = self.days / 365
        df = exp(-rate * t)
        if np.any(prices > df * np.minimum(k, forward) + 1e-9):
            raise ValueError("An option premium exceeds its European upper bound.")
        i = np.searchsorted(k, forward)
        if k[i] != forward:
            call_left = prices[i - 1] + df * (forward - k[i - 1])
            atm = np.interp(forward, k[i - 1 : i + 1], [call_left, prices[i]])
            k = np.insert(k, i, forward)
            prices = np.insert(prices, i, atm)
        return float(2 * trapezoid(prices / k**2, k) / (t * df))

    def flat_strip(self, spot, rate, vol, q=0.0, nodes=4001):
        """Synthetic European OTM premiums for a flat Black-Scholes smile."""
        self._check(rate, vol, q)
        if not isfinite(spot) or spot <= 0 or not isinstance(nodes, (int, np.integer)) or nodes < 3:
            raise ValueError("Use positive spot and at least three nodes.")
        t = self.days / 365
        f = spot * exp((rate - q) * t)
        w = vol * sqrt(t)
        x = np.linspace(-1, 1, nodes) * max(0.01, 9 * w + w * w)
        k = f * np.exp(x)
        if not w:
            return f, k, np.zeros_like(k)
        d1 = -x / w + w / 2
        sign = np.where(k < f, -1.0, 1.0)
        prices = exp(-rate * t) * sign * (f * ndtr(sign * d1) - k * ndtr(sign * (d1 - w)))
        return f, k, np.maximum(prices, 0.0)

    def variance_strip_report(self, market=None, ticker=None, vol_model="svi"):
        """Report available OTM strikes, forward and strip coverage limitations."""
        from derivpricing.instruments.equity.market_adapter import resolve_market

        market = resolve_market(market, ticker)
        frame = market.option_chain
        if frame is None or frame.empty:
            return {
                "forward": market.get_forward(self.days),
                "strikes": [],
                "coverage": "missing",
                "limitations": ["No option chain is available"],
            }

        frame = frame.copy()
        frame = frame[frame["days"] == int(self.days)].copy()
        forward = float(market.get_forward(self.days))
        strikes = sorted(set(float(value) for value in frame["strike"] if float(value) > 0))
        lower = [strike for strike in strikes if strike < forward]
        upper = [strike for strike in strikes if strike > forward]
        limitations = []
        if not lower:
            limitations.append("No OTM put strikes below forward")
        if not upper:
            limitations.append("No OTM call strikes above forward")
        if strikes and (strikes[0] > forward or strikes[-1] < forward):
            limitations.append("Strike range does not span the forward")

        return {
            "forward": forward,
            "strikes": strikes,
            "otm_put_strikes": lower,
            "otm_call_strikes": upper,
            "coverage": "complete" if lower and upper else "limited",
            "limitations": limitations,
        }

    def price_from_market(
        self,
        market=None,
        ticker=None,
        engine="fair_variance",
        vol_model="svi",
        vol=None,
        *,
        spot=None,
        rate=None,
        dividend_yield=None,
    ):
        """Price with the snapshot's maturity-matched convention."""
        from derivpricing.instruments.equity.market_adapter import (
            resolve_market,
            single_market_inputs,
        )

        market = resolve_market(market, ticker)
        spot, rate, volatility, q = single_market_inputs(
            market,
            self.days,
            strike=market.spot if spot is None else spot,
            vol_model=vol_model,
            vol=vol,
            spot=spot,
            rate=rate,
            dividend_yield=dividend_yield,
        )
        if engine == "fair_variance":
            fair_variance = self.fair_variance(rate, volatility, q)
            return self.price(fair_variance, rate)
        if engine == "flat_strip":
            forward, strikes, premiums = self.flat_strip(spot, rate, volatility, q)
            variance = self.strip_variance(forward, rate, strikes, premiums)
            return self.price(variance, rate)
        raise ValueError("Variance swap engine must be fair_variance or flat_strip")

    def greeks_from_market(
        self,
        market=None,
        ticker=None,
        engine="fair_variance",
        vol_model="svi",
        vol=None,
        *,
        spot=None,
        rate=None,
        dividend_yield=None,
    ):
        """Market-input Greeks for flat or stripped variance-swap valuation."""
        from derivpricing.instruments.equity.market_adapter import (
            resolve_market,
            single_market_inputs,
        )

        market = resolve_market(market, ticker)
        spot, rate, volatility, q = single_market_inputs(
            market,
            self.days,
            strike=market.spot if spot is None else spot,
            vol_model=vol_model,
            vol=vol,
            spot=spot,
            rate=rate,
            dividend_yield=dividend_yield,
        )

        def value(r=rate, v=volatility, y=q):
            if engine == "fair_variance":
                variance = self.fair_variance(r, v, y)
            elif engine == "flat_strip":
                forward, strikes, premiums = self.flat_strip(spot, r, v, y)
                variance = self.strip_variance(forward, r, strikes, premiums)
            else:
                raise ValueError("Variance swap engine must be fair_variance or flat_strip")
            return self.price(variance, r)

        return {
            "delta": 0.0,
            "gamma": 0.0,
            "vega": (value(v=volatility + 0.001) - value(v=max(volatility - 0.001, 1e-8)))
            / (0.001 + min(0.001, volatility - 1e-8))
            * 0.01,
            "rho": (value(r=rate + 0.0001) - value(r=rate - 0.0001)) / 2,
        }
