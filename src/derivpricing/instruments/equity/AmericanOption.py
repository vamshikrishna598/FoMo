"""American equity options using CRR, PSOR and Longstaff-Schwartz.

Prices per share. ACT/365, flat continuous rate, constant volatility and
continuous dividend yield (all decimals). PDE also takes cash dividends.
Exercise is allowed at every tree date. Increase steps for continuous exercise.
"""
from dataclasses import dataclass
from math import exp, expm1, isfinite, log, sqrt

import numpy as np


@dataclass(frozen=True)
class LSMResult:
    price: float
    standard_error: float
    paths: int

    @property
    def ci95(self):
        radius = 1.96 * self.standard_error
        return self.price - radius, self.price + radius


@dataclass(frozen=True)
class AmericanOption:
    strike: float
    days: int
    option_type: str

    def __post_init__(self):
        if self.option_type not in ("call", "put"):
            raise ValueError("Use 'call' or 'put'.")
        if not isfinite(self.strike) or self.strike <= 0:
            raise ValueError("Strike must be positive and finite.")
        if not isfinite(self.days) or self.days < 0:
            raise ValueError("Days must be finite and nonnegative.")

    def payoff(self, terminal_spot):
        difference = np.asarray(terminal_spot, dtype=float) - self.strike
        return np.maximum(difference if self.option_type == "call" else -difference, 0.)

    def _tree(self, spot, rate, vol, steps, q, american=True, record=False):
        if not all(map(isfinite, (spot, rate, vol, q))) or spot <= 0 or vol < 0:
            raise ValueError("Use finite inputs, positive spot and nonnegative volatility.")
        if not isinstance(steps, (int, np.integer)) or steps < 1:
            raise ValueError("Steps must be a positive integer.")
        if self.days == 0:
            return float(self.payoff(spot)), []

        dt = self.days / (365 * steps)
        carry = (rate - q) * dt
        if vol == 0:
            # With deterministic stock prices there is only one path.
            if record:
                raise ValueError("A single deterministic path cannot map a boundary.")
            times = np.arange(steps + 1) * dt
            stock = spot * np.exp((rate - q) * times)
            pv = np.exp(-rate * times) * self.payoff(stock)
            return float(pv.max() if american else pv[-1]), []

        h = vol * sqrt(dt)
        if abs(carry) >= h:
            raise ValueError("Increase steps to obtain a valid CRR probability.")
        p = expm1(carry + h) / expm1(2 * h)
        discount = exp(-rate * dt)

        # At level i, node j has j up moves and i-j down moves.
        j = np.arange(steps + 1)
        values = self.payoff(spot * np.exp((2 * j - steps) * h))
        boundary = []

        for i in range(steps - 1, -1, -1):
            hold = discount * (p * values[1:] + (1 - p) * values[:-1])
            if not american:
                values = hold
                continue

            stock = spot * np.exp((2 * j[:i + 1] - i) * h)
            exercise = self.payoff(stock)
            values = np.maximum(exercise, hold)

            if record:
                # Ignore numerical ties. Only report dates with strict exercise.
                nodes = stock[exercise > hold + 1e-12 * self.strike]
                if nodes.size:
                    edge = nodes.max() if self.option_type == "put" else nodes.min()
                    boundary.append((i * self.days / steps, float(edge)))

        return float(values[0]), boundary[::-1]

    def price_binomial(self, spot, rate, vol, steps=1000, q=0.0):
        """American value including the right to exercise immediately."""
        return self._tree(spot, rate, vol, steps, q)[0]

    def price_pde(self, spot, rate, vol, space_steps=600, time_steps=400,
                  q=0.0, omega=1.3, tol=1e-9, max_iter=2000, dividends=(), american=True):
        """Crank-Nicolson on log stock prices with red-black PSOR.

        dividends is a list of (elapsed ex-day, cash per share). Use q=0
        with cash dividends. Set american=False for a matched European price.
        """
        from scipy.interpolate import CubicSpline

        if not all(map(isfinite, (spot, rate, vol, q))) or spot <= 0 or vol < 0:
            raise ValueError("Use finite inputs, positive spot and nonnegative volatility.")
        if not all(isinstance(n, (int, np.integer)) and n > 0
                   for n in (space_steps, time_steps, max_iter)) or space_steps < 4:
            raise ValueError("Use positive integer counts and at least four space steps.")
        if not 0 < omega < 2 or not 0 < tol < float("inf"):
            raise ValueError("Require 0 < omega < 2 and positive finite tolerance.")
        events = {}
        for day, amount in dividends:
            if q or not 0 < day < self.days or not isfinite(amount) or amount < 0:
                raise ValueError("Use q=0, positive ex-days before expiry and nonnegative cash.")
            if amount:
                events[day] = events.get(day, 0.) + amount
        if not self.days:
            return float(self.payoff(spot))
        if vol == 0:
            # Deterministic stock path, including both sides of each cash jump.
            times = sorted(set(np.linspace(0, self.days, time_steps+1)) | set(events))
            s, last, best = spot, 0., 0.
            for day in times:
                s *= exp((rate-q)*(day-last)/365)
                df = exp(-rate*day/365)
                best = max(best, df*self.payoff(s))
                s = max(0., s-events.get(day, 0.))
                best = max(best, df*self.payoff(s))
                last = day
            return float(best if american else df*self.payoff(s))

        # Center the grid on the strike so the payoff kink lies on a node.
        T = self.days / 365
        dates = sorted(set(np.linspace(0, self.days, time_steps+1)) | set(events))
        mu = rate - q - 0.5 * vol**2
        n = (space_steps + 1) // 2
        dx = (abs(log(spot / self.strike)) + abs(mu) * T + 8 * vol * sqrt(T)) / n
        if events:
            dx += np.log1p(sum(events.values()) / self.strike) / n
        stock = self.strike * np.exp(np.arange(-n, n + 1) * dx)
        exercise = self.payoff(stock)
        v = exercise.copy()

        # Half-step weights. Use one-sided drift if central weights go negative.
        drift = mu / dx
        diffusion = max((vol / dx)**2, abs(drift))
        edge = -1 if self.option_type == "call" else 0
        for left, right in reversed(list(zip(dates, dates[1:]))):
            dt = (right-left) / 365
            a, c = dt * (diffusion - drift) / 4, dt * (diffusion + drift) / 4
            b = a + c + rate * dt / 2
            rhs = a * v[:-2] + (1 - b) * v[1:-1] + c * v[2:]
            t = (self.days-left) / 365
            forward_pv = stock[edge] * exp(-q*t) - self.strike * exp(-rate*t)
            hold_edge = forward_pv if self.option_type == "call" else -forward_pv
            if events and self.option_type == "call":
                hold_edge = v[-1] + self.strike * (1-exp(-rate*dt))
            v[edge] = max(exercise[edge], hold_edge) if american else hold_edge

            for _ in range(max_iter):
                previous = v.copy()
                for start in (1, 2):  # Odd nodes first, then even nodes.
                    i = slice(start, -1, 2)
                    hold = (rhs + a * v[:-2] + c * v[2:]) / (1 + b)
                    relaxed = v[i] + omega * (hold[start - 1::2] - v[i])
                    v[i] = np.maximum(exercise[i], relaxed) if american else relaxed
                if np.max(np.abs(v - previous)) < tol:
                    break
            else:
                raise RuntimeError("PSOR failed to converge. Adjust omega or time_steps.")

            if left in events:
                # Roll back across S_after = max(S_before - cash, 0).
                zero = self.strike * exp(-rate*t) if self.option_type == "put" else 0.
                if american:
                    zero = max(zero, float(self.payoff(0.)))
                after = np.maximum(stock-events[left], 0.)
                v = np.interp(after, np.r_[0., stock], np.r_[zero, v])
                if american:
                    v = np.maximum(v, exercise)  # Exercise just before the jump.

        value = float(CubicSpline(stock, v)(spot))
        return max(float(self.payoff(spot)) if american else 0., value)

    def price_lsm(self, spot, rate, vol, paths=100_000, seed=42, steps=120,
                  q=0., train_paths=50_000, return_result=False, control=True):
        """Fit a scaled quadratic policy, then value it on independent GBM paths.

        control=True regresses the incremental premium over European value.
        False uses ordinary discounted cash flows. Separate random streams are
        used for policy training and valuation. SE covers valuation paths
        conditional on the fitted policy. No scheduled cash dividends here.
        """
        if not all(map(isfinite, (spot, rate, vol, q))) or spot <= 0 or vol < 0:
            raise ValueError("Invalid spot, rate, yield or volatility.")
        for count, minimum in [(steps, 1), (paths, 2), (train_paths, 10)]:
            if not isinstance(count, (int, np.integer)) or count < minimum:
                raise ValueError("Require steps >= 1, paths >= 2 and train_paths >= 10.")
        if not self.days or not vol:
            value = self.price_binomial(spot, rate, vol, steps, q)
            return LSMResult(value, 0., paths) if return_result else value

        dt = self.days / (365 * steps)
        discount = exp(-rate * dt)
        seed_sequence = np.random.SeedSequence(seed)
        train_rng, value_rng = (
            np.random.default_rng(stream)
            for stream in seed_sequence.spawn(2)
        )

        def advance(s, count, rng):
            z = rng.standard_normal(count)
            return s * np.exp((rate - q - vol**2 / 2) * dt + vol * sqrt(dt) * z)

        from scipy.special import ndtr

        def european(s, i):
            # Known value of keeping the option to expiry, at time i.
            if not control:
                return 0.
            tau = (steps-i)*dt
            width = vol*sqrt(tau)
            d1 = (np.log(s/self.strike)+(rate-q+vol**2/2)*tau)/width
            sign = 1 if self.option_type == "call" else -1
            return sign*(s*exp(-q*tau)*ndtr(sign*d1)
                         - self.strike*exp(-rate*tau)*ndtr(sign*(d1-width)))

        # Train backwards. Each target is the discounted cash flow of a path.
        policy = {}
        exercise_now = False
        if not (self.option_type == "call" and q == 0 and rate >= 0):
            stock = np.empty((steps + 1, train_paths))
            stock[0] = spot
            for i in range(1, steps + 1):
                stock[i] = advance(stock[i-1], train_paths, train_rng)
            cash = np.zeros(train_paths) if control else self.payoff(stock[-1])
            for i in range(steps - 1, 0, -1):
                cash *= discount
                exercise = self.payoff(stock[i]) - european(stock[i], i)
                eligible = exercise > 0
                if eligible.sum() < 10:
                    continue
                x = stock[i, eligible] / self.strike - 1
                if np.ptp(x) <= 1e-10:
                    coef = np.array([cash[eligible].mean()])
                    center, scale = 0.0, 1.0
                else:
                    center = float(x.mean())
                    scale = float(x.std())
                    z = (x - center) / scale
                    design = np.polynomial.polynomial.polyvander(z, 2)
                    orthogonal, triangular = np.linalg.qr(
                        design, mode="reduced"
                    )
                    coef = np.linalg.solve(
                        triangular, orthogonal.T @ cash[eligible]
                    )
                policy[i] = (coef, center, scale)
                hold = np.polynomial.polynomial.polyval(
                    (x - center) / scale, coef
                )
                cash[eligible] = np.where(
                    exercise[eligible] > hold, exercise[eligible], cash[eligible]
                )
            exercise_now = self.payoff(spot) - european(spot, 0) > discount * cash.mean()
            del stock

        # European value is a control variate. Collect only the extra
        # value of exercise over selling an equivalent European option.
        # Evaluate forwards. Exercise at most once per path.
        if exercise_now:
            pv = np.full(paths, float(self.payoff(spot)))
        else:
            s = np.full(paths, spot, dtype=float)
            alive = np.ones(paths, dtype=bool)
            pv = np.full(paths, european(spot, 0))
            last = max(policy, default=0) if control else steps
            for i in range(1, last + 1):
                s = advance(s, paths, value_rng)
                if i in policy:
                    coef, center, scale = policy[i]
                    hold = np.polynomial.polynomial.polyval(
                        (s / self.strike - 1 - center) / scale, coef
                    )
                    exercise = self.payoff(s) - european(s, i)
                    stop = alive & (exercise > 0) & (exercise > hold)
                    pv[stop] += discount**i * exercise[stop]
                    alive[stop] = False
            if not control:
                pv[alive] = discount**steps * self.payoff(s[alive])


        se = 0. if np.ptp(pv) == 0 else float(pv.std(ddof=1)/sqrt(paths))
        result = LSMResult(float(pv.mean()), se, paths)
        return result if return_result else result.price

    def implied_volatility(self, spot, rate, mkt_price, q=0., dividends=()):
        """Invert the American PDE price. No unique IV on an exercise plateau."""
        from scipy.optimize import brentq

        if self.days == 0 or not isfinite(mkt_price) or mkt_price < 0:
            raise ValueError("Use positive maturity and a finite nonnegative quote.")

        def error(vol):
            return self.price_pde(spot, rate, vol, q=q, dividends=dividends) - mkt_price

        if error(0.) >= -1e-8:
            raise ValueError("Quote at or below zero-vol value. IV is not identifiable.")
        high = 0.5
        while error(high) < 0:
            if high >= 4:
                raise ValueError("No IV bracket through 400%. Check quote and inputs.")
            high *= 2
        return float(brentq(error, 0., high, xtol=1e-7))

    def greeks_from_market(self, market=None, ticker=None, engine="pde",
                           vol_model="svi", vol=None, steps=1000, q=None,
                           dividends=(), spot_bump=None, *,
                           spot=None, rate=None, dividend_yield=None):
        """Frozen-IV American greeks using binomial/PDE-compatible inputs."""
        from derivpricing.instruments.equity.market_adapter import (
            resolve_market,
            single_market_inputs,
        )

        market = resolve_market(market, ticker)
        spot, rate, volatility, snapshot_q = single_market_inputs(
            market,
            self.days,
            strike=self.strike,
            vol_model=vol_model,
            vol=vol,
            spot=spot,
            rate=rate,
            dividend_yield=dividend_yield,
        )
        if q is None:
            q = snapshot_q
        else:
            q = float(q)
            market.resolved_market_inputs["dividend_yield"] = {
                "value": q,
                "source": "manual_override",
            }
        return self.greeks(
            spot,
            rate,
            volatility,
            q=q,
            dividends=dividends,
            spot_bump=spot_bump,
            engine=engine,
            steps=steps,
        )

    def greeks(self, spot, rate, vol, q=0., dividends=(), spot_bump=None,
               engine="pde", steps=1000):
        """Fixed-vol bumps using the selected production valuation engine."""
        from dataclasses import replace

        h = spot * 0.005 if spot_bump is None else spot_bump
        if not 0 < h < spot or vol <= .001 or self.days < 1:
            raise ValueError("Require 0 < bump < spot, vol > .001 and at least one day.")

        if engine not in ("binomial", "pde"):
            raise ValueError("Greek revaluation supports binomial or pde.")

        def price(s=spot, r=rate, v=vol):
            if engine == "binomial":
                if dividends:
                    raise ValueError("Binomial Greeks do not support cash dividends.")
                return self.price_binomial(s, r, v, steps=steps, q=q)
            return self.price_pde(s, r, v, q=q, dividends=dividends)

        base, up, down = price(), price(spot+h), price(spot-h)
        # A one-day roll through an ex-date mixes the jump with time decay.
        theta = np.nan
        if all(d > 1 for d, amount in dividends):
            rolled = replace(self, days=self.days - 1)
            remaining = [(d-1, amount) for d, amount in dividends]
            rolled_value = (
                rolled.price_binomial(spot, rate, vol, steps=steps, q=q)
                if engine == "binomial"
                else rolled.price_pde(spot, rate, vol, q=q, dividends=remaining)
            )
            theta = rolled_value - base
        return dict(delta=(up-down)/(2*h), gamma=(up-2*base+down)/h**2,
                    vega=(price(v=vol+.001)-price(v=vol-.001))*5,
                    theta=theta, rho=(price(r=rate+.0001)-price(r=rate-.0001))/2)

    def validate(self, spot, rate, vol, q=0., steps=1000, paths=100_000, seed=42):
        """Compare engines under the same continuous yield, without cash dividends."""
        import pandas as pd

        tree = self.price_binomial(spot, rate, vol, steps, q)
        pde = self.price_pde(spot, rate, vol, q=q)
        mc = self.price_lsm(spot, rate, vol, paths, seed, q=q, return_result=True)
        european = self._tree(spot, rate, vol, steps, q, american=False)[0]
        if min(tree, pde) < self.payoff(spot)-1e-8 or tree < european-1e-8:
            raise AssertionError("Exercise lower bound failed.")
        if self.option_type == "call" and q == 0 and rate >= 0 and abs(tree-european)>1e-7:
            raise AssertionError("Unexpected call exercise premium.")
        return pd.DataFrame({"price": [tree, pde, mc.price],
                             "difference_vs_pde": [tree-pde, 0., mc.price-pde],
                             "standard_error": [np.nan, np.nan, mc.standard_error]},
                            index=["Binomial", "PDE", "LSM"])

    def early_exercise_premium(self, spot, rate, vol, steps=1000, q=0.0, dividends=()):
        """Use the same tree for both prices, or the same PDE for cash dividends."""
        if dividends:
            args = dict(q=q, dividends=dividends, time_steps=steps)
            return (self.price_pde(spot, rate, vol, **args)
                    - self.price_pde(spot, rate, vol, american=False, **args))
        american = self.price_binomial(spot, rate, vol, steps, q)
        european = self._tree(spot, rate, vol, steps, q, american=False)[0]
        return american - european

    def exercise_boundary(self, spot, rate, vol, steps=1000, q=0.0):
        """DataFrame of elapsed calendar days and sampled exercise thresholds.

        For nonnegative rates and yields, report the highest exercising put
        node or lowest exercising call node. Excludes expiry and empty dates.
        """
        import pandas as pd

        if rate < 0 or q < 0:
            raise ValueError("A single boundary assumes nonnegative rates and yields.")
        rows = self._tree(spot, rate, vol, steps, q, record=True)[1]
        return pd.DataFrame(rows, columns=["elapsed_days", "boundary_stock"])

    def price(self, ticker=None, engine="binomial", vol_model="svi", *,
              market=None, vol=None, steps=None, paths=100_000, seed=42,
              return_result=False, spot=None, rate=None, dividend_yield=None,
              q=None):
        """Use a zero-dividend volEngine snapshot and freeze its SVI IV.

        Assumes F = spot * exp(rate * T). For a continuous yield use
        price_binomial with explicit rate, volatility and q instead.
        """
        allowed = {"svi", "market_iv", "linear", "manual"}
        if engine not in ("binomial", "pde", "lsm") or vol_model not in allowed:
            raise ValueError("Choose binomial, pde or lsm with SVI, market_iv, linear or manual.")
        spot_override, rate_override, dividend_override = (
            spot,
            rate,
            dividend_yield,
        )
        if dividend_yield is not None and q is not None:
            raise ValueError("Use either q or dividend_yield, not both.")
        if q is not None:
            dividend_override = q
        if steps is None:
            steps = 120 if engine == "lsm" else 1000
        if return_result and engine != "lsm":
            raise ValueError("Only LSM returns a standard error.")
        if market is None:
            if not ticker:
                raise ValueError("Provide ticker or market.")
            from derivpricing.marketdata.snapshot import MarketSnapshot
            market = MarketSnapshot(ticker)
        elif ticker and ticker.upper() != market.ticker.upper():
            raise ValueError("The supplied market belongs to a different ticker.")

        spot = float(market.spot if spot is None else spot)
        if not isfinite(spot) or spot <= 0:
            raise ValueError("Invalid spot.")
        if self.days == 0:
            if engine == "lsm":
                return self.price_lsm(spot, 0., 0., paths, seed, steps, return_result=return_result)
            return float(self.payoff(spot))

        if not hasattr(market, "get_rate") or not hasattr(market, "get_dividend_yield"):
            raise TypeError(
                "Market-based pricing requires MarketSnapshot rate and dividend data."
            )
        resolved_rate = float(
            market.get_rate(self.days) if rate is None else rate
        )
        q = float(
            market.get_dividend_yield(self.days)
            if dividend_yield is None
            else dividend_yield
        )
        rate = resolved_rate

        from derivpricing.instruments.equity.market_adapter import (
            single_market_inputs,
        )

        spot, rate, iv, q = single_market_inputs(
            market,
            self.days,
            strike=self.strike,
            vol_model=vol_model,
            vol=vol,
            spot=spot_override,
            rate=rate_override,
            dividend_yield=dividend_override,
        )
        if iv is None or not isfinite(iv) or iv <= 0:
            raise ValueError("No valid SVI volatility at this strike and expiry.")
        if engine == "lsm":
            return self.price_lsm(
                spot,
                rate,
                iv,
                paths,
                seed,
                steps,
                q=q,
                return_result=return_result,
            )
        if engine == "pde":
            dividends = (
                market.get_discrete_dividends(self.days)
                if dividend_override is None
                and hasattr(market, "get_discrete_dividends")
                else ()
            )
            if dividends:
                return self.price_pde(
                    spot,
                    rate,
                    iv,
                    time_steps=steps,
                    q=0.0,
                    dividends=dividends,
                )
            return self.price_pde(spot, rate, iv, time_steps=steps, q=q)
        return self.price_binomial(spot, rate, iv, steps, q=q)

    def price_from_market(
        self,
        market=None,
        ticker=None,
        engine="binomial",
        vol_model="svi",
        vol=None,
        steps=None,
        paths=100_000,
        seed=42,
        return_result=False,
        *,
        spot=None,
        rate=None,
        dividend_yield=None,
        q=None,
    ):
        """Standard market-aware entry point."""
        return self.price(
            ticker=ticker,
            engine=engine,
            vol_model=vol_model,
            market=market,
            vol=vol,
            steps=steps,
            paths=paths,
            seed=seed,
            return_result=return_result,
            spot=spot,
            rate=rate,
            dividend_yield=dividend_yield,
            q=q,
        )
