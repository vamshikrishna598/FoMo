"""Fixed-strike, equally weighted Asian options. ACT/365, flat GBM inputs."""

from dataclasses import dataclass, replace
from math import exp, isfinite, log, sqrt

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
class AsianOption:
    strike: float
    days: int
    option_type: str
    average: str = "arithmetic"
    fixing_days: tuple | None = None
    past_fixings: tuple = ()

    def __post_init__(self):
        if self.option_type not in ("call", "put") or self.average not in (
            "arithmetic",
            "geometric",
        ):
            raise ValueError("Choose call/put and arithmetic/geometric.")
        if (
            not isfinite(self.strike)
            or self.strike <= 0
            or not isinstance(self.days, (int, np.integer))
            or self.days < 0
        ):
            raise ValueError("Require a positive strike and nonnegative integer days.")
        dates = (
            tuple(range(1, self.days + 1)) if self.fixing_days is None else tuple(self.fixing_days)
        )
        past = tuple(self.past_fixings)
        if any(not 0 < d <= self.days for d in dates) or any(
            a >= b for a, b in zip(dates, dates[1:])
        ):
            raise ValueError("Future fixing days must increase strictly within (0, days].")
        if not (past or dates) or any(not isfinite(x) or x <= 0 for x in past):
            raise ValueError(
                "Provide observations, including positive past prices if already fixed."
            )
        object.__setattr__(self, "fixing_days", dates)
        object.__setattr__(self, "past_fixings", past)

    def payoff(self, average_price):
        """Pass the already computed average, not a terminal stock price."""
        sign = 1 if self.option_type == "call" else -1
        return np.maximum(sign * (np.asarray(average_price) - self.strike), 0.0)

    @staticmethod
    def _check(spot, rate, vol, q):
        if not all(map(isfinite, (spot, rate, vol, q))) or spot <= 0 or vol < 0:
            raise ValueError("Invalid spot, rate, volatility or dividend yield.")

    def price_geometric(self, spot, rate, vol, q=0.0):
        """Exact geometric benchmark on this schedule, including known fixings."""
        self._check(spot, rate, vol, q)
        t = np.asarray(self.fixing_days) / 365
        n = len(t) + len(self.past_fixings)
        mu = (
            np.log(self.past_fixings).sum() + len(t) * log(spot) + (rate - q - vol**2 / 2) * t.sum()
        ) / n
        # Each independent Brownian increment affects all subsequent fixings.
        dt = np.diff(np.r_[0.0, t])
        weights = np.arange(len(t), 0, -1) / n
        variance = vol**2 * np.dot(dt, weights**2)
        df = exp(-rate * self.days / 365)
        if variance == 0:
            return float(df * self.payoff(exp(mu)))
        width = sqrt(variance)
        d2 = (mu - log(self.strike)) / width
        sign = 1 if self.option_type == "call" else -1
        return float(
            df
            * sign
            * (exp(mu + variance / 2) * ndtr(sign * (d2 + width)) - self.strike * ndtr(sign * d2))
        )

    def price_mc(self, spot, rate, vol, paths=100_000, seed=42, q=0.0, control=None):
        """Exact GBM steps. Arithmetic defaults to a unit-weight geometric control."""
        self._check(spot, rate, vol, q)
        if not isinstance(paths, (int, np.integer)) or paths < 2:
            raise ValueError("Use at least two paths.")
        if control is None:
            control = self.average == "arithmetic"
        if control and self.average == "geometric":
            raise ValueError("Use independent geometric MC with control=False.")
        n = len(self.fixing_days) + len(self.past_fixings)
        rng = np.random.default_rng(seed)
        log_s = np.full(paths, log(spot))
        total = np.full(paths, sum(self.past_fixings), dtype=float)
        log_total = np.full(paths, np.log(self.past_fixings).sum())
        last = 0.0
        for day in self.fixing_days:
            dt = (day - last) / 365
            log_s += (rate - q - vol**2 / 2) * dt + vol * sqrt(dt) * rng.standard_normal(paths)
            total += np.exp(log_s)
            log_total += log_s
            last = day

        df = exp(-rate * self.days / 365)
        geo = df * self.payoff(np.exp(log_total / n))
        pv = geo if self.average == "geometric" else df * self.payoff(total / n)
        if control:
            pv += self.price_geometric(spot, rate, vol, q) - geo
        se = float(pv.std(ddof=1) / sqrt(paths)) if np.ptp(pv) else 0.0
        return MonteCarloResult(float(pv.mean()), se, paths)

    def price(self, spot, rate, vol, q=0.0, paths=100_000, seed=42):
        """Exact for geometric, controlled Monte Carlo for arithmetic."""
        if self.average == "geometric":
            return self.price_geometric(spot, rate, vol, q)
        return self.price_mc(spot, rate, vol, paths, seed, q).price

    def price_from_market(
        self,
        market=None,
        ticker=None,
        vol_model="svi",
        vol=None,
        paths=100_000,
        seed=42,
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
        if self.average == "geometric":
            return self.price_geometric(spot, rate, volatility, q)
        return self.price_mc(spot, rate, volatility, paths, seed, q).price

    def greeks_from_market(
        self,
        market=None,
        ticker=None,
        vol_model="svi",
        vol=None,
        paths=100_000,
        seed=42,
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
        return self.greeks(spot, rate, volatility, q, paths, seed)

    def greeks(self, spot, rate, vol, q=0.0, paths=100_000, seed=42):
        """Common random numbers. Vega per vol point, theta per day, rho per bp."""
        if vol < 0.001 or seed is None:
            raise ValueError("Use vol >= .001 and a fixed integer seed for bumps.")

        def price(s=spot, r=rate, v=vol):
            return self.price(s, r, v, q, paths, seed)

        h = spot * 0.005
        base, up, down = price(), price(spot + h), price(spot - h)
        theta = np.nan
        if self.days and all(d >= 1 for d in self.fixing_days):
            # Roll one day holding spot fixed. A fixing on that day locks at spot.
            rolled = replace(
                self,
                days=self.days - 1,
                fixing_days=tuple(d - 1 for d in self.fixing_days if d > 1),
                past_fixings=self.past_fixings + ((spot,) if 1 in self.fixing_days else ()),
            )
            theta = rolled.price(spot, rate, vol, q, paths, seed) - base
        return dict(
            delta=(up - down) / (2 * h),
            gamma=(up - 2 * base + down) / h**2,
            vega=(price(v=vol + 0.001) - price(v=vol - 0.001)) * 5,
            theta=theta,
            rho=(price(r=rate + 0.0001) - price(r=rate - 0.0001)) / 2,
        )
