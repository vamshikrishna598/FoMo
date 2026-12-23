"""Straight and convertible bonds. ACT/365. Currency per bond, rates as decimals."""
from dataclasses import dataclass
from fractions import Fraction
from math import exp, expm1, isfinite, lcm, sqrt

import numpy as np


@dataclass(frozen=True)
class ConvertibleResult:
    price: float
    cash_component: float
    equity_component: float
    bond_floor: float
    straight_bond: float
    conversion_value: float
    steps: int


@dataclass(frozen=True)
class ConvertibleBond:
    face: float
    days: int
    coupon_rate: float
    conversion_ratio: float  # shares per bond
    frequency: int = 2
    calls: tuple = ()        # (elapsed day, cash price excluding today's coupon)
    puts: tuple = ()
    conversion_start: int = 0
    coupons: tuple | None = None  # explicit (day, cash amount) replaces regular coupons

    def __post_init__(self):
        if any(not isinstance(x,int) for x in (self.days,self.frequency,self.conversion_start)):
            raise ValueError("Days, frequency and conversion start must be integers.")
        if self.days <= 0 or self.frequency <= 0 or not 0 <= self.conversion_start <= self.days:
            raise ValueError("Invalid maturity, frequency or conversion start.")
        if not all(map(isfinite,(self.face,self.coupon_rate,self.conversion_ratio))):
            raise ValueError("Contract inputs must be finite.")
        if self.face <= 0 or min(self.coupon_rate,self.conversion_ratio) < 0:
            raise ValueError("Require positive face and nonnegative coupon and ratio.")
        for name in ("calls","puts","coupons"):
            events = getattr(self,name)
            if events is None and name == "coupons":
                continue
            items = events.items() if isinstance(events,dict) else events
            items = tuple((d,v) for d,v in items)
            if len(dict(items)) != len(items):
                raise ValueError("Duplicate dates within a schedule.")
            for day,value in items:
                last = self.days if name == "coupons" else self.days-1
                if (
                    not isinstance(day, int)
                    or not 1 <= day <= last
                    or not isfinite(value)
                    or value < 0
                ):
                    raise ValueError(f"Invalid {name} date or cash amount.")
            object.__setattr__(self,name,tuple(sorted(items)))
        if self.coupons is None and self.coupon_rate and self.days*self.frequency % 365:
            raise ValueError("For a partial coupon period pass explicit coupons in currency.")

    def _coupons(self):
        if self.coupons is not None:
            return dict(self.coupons)
        if not self.coupon_rate:
            return {}
        count = self.days*self.frequency//365
        return {Fraction(i*365,self.frequency): self.face*self.coupon_rate/self.frequency
                for i in range(1,count+1)}

    def straight_bond(self, rate, spread=0.):
        """Debt value without conversion, calls or puts."""
        if not isfinite(rate) or not isfinite(spread) or spread < 0:
            raise ValueError("Use a finite rate and nonnegative credit spread.")
        y = rate+spread
        return self.face*exp(-y*self.days/365) + sum(
            cash*exp(-y*day/365) for day,cash in self._coupons().items())

    def bond_floor(self, rate, spread=0.):
        """Same debt with the original calls and puts, conversion disabled."""
        self.straight_bond(rate,spread)
        cp, calls, puts = self._coupons(), dict(self.calls), dict(self.puts)
        value, last = self.face, self.days
        for day in sorted(set(cp)|set(calls)|set(puts), reverse=True):
            value *= exp(-(rate+spread)*(last-day)/365)
            if day in calls:
                value = min(value,calls[day])
            if day in puts:
                value = max(value,puts[day])
            value += cp.get(day,0.)
            last = day
        return value*exp(-(rate+spread)*last/365)

    def _grid(self, steps):
        if not isinstance(steps,int) or steps < 1:
            raise ValueError("Use a positive integer step count.")
        cp, calls, puts = self._coupons(), dict(self.calls), dict(self.puts)
        dates = set(cp)|set(calls)|set(puts)|{self.conversion_start}
        # Increase steps just enough to put every contract event on a node.
        multiple = lcm(*(Fraction(d,self.days).denominator for d in dates))
        n = ((steps+multiple-1)//multiple)*multiple
        if n > 10000:
            raise ValueError("Aligned grid exceeds 10,000 steps. Review event dates.")
        def align(events):
            return {int(Fraction(day,self.days)*n): value for day,value in events.items()}
        return n,align(cp),align(calls),align(puts),self.conversion_start*n//self.days

    def price_binomial(self, spot, rate, vol, spread=0., q=0., steps=1000, return_result=False):
        """Tsiveriotis–Fernandes split on a risk-neutral CRR tree."""
        if not all(map(isfinite,(spot,rate,vol,q))) or spot <= 0 or vol < 0:
            raise ValueError("Use positive spot, finite carry and nonnegative volatility.")
        straight = self.straight_bond(rate,spread)
        n, cp, calls, puts, start = self._grid(steps)
        dt = self.days/(365*n)
        h = vol*sqrt(dt)
        if vol and abs((rate-q)*dt) >= h:
            raise ValueError("Increase steps for a valid CRR probability.")
        p = expm1((rate-q)*dt+h)/expm1(2*h) if vol else 0.
        safe, risky = exp(-rate*dt), exp(-(rate+spread)*dt)
        nodes = np.arange(n+1)
        parity = spot*self.conversion_ratio

        def conversion(i):
            if not vol:
                return np.array([parity*exp((rate-q)*i*dt)])
            return parity*np.exp((2*nodes[:i+1]-i)*h)

        def expectation(v):
            return p*v[1:]+(1-p)*v[:-1] if vol else v

        # Final coupon is paid before choosing shares or redemption.
        shares = conversion(n)
        cash = np.where(shares > self.face, 0., self.face) + cp.get(n,0.)
        equity = np.where(shares > self.face, shares, 0.)

        for i in range(n-1,-1,-1):
            cash = risky*expectation(cash)
            equity = safe*expectation(equity)
            # Cap continuation at the call price, then apply holder rights.
            # A call permits conversion even during a voluntary lockout.
            if i in calls:
                # The issuer cannot force an outcome more expensive than holding.
                called = cash+equity > np.maximum(calls[i],conversion(i))
                cash = np.where(called,calls[i],cash)
                equity = np.where(called,0.,equity)
            if i in puts:
                put = puts[i] > cash+equity
                cash = np.where(put,puts[i],cash)
                equity = np.where(put,0.,equity)
            if i >= start or i in calls:
                shares = conversion(i)
                convert = shares > cash+equity + 1e-12*self.face
                if i < start:
                    convert &= called
                cash = np.where(convert,0.,cash)
                equity = np.where(convert,shares,equity)
            cash += cp.get(i,0.)

        debt, stock = float(cash[0]),float(equity[0])
        if not return_result:
            return debt+stock
        return ConvertibleResult(debt+stock,debt,stock,self.bond_floor(rate,spread),
                                 straight,parity,n)

    def price(self, spot, rate, vol, spread=0., q=0., steps=1000):
        return self.price_binomial(spot,rate,vol,spread,q,steps)

    def price_from_market(self, market=None, ticker=None, vol_model="svi", vol=None,
                          spread=None, steps=1000, return_result=False, *,
                          spot=None, rate=None, dividend_yield=None, q=None):
        from derivpricing.instruments.equity.market_adapter import resolve_market

        market = resolve_market(market, ticker)
        spot_override = spot is not None
        rate_override = rate is not None
        if dividend_yield is not None and q is not None:
            raise ValueError("Use either q or dividend_yield, not both.")
        if q is not None:
            dividend_yield = q

        if spread is None:
            raise ValueError(
                "Convertible credit spread is required until a credit curve is available."
            )
        resolved_spot = float(market.spot if spot is None else spot)
        if rate is None:
            if not hasattr(market, "get_rate"):
                raise ValueError("Convertible pricing requires a MarketSnapshot rate")
            rate = float(market.get_rate(self.days))
        else:
            rate = float(rate)
        if dividend_yield is None:
            if not hasattr(market, "get_dividend_yield"):
                raise ValueError(
                    "Convertible pricing requires dividend_yield; pass it explicitly."
                )
            q = float(market.get_dividend_yield(self.days))
        else:
            q = float(dividend_yield)
        spot = resolved_spot

        if vol is not None:
            volatility = float(vol)
        elif self.conversion_ratio == 0:
            # Debt-only behavior: no equity volatility lookup is required.
            volatility = 0.0
        else:
            conversion_strike = self.face / self.conversion_ratio
            engine = getattr(market, "vol_engine", None)
            if vol_model == "svi" and engine is not None:
                try:
                    engine._ensure_svi()
                except (ValueError, ArithmeticError) as exc:
                    raise ValueError(
                        f"No supported SVI volatility coverage at days={self.days}. "
                        "Use vol_model='manual' with an explicit vol for this maturity."
                    ) from exc
                svi = getattr(engine, "svi_params", None)
                if svi is not None and not svi.empty:
                    available_days = sorted(set(int(value) for value in svi["days"]))
                    if (
                        self.days < min(available_days)
                        or self.days > max(available_days) + 30
                    ):
                        raise ValueError(
                            f"SVI maturity coverage is {min(available_days)} to "
                            f"{max(available_days)} days; requested {self.days} days. "
                            "Use vol_model='manual' with an explicit vol for this maturity."
                        )
            try:
                volatility = float(market.get_iv(conversion_strike, self.days, model=vol_model))
            except (KeyError, AttributeError, ValueError) as exc:
                if vol_model == "manual":
                    raise ValueError("vol_model='manual' requires an explicit vol input") from exc
                raise ValueError(
                    f"No convertible conversion-strike volatility at strike={conversion_strike:g} "
                    f"and days={self.days}. Provide vol_model='manual' with an explicit vol."
                ) from exc
        market.resolved_market_inputs = {
            "spot": {
                "value": spot,
                "source": (
                    "manual_override"
                    if spot_override
                    else market.data_sources.get("spot", "market_derived")
                ),
            },
            "rate": {
                "value": rate,
                "source": "manual_override" if rate_override else "market_derived",
            },
            "dividend_yield": {
                "value": q,
                "source": (
                    "manual_override"
                    if dividend_yield is not None
                    else market.data_sources.get("dividend_yield", "market_derived")
                ),
            },
            "volatility": {
                "value": volatility,
                "source": "manual_override" if vol is not None else vol_model,
            },
            "credit_spread": {"value": spread, "source": "manual_override"},
        }
        return self.price_binomial(
            spot, rate, volatility, spread, q, steps, return_result
        )

    def greeks_from_market(self, market=None, ticker=None, vol_model="svi", vol=None,
                           spread=None, q=None, steps=1000, bump=.02, *,
                           spot=None, rate=None, dividend_yield=None):
        from derivpricing.instruments.equity.market_adapter import resolve_market

        market = resolve_market(market, ticker)
        if spread is None:
            raise ValueError(
                "Convertible credit spread is required until a credit curve is available."
            )
        spot_override = spot is not None
        rate_override = rate is not None
        yield_override = dividend_yield is not None or q is not None
        spot = float(market.spot if spot is None else spot)
        rate = float(
            market.get_rate(self.days) if rate is None else rate
        )
        if dividend_yield is not None and q is not None:
            raise ValueError("Use either q or dividend_yield, not both.")
        if dividend_yield is not None:
            q = float(dividend_yield)
        elif q is None:
            q = float(market.get_dividend_yield(self.days))

        if vol is not None:
            volatility = float(vol)
        elif self.conversion_ratio == 0:
            volatility = 0.0
        else:
            conversion_strike = self.face / self.conversion_ratio
            volatility = float(market.get_iv(conversion_strike, self.days, model=vol_model))

        if volatility <= 0.001:
            raise ValueError("Convertible bond greeks require positive volatility above 0.001")
        market.resolved_market_inputs = {
            "spot": {
                "value": spot,
                "source": (
                    "manual_override"
                    if spot_override
                    else market.data_sources.get("spot", "market_derived")
                ),
            },
            "rate": {
                "value": rate,
                "source": "manual_override" if rate_override else "market_derived",
            },
            "dividend_yield": {
                "value": q,
                "source": "manual_override" if yield_override else "market_derived",
            },
            "volatility": {
                "value": volatility,
                "source": "manual_override" if vol is not None else vol_model,
            },
            "credit_spread": {"value": spread, "source": "manual_override"},
        }
        return self.greeks(spot, rate, volatility, spread, q, steps, bump)

    def greeks(self, spot, rate, vol, spread=0., q=0., steps=1000, bump=.02):
        """Per share-price unit, vol point and rate/spread bp. Fixed contract dates."""
        if vol <= .001 or not 0 < bump < 1:
            raise ValueError("Use vol > .001 and a relative spot bump in (0,1).")
        def pv(s=spot,r=rate,v=vol,z=spread):
            return self.price(s,r,v,z,q,steps)
        h = spot*bump
        base, up, down = pv(), pv(spot+h), pv(spot-h)
        credit = ((pv(z=spread+.0001)-pv(z=spread-.0001))/2 if spread >= .0001
                  else pv(z=spread+.0001)-base)
        return dict(delta=(up-down)/(2*h),gamma=(up-2*base+down)/h**2,
                    vega=5*(pv(v=vol+.001)-pv(v=vol-.001)),
                    rho=(pv(r=rate+.0001)-pv(r=rate-.0001))/2,cs01=credit)
