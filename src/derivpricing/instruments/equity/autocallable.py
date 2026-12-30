"""Single-name and worst-of autocallables. Investor PV, flat GBM, ACT/365."""
from dataclasses import dataclass
from math import exp, isfinite, sqrt

import numpy as np


@dataclass(frozen=True)
class AutocallResult:
    price: float
    standard_error: float
    paths: int
    coupon_pv: float
    principal_pv: float
    call_probabilities: tuple
    maturity_probability: float
    loss_probability: float
    expected_life_years: float
    fair_coupon: float | None

    @property
    def ci95(self):
        radius = 1.96*self.standard_error
        return self.price-radius, self.price+radius


@dataclass(frozen=True)
class Autocallable:
    """Barrier levels are fractions of initial fixings. Coupon is per observation."""
    initial_spots: tuple
    observation_days: tuple
    coupon: float
    coupon_barrier: float = .80
    call_barrier: float | tuple = 1.0
    knock_in: float = .60
    memory: bool = True
    notional: float = 1000.
    monitoring: str = "maturity"
    first_call: int = 1  # one-based index, maturity is never an early call
    already_hit: bool = False
    missed_coupons: int = 0

    def __post_init__(self):
        spots = np.atleast_1d(np.asarray(self.initial_spots,float))
        dates = tuple(self.observation_days)
        if spots.ndim != 1 or not spots.size or not np.isfinite(spots).all() or np.any(spots <= 0):
            raise ValueError("Use positive initial fixings.")
        if not dates or any(not isinstance(d,(int,np.integer)) or d <= 0 for d in dates):
            raise ValueError("Use positive integer calendar days.")
        if any(a >= b for a,b in zip(dates,dates[1:])):
            raise ValueError("Observation days must increase strictly.")
        barriers = np.asarray(self.call_barrier,float)
        if barriers.ndim == 0:
            barriers = np.full(len(dates)-1,float(barriers))
        if (
            barriers.shape != (len(dates) - 1,)
            or not np.isfinite(barriers).all()
            or np.any(barriers <= 0)
        ):
            raise ValueError("Supply a positive call level or one level per pre-maturity date.")
        if not all(map(isfinite,(self.coupon,self.notional,self.knock_in,self.coupon_barrier))):
            raise ValueError("Use finite terms.")
        if (
            self.notional <= 0
            or self.coupon < 0
            or not 0 < self.knock_in <= 1
            or self.coupon_barrier <= 0
        ):
            raise ValueError("Invalid notional, coupon or barrier.")
        if self.monitoring not in ("maturity","observation","daily"):
            raise ValueError("Choose maturity, observation or daily knock-in monitoring.")
        if self.already_hit and self.monitoring == "maturity":
            raise ValueError("Prior hits do not apply to a maturity-only barrier.")
        if not isinstance(self.first_call,int) or not 1 <= self.first_call <= len(dates):
            raise ValueError("first_call must index a remaining observation.")
        if (
            not isinstance(self.missed_coupons, int)
            or self.missed_coupons < 0
            or (self.missed_coupons and not self.memory)
        ):
            raise ValueError("Missed coupons require memory and a nonnegative count.")
        object.__setattr__(self,"initial_spots",tuple(spots))
        object.__setattr__(self,"observation_days",dates)
        object.__setattr__(self,"call_barrier",tuple(barriers))

    def _dates(self):
        if self.monitoring == "daily":
            return range(1,self.observation_days[-1]+1)
        return self.observation_days

    def _evaluate(self, levels, size, rate, trace=False):
        """Process each date in order. levels yields worst performance ratios."""
        if not isfinite(rate):
            raise ValueError("Rate must be finite.")
        alive = np.ones(size,bool)
        hit = np.full(size,self.already_hit,dtype=bool)
        arrears = np.full(size,self.missed_coupons,dtype=int)
        units = np.zeros(size)
        principal = np.zeros(size)
        calls, rows = [], []
        i, life = 0, 0.
        for day,worst in zip(self._dates(),levels):
            final = day == self.observation_days[-1]
            if final or self.monitoring != "maturity":
                hit |= alive & (worst <= self.knock_in)
            if day != self.observation_days[i]:
                continue

            # Pay the coupon before principal. Only surviving notes accrue coupons.
            eligible = alive & (worst >= self.coupon_barrier)
            paid = np.where(eligible,arrears+1,0)
            if self.memory:
                arrears = np.where(eligible,0,arrears+alive)
            df = exp(-rate*day/365)
            units += df*paid

            if final:
                redeem = alive
                loss = alive & hit & (worst < 1)
                fraction = np.where(loss,worst,1.)
            else:
                redeem = alive & (i+1 >= self.first_call) & (worst >= self.call_barrier[i])
                calls.append(float(redeem.mean()))
                fraction = 1.
            cash = np.where(redeem,self.notional*fraction,0.)
            principal += df*cash
            life += day/365*redeem.mean()
            if trace:
                rows.append(dict(day=day,worst=float(worst[0]),knocked_in=bool(hit[0]),
                                 coupon=float(paid[0]*self.notional*self.coupon),
                                 principal=float(cash[0]),autocalled=bool(redeem[0] and not final)))
                if redeem[0]:
                    return rows
            if not final:
                alive &= ~redeem
            i += 1

        coupons = self.notional*self.coupon*units
        pv = principal+coupons
        annuity = self.notional*units.mean()
        fair = float((self.notional-principal.mean())/annuity) if annuity > 0 else None
        se = float(pv.std(ddof=1)/sqrt(size)) if np.ptp(pv) else 0.
        return AutocallResult(
            float(pv.mean()),
            se,
            size,
            float(coupons.mean()),
            float(principal.mean()),
            tuple(calls),
            float(alive.mean()),
            float(loss.mean()),
            float(life),
            fair,
        )

    def cashflows(self, prices):
        """One scenario in actual prices, rows by monitoring day, columns by asset."""
        import pandas as pd
        p = np.asarray(prices,float)
        if p.ndim == 1 and len(self.initial_spots)==1:
            p = p[:,None]
        if (
            p.shape != (len(self._dates()), len(self.initial_spots))
            or not np.isfinite(p).all()
            or np.any(p < 0)
        ):
            raise ValueError("Provide one nonnegative price per asset per monitoring date.")
        worst = np.min(p/self.initial_spots,axis=1)
        return pd.DataFrame(self._evaluate(worst[:,None],1,0.,trace=True))

    def _inputs(self, spots, vols, corr, q, paths):
        n = len(self.initial_spots)
        s = np.atleast_1d(np.asarray(spots,float))
        v = np.atleast_1d(np.asarray(vols,float))
        y = np.broadcast_to(np.asarray(q,float),(n,))
        if (
            s.shape != (n,)
            or v.shape != (n,)
            or not np.isfinite([s, v, y]).all()
            or np.any(s <= 0)
            or np.any(v < 0)
        ):
            raise ValueError(
                "Match positive spots, nonnegative vols and yields to initial fixings."
            )
        if not isinstance(paths,(int,np.integer)) or paths < 2:
            raise ValueError("Use at least two simulation paths.")
        c = np.eye(1) if n==1 and corr is None else np.asarray(corr,float)
        if (
            c.shape != (n, n)
            or not np.isfinite(c).all()
            or np.max(abs(c - c.T)) > 1e-12
            or np.max(abs(c.diagonal() - 1)) > 1e-12
        ):
            raise ValueError("Supply a symmetric correlation matrix with diagonal ones.")
        try:
            factor = np.linalg.cholesky(c)
        except np.linalg.LinAlgError:
            values,vectors = np.linalg.eigh(c)
            if values.min() < -1e-12:
                raise ValueError("Correlation must be positive semidefinite.") from None
            factor = vectors*np.sqrt(np.maximum(values,0.))
        if np.linalg.eigvalsh(c).min() < 1e-10:
            raise ValueError(
                "Correlation is near-singular for simulation; supply a "
                "well-conditioned matrix."
            )

        return s, v, y, c, factor

    def price_mc(self, spots, rate, vols, corr=None, q=0., paths=100_000, seed=42):
        """Simulate future dates only. Supply prior knock-in state when applicable."""
        s, v, y, _, factor = self._inputs(spots, vols, corr, q, paths)
        n = len(s)

        def simulate():
            rng = np.random.default_rng(seed)
            ratios = np.broadcast_to(s/self.initial_spots,(paths,n)).copy()
            last = 0
            for day in self._dates():
                dt = (day-last)/365
                z = rng.standard_normal((paths,n)) @ factor.T
                ratios *= np.exp((rate-y-v*v/2)*dt + v*sqrt(dt)*z)
                yield ratios.min(axis=1)
                last = day
        return self._evaluate(simulate(),paths,rate)

    def price(self, spots, rate, vols, corr=None, q=0., paths=100_000, seed=42):
        return self.price_mc(spots,rate,vols,corr,q,paths,seed).price

    def price_from_market(self, markets, correlation=None, vol_model="svi",
                          vols=None, paths=100_000, seed=42, *,
                          spot=None, rate=None, dividend_yield=None):
        from derivpricing.instruments.equity.market_adapter import (
            multi_market_inputs,
            resolve_correlation,
        )

        days = self.observation_days[-1]
        spots, rate, volatility, q = multi_market_inputs(
            markets,
            days,
            vol_model,
            vols,
            spot=spot,
            rate=rate,
            dividend_yield=dividend_yield,
        )
        correlation = resolve_correlation(markets, correlation)
        return self.price_mc(spots, rate, volatility, correlation, q, paths, seed)

    def greeks_from_market(self, markets, correlation=None, vol_model="svi", vols=None,
                           paths=100_000, seed=42, bump=.01, *,
                           spot=None, rate=None, dividend_yield=None):
        from derivpricing.instruments.equity.market_adapter import (
            multi_market_inputs,
            resolve_correlation,
        )

        days = self.observation_days[-1]
        spots, rate, volatility, q = multi_market_inputs(
            markets,
            days,
            vol_model,
            vols,
            spot=spot,
            rate=rate,
            dividend_yield=dividend_yield,
        )
        correlation = resolve_correlation(markets, correlation)
        return self.greeks(spots, rate, volatility, correlation, q, paths, seed, bump)

    def greeks(self, spots, rate, vols, corr=None, q=0., paths=100_000, seed=42, bump=.01):
        """Use a fixed density grid for resolved two-name maturity barriers.

        Other structures retain common-seed Monte Carlo finite differences.
        Initial fixings and barriers stay fixed.
        """
        s,v = np.atleast_1d(np.asarray(spots,float),np.asarray(vols,float))
        if not isinstance(seed,(int,np.integer)) or not 0 < bump < 1 or np.any(v<.01):
            raise ValueError("Use integer seed, relative bump in (0,1) and vols >= .01.")
        grids = ()
        if (len(self.initial_spots) == 2 and self.monitoring == "maturity"
                and len(self.observation_days) <= 12):
            from .smooth_risk import NoteGrid

            if not isfinite(rate):
                raise ValueError("Rate must be finite.")
            s, v, y, matrix, _ = self._inputs(s, v, corr, q, paths)
            rho = matrix[0, 1]
            fine = NoteGrid(self, s, v, rho, rate, y, bump, 384)
            if fine.resolved:
                coarse = NoteGrid(self, s, v, rho, rate, y, bump, 192)
                grids = (fine, coarse) if coarse.resolved else (fine,)

        def pv(stock=s,vol=v,r=rate):
            if grids:
                value = grids[0].value(stock, vol, r, y)
                if len(grids) == 2:
                    # Remove leading quadratic quadrature error at barrier cuts.
                    value += (value - grids[1].value(stock, vol, r, y)) / 3
                return value
            return self.price(stock,r,vol,corr,q,paths,seed)
        base = pv()
        delta,gamma,vega = [],[],[]
        for i,e in enumerate(np.eye(len(s))):
            h = bump*s[i]
            up,down = pv(s+h*e),pv(s-h*e)
            delta.append(float((up-down)/(2*h)))
            gamma.append(float((up-2*base+down)/h**2))
            vega.append((pv(vol=v+.01*e)-pv(vol=v-.01*e))/2)
        return dict(delta=delta,gamma=gamma,vega=vega,rho=(pv(r=rate+.001)-pv(r=rate-.001))/20)
