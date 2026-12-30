"""European options on long-only weighted baskets under correlated GBM."""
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
class BasketOption:
    strike: float
    days: int
    option_type: str
    weights: tuple
    average: str = "arithmetic"

    def __post_init__(self):
        if (
            self.option_type not in ("call", "put")
            or self.average not in ("arithmetic", "geometric")
        ):
            raise ValueError("Use call/put and arithmetic/geometric.")
        if (
            not isfinite(self.strike)
            or self.strike <= 0
            or not isfinite(self.days)
            or self.days < 0
        ):
            raise ValueError("Use a positive strike and nonnegative days.")
        w = np.asarray(self.weights, dtype=float)
        if w.ndim != 1 or not np.isfinite(w).all() or np.any(w < 0) or abs(w.sum()-1) > 1e-10:
            raise ValueError("Weights must be nonnegative and sum to one.")
        object.__setattr__(self, "weights", tuple(w))

    def payoff(self, basket_value):
        """Pass the weighted average, not the vector of component prices."""
        sign = 1 if self.option_type == "call" else -1
        return np.maximum(sign*(np.asarray(basket_value)-self.strike), 0.)

    def _inputs(self, spots, rate, vols, corr, q, *, simulation=False):
        n = len(self.weights)
        s, v, c, y = [np.asarray(x, dtype=float) for x in (spots, vols, corr, q)]
        if y.ndim == 0:
            y = np.full(n, float(y))
        if s.shape != (n,) or v.shape != (n,) or y.shape != (n,) or c.shape != (n,n):
            raise ValueError("Match the asset ordering and dimensions of weights.")
        if not isfinite(rate) or not all(np.isfinite(a).all() for a in (s,v,c,y)):
            raise ValueError("Inputs must be finite.")
        if np.any(s <= 0) or np.any(v < 0):
            raise ValueError("Require positive spots and nonnegative volatilities.")
        if np.max(abs(c-c.T)) > 1e-12 or np.max(abs(c.diagonal()-1)) > 1e-12:
            raise ValueError("Correlation must be symmetric with unit diagonal.")
        try:
            factor = np.linalg.cholesky(c)
        except np.linalg.LinAlgError:
            # Perfectly correlated assets can give a singular but valid matrix.
            eigen, vectors = np.linalg.eigh(c)
            if eigen.min() < -1e-12:
                raise ValueError("Correlation must be positive semidefinite.") from None
            if simulation and eigen.min() < 1e-10:
                raise ValueError(
                    "Correlation is near-singular for simulation; supply a "
                    "well-conditioned matrix."
                )
            factor = vectors * np.sqrt(np.maximum(eigen, 0.))
        if simulation and np.linalg.eigvalsh(c).min() < 1e-10:
            raise ValueError(
                "Correlation is near-singular for simulation; supply a "
                "well-conditioned matrix."
            )
        return s, v, y, factor

    def _geometric(self, s, rate, v, y, factor):
        t = self.days/365
        w = np.asarray(self.weights)
        mu = w @ (np.log(s)+(rate-y-v*v/2)*t)
        width = sqrt(t)*np.linalg.norm((w*v) @ factor)
        df = exp(-rate*t)
        if width < 1e-14:
            return float(df*self.payoff(exp(mu)))
        d2 = (mu-log(self.strike))/width
        sign = 1 if self.option_type == "call" else -1
        return float(sign*df*(exp(mu+width**2/2)*ndtr(sign*(d2+width))
                              - self.strike*ndtr(sign*d2)))

    def price_geometric(self, spots, rate, vols, corr, q=0.):
        """Exact geometric price, also used as the arithmetic control."""
        s, v, y, factor = self._inputs(spots, rate, vols, corr, q)
        return self._geometric(s, rate, v, y, factor)

    def price_mc(self, spots, rate, vols, corr, q=0., paths=100_000, seed=42, control=None):
        """Exact joint terminal simulation. Arithmetic defaults to a unit control."""
        if not isinstance(paths, (int,np.integer)) or paths < 2:
            raise ValueError("Use at least two paths.")
        if control is None:
            control = self.average == "arithmetic"
        if control and self.average == "geometric":
            raise ValueError("Use control=False to simulate the geometric benchmark.")
        s, v, y, factor = self._inputs(
            spots, rate, vols, corr, q, simulation=True
        )
        t = self.days/365
        w = np.asarray(self.weights)
        if not t or not np.any(w*v):
            end = s*np.exp((rate-y)*t)
            level = end @ w if self.average == "arithmetic" else exp(np.log(end) @ w)
            return MonteCarloResult(float(exp(-rate*t)*self.payoff(level)),0.,paths)
        z = np.random.default_rng(seed).standard_normal((paths,len(w))) @ factor.T
        logs = np.log(s)+(rate-y-v*v/2)*t + v*sqrt(t)*z
        df = exp(-rate*t)
        if self.average == "geometric":
            pv = df*self.payoff(np.exp(logs @ w))
        else:
            pv = df*self.payoff(np.exp(logs) @ w)
            if control:
                geo = df*self.payoff(np.exp(logs @ w))
                pv = (pv-geo) + self._geometric(s,rate,v,y,factor)
        return MonteCarloResult(float(pv.mean()),float(pv.std(ddof=1)/sqrt(paths)),paths)

    def price(self, spots, rate, vols, corr, q=0., paths=100_000, seed=42):
        if self.average == "geometric":
            return self.price_geometric(spots,rate,vols,corr,q)
        return self.price_mc(spots,rate,vols,corr,q,paths,seed).price

    def price_from_market(self, markets, correlation=None, vol_model="svi",
                          vols=None, paths=100_000, seed=42, *,
                          spot=None, rate=None, dividend_yield=None):
        from derivpricing.instruments.equity.market_adapter import (
            multi_market_inputs,
            resolve_correlation,
        )

        spots, rate, volatility, q = multi_market_inputs(
            markets,
            self.days,
            vol_model,
            vols,
            spot=spot,
            rate=rate,
            dividend_yield=dividend_yield,
        )
        correlation = resolve_correlation(markets, correlation)
        if self.average == "geometric":
            return self.price_geometric(spots, rate, volatility, correlation, q)
        return self.price_mc(spots, rate, volatility, correlation, q, paths, seed).price

    def greeks_from_market(self, markets, correlation=None, vol_model="svi", vols=None,
                           paths=100_000, seed=42, *,
                           spot=None, rate=None, dividend_yield=None):
        from derivpricing.instruments.equity.market_adapter import (
            multi_market_inputs,
            resolve_correlation,
        )

        spots, rate, volatility, q = multi_market_inputs(
            markets,
            self.days,
            vol_model,
            vols,
            spot=spot,
            rate=rate,
            dividend_yield=dividend_yield,
        )
        correlation = resolve_correlation(markets, correlation)
        return self.greeks(spots, rate, volatility, correlation, q, paths, seed)

    def greeks(self, spots, rate, vols, corr, q=0., paths=100_000, seed=42):
        """Per-asset delta, gamma and vega. Shared rate rho and one-day theta."""
        s, v, y, _ = self._inputs(spots,rate,vols,corr,q)
        if self.days < 1 or np.any(v < .001) or not isinstance(seed,(int,np.integer)):
            raise ValueError("Use at least one day, vols >= .001 and an integer seed.")
        use_integral = len(s) == 2 and self.average == "arithmetic"
        if use_integral:
            from .smooth_risk import basket_value

            self._inputs(s, rate, v, corr, y, simulation=True)
            if not isinstance(paths, (int, np.integer)) or paths < 2:
                raise ValueError("Use at least two paths.")
            rho = np.asarray(corr, dtype=float)[0, 1]
            # Keep the path method at the zero-volatility bump boundary.
            use_integral = v.min() > .001 and abs(rho) <= .99

        def price(stock=s, vol=v, r=rate, trade=self):
            if use_integral:
                return basket_value(
                    np.asarray(trade.weights), trade.strike, trade.option_type, trade.days,
                    stock, vol, r, y, rho,
                )
            return trade.price(stock,r,vol,corr,y,paths,seed)
        base = price()
        delta, gamma, vega = [], [], []
        for i, unit in enumerate(np.eye(len(s))):
            h = .005*s[i]
            up, down = price(s+h*unit), price(s-h*unit)
            delta.append(float((up-down)/(2*h)))
            gamma.append(float((up-2*base+down)/h**2))
            vega.append(5*(price(vol=v+.001*unit)-price(vol=v-.001*unit)))
        rolled = replace(self,days=self.days-1)
        return dict(delta=delta, gamma=gamma, vega=vega,
                    theta=price(trade=rolled)-base,
                    rho=(price(r=rate+.0001)-price(r=rate-.0001))/2)
