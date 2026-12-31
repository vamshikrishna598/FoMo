"""European equity calls and puts in one file. Requires NumPy and SciPy.

Use ACT/365 calendar days, a continuously compounded annual rate and a
volatility input, both as decimals. Zero dividends. Values are
per share. price() accepts a ticker or a reusable volEngine snapshot.
"""
import warnings
from dataclasses import dataclass
from math import exp, expm1, isfinite, log, pi, sqrt

import numpy as np
from scipy.linalg import solve_banded
from scipy.special import ndtr


@dataclass(frozen=True)
class MonteCarloResult:
    price: float
    standard_error: float
    paths: int
    diagnostics: dict | None = None

    @property
    def ci95(self):
        radius = 1.96 * self.standard_error
        return self.price - radius, self.price + radius


@dataclass(frozen=True)
class CRRResult:
    """Transparent CRR resolution result, including convergence evidence."""

    price: float
    method: str
    terminal_steps: tuple[int, ...]
    estimated_error: float | None
    raw_prices: dict[int, float]
    iterations: int = 1


@dataclass(frozen=True)
class EuropeanOption:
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
        if self.option_type == "call":
            return np.maximum(difference, 0.0)
        return np.maximum(-difference, 0.0)

    def expiry_pnl(self, terminal_spot, premium):
        """Long position, ignoring fees and financing."""
        if not isfinite(premium) or premium < 0:
            raise ValueError("Premium must be finite and nonnegative.")
        return self.payoff(terminal_spot) - premium


    @staticmethod
    def _check_market(spot, rate, vol, q=0.0):
        if (
            not all(map(isfinite, (spot, rate, vol, q)))
            or spot <= 0
            or vol < 0
        ):
            raise ValueError("Require finite inputs, positive spot and nonnegative vol.")

    def price(self, ticker=None, engine="bsm", vol_model="svi", *, market=None,
              vol=None, paths=100_000, seed=None, steps_per_day=4,
              return_result=False, spot=None, rate=None, dividend_yield=None,
              heston_scheme="full_truncation", heston_min_steps_per_year=100,
              heston_steps_per_year=None,
              mc_diagnostics=False):
        """Price per share. Pass market=volEngine(...) to share quotes and fits.

        SVI supplies a single IV for BSM, MC, PDE or binomial. Local vol and
        Heston MC simulate state dynamics. For Heston use engine="fourier"
        as the reference. For MC, return_result=True also returns SE and CI.
        """
        allowed = {
            "market_iv": ("bsm", "mc", "binomial", "pde"),
            "linear": ("bsm", "mc", "binomial", "pde"),
            "svi": ("bsm", "mc", "binomial", "pde"),
            "local_vol": ("mc",),
            "heston": ("mc", "fourier"),
            "manual": ("bsm", "mc", "binomial", "pde"),
        }
        if engine not in allowed.get(vol_model, ()):
            raise ValueError(f"Unsupported engine/model pair. Choose from {allowed}")
        if return_result and engine != "mc":
            raise ValueError("return_result=True applies only to Monte Carlo.")
        spot_override, rate_override, dividend_override = (
            spot,
            rate,
            dividend_yield,
        )
        if vol_model == "manual":
            if vol is None:
                raise ValueError("vol_model='manual' requires an explicit vol input")
            if market is None:
                if not ticker:
                    raise ValueError("Provide ticker or market for manual pricing")
                from derivpricing.marketdata.snapshot import MarketSnapshot
                market = MarketSnapshot(ticker)
            if ticker and ticker.upper() != market.ticker.upper():
                raise ValueError("The supplied market belongs to a different ticker.")
            from derivpricing.instruments.equity.market_adapter import (
                single_market_inputs,
            )

            resolved_spot, resolved_rate, _, q = single_market_inputs(
                market,
                self.days,
                strike=self.strike,
                vol_model="manual",
                vol=vol,
                spot=spot,
                rate=rate,
                dividend_yield=dividend_yield,
            )
            pricer = {"bsm": self.price_bsm, "mc": self.price_mc,
                      "binomial": self.price_binomial, "pde": self.price_pde}[engine]
            if engine == "mc":
                result = pricer(resolved_spot, resolved_rate, float(vol), paths, seed, q=q)
                return result if return_result else result.price
            return pricer(resolved_spot, resolved_rate, float(vol), q=q)

        if market is None:
            if not ticker:
                raise ValueError("Provide ticker or market.")
            if hasattr(ticker, "ticker"):
                market = ticker
            else:
                from derivpricing.marketdata.snapshot import MarketSnapshot
                market = MarketSnapshot(ticker)
        elif ticker and ticker.upper() != market.ticker.upper():
            raise ValueError("The supplied market belongs to a different ticker.")

        spot = float(market.spot if spot is None else spot)
        if self.days == 0:
            if engine == "mc":
                result = self.price_mc(spot, 0., 0., paths, seed)
                return result if return_result else result.price
            return float(self.payoff(spot))

        # Match the log-forward interpolation in get_svi_iv. Zero dividends.
        if hasattr(market, "get_forward"):
            snapshot_rate = float(
                market.get_rate(self.days) if rate is None else rate
            )
            q = float(
                market.get_dividend_yield(self.days)
                if dividend_yield is None
                else dividend_yield
            )
            rate = snapshot_rate
            forward = spot * exp((rate - q) * self.days / 365)
            log_f = log(forward)
        else:
            raise TypeError(
                "Market-based pricing requires MarketSnapshot rate and dividend data."
            )
        self._check_market(spot, rate, 0., q)

        if vol_model in ("market_iv", "linear", "svi"):
            from derivpricing.instruments.equity.market_adapter import (
                single_market_inputs,
            )

            spot, rate, iv, q = single_market_inputs(
                market,
                self.days,
                strike=self.strike,
                vol_model=vol_model,
                vol=vol,
                option_type=self.option_type,
                spot=spot_override,
                rate=rate_override,
                dividend_yield=dividend_override,
            )
            if iv is None or not isfinite(iv) or iv <= 0:
                raise ValueError("No valid SVI volatility at this strike and expiry.")
            if engine != "mc":
                pricer = {"bsm": self.price_bsm, "binomial": self.price_binomial,
                          "pde": self.price_pde}[engine]
                return pricer(spot, rate, iv, q=q)
            result = self.price_mc(spot, rate, iv, paths, seed, q=q)
        else:
            params = None
            if vol_model == "heston":
                params = getattr(market, "heston_params", None)
                if params is None:
                    params = (
                        market.get_heston_params()
                        if hasattr(market, "get_heston_params")
                        else market.calibrate_heston()
                    )
                elif hasattr(market, "get_heston_params"):
                    params = market.get_heston_params()
                if engine == "fourier":
                    from derivpricing.analytics.implied_vol import HestonModel
                    call = HestonModel(**params).call(
                        spot, self.strike, self.days, rate, q
                    )
                    if self.option_type == "put":
                        return (
                            call
                            - spot * exp(-q * self.days / 365)
                            + self.strike * exp(-rate * self.days / 365)
                        )
                    return call
            result = self._dynamic_mc(
                market,
                exp(log_f),
                params,
                paths,
                seed,
                steps_per_day,
                rate=rate,
                heston_scheme=heston_scheme,
                min_steps_per_year=heston_min_steps_per_year,
                steps_per_year=heston_steps_per_year,
                include_diagnostics=mc_diagnostics,
            )
        return result if return_result else result.price

    def price_from_market(
        self,
        market=None,
        ticker=None,
        engine="bsm",
        vol_model="svi",
        vol=None,
        paths=100_000,
        seed=None,
        steps_per_day=4,
        return_result=False,
        *,
        spot=None,
        rate=None,
        dividend_yield=None,
        heston_scheme="full_truncation",
        heston_min_steps_per_year=100,
        heston_steps_per_year=None,
        mc_diagnostics=False,
    ):
        """Standard market-aware entry point."""
        return self.price(
            ticker=ticker,
            engine=engine,
            vol_model=vol_model,
            market=market,
            vol=vol,
            paths=paths,
            seed=seed,
            steps_per_day=steps_per_day,
            return_result=return_result,
            spot=spot,
            rate=rate,
            dividend_yield=dividend_yield,
            heston_scheme=heston_scheme,
            heston_min_steps_per_year=heston_min_steps_per_year,
            heston_steps_per_year=heston_steps_per_year,
            mc_diagnostics=mc_diagnostics,
        )

    def _dynamic_mc(
        self,
        market,
        forward,
        params,
        paths,
        seed,
        steps_per_day,
        rate=None,
        heston_scheme="full_truncation",
        min_steps_per_year=100,
        steps_per_year=None,
        include_diagnostics=False,
    ):
        """Simulate log(S/F). The deterministic forward curve absorbs carry."""
        if not isinstance(paths, (int, np.integer)) or paths < 2:
            raise ValueError("Use at least two paths.")
        if not isinstance(steps_per_day, (int, np.integer)) or steps_per_day < 1:
            raise ValueError("Use a positive integer steps_per_day.")
        if steps_per_year is not None and (
            not isinstance(steps_per_year, (int, np.integer)) or steps_per_year < 1
        ):
            raise ValueError("heston_steps_per_year must be a positive integer.")
        rng = np.random.default_rng(seed)
        x = np.zeros(paths)
        steps = (
            int(max(1, np.ceil(self.days / 365.0 * steps_per_year)))
            if steps_per_year is not None
            else int(np.ceil(self.days * steps_per_day))
        )
        if params is None:
            # Keep whole day boundaries for integer tenors. Spend up to four
            # substeps per day on short trades without quadrupling long runs.
            floor = min(4, max(1, int(124 / self.days)))
            steps = max(steps, int(np.ceil(self.days * floor)))
        dt = self.days / (365 * steps)
        annualized_steps = float(
            steps_per_year
            if steps_per_year is not None
            else 365 * steps_per_day
        )

        if params is None:
            grids = self._local_grids(market, steps)
            saved = []
            first_sigma = None
            outside_count = 0
            outside = np.zeros(paths, dtype=bool)
            for k, sigma in grids:
                if include_diagnostics and steps <= 3000:
                    saved.append((k, sigma))
                if first_sigma is None:
                    first_sigma = float(np.interp(0., k, sigma))
                beyond = (x < k[0]) | (x > k[-1])
                outside |= beyond
                outside_count += int(beyond.sum())
                # Hold local volatility flat beyond each observed wing.
                # Uniform log-strike grid, with flat continuation at both ends.
                u = np.clip((x-k[0]) * ((len(k)-1)/(k[-1]-k[0])), 0., len(k)-1)
                j = np.minimum(u.astype(np.intp), len(k)-2)
                a = (sigma[j] + (u-j)*(sigma[j+1]-sigma[j])) * sqrt(dt)
                x += a * (rng.standard_normal(paths) - 0.5 * a)
            if outside.any():
                warnings.warn(f"Flat local-vol wings used by {outside.mean():.2%} of paths.",
                              RuntimeWarning, stacklevel=3)
        else:
            # Full-truncation Euler for variance and log-Euler for stock.
            if heston_scheme != "full_truncation":
                raise ValueError(
                    "Only the investigated full_truncation Heston scheme is "
                    "supported; QE is not justified for this log-Euler implementation."
                )
            if not isinstance(min_steps_per_year, (int, np.integer)) or min_steps_per_year < 1:
                raise ValueError("heston_min_steps_per_year must be a positive integer.")
            if annualized_steps < min_steps_per_year:
                warnings.warn(
                    "Coarse Heston time grid: "
                    f"{annualized_steps} annualized steps below the diagnostic "
                    f"floor {min_steps_per_year}. Results can show material "
                    "variance-proposal and discretization bias.",
                    RuntimeWarning,
                    stacklevel=3,
                )
            v = np.full(paths, params["v0"], dtype=float)
            rho, xi = params["rho"], params["xi"]
            negative_proposals = 0
            for _ in range(steps):
                z = rng.standard_normal(paths)
                zv = rho*z + sqrt(1 - rho**2) * rng.standard_normal(paths)
                positive = np.maximum(v, 0.)
                a = np.sqrt(positive * dt)
                x += a * (z - 0.5 * a)
                proposal = (
                    v
                    + params["kappa"] * (params["theta"] - positive) * dt
                    + xi * a * zv
                )
                negative_proposals += int(np.count_nonzero(proposal < 0))
                # Full truncation changes the diffusion/drift inputs, not the
                # simulated variance state used in the next Euler proposal.
                v = proposal
            # The independent event multiplier commutes with terminal diffusion.
            if params.get("event_variance") and self.days >= params["event_day"]:
                jump = params["event_variance"]
                x += sqrt(jump)*rng.standard_normal(paths) - 0.5*jump

        if rate is None:
            raise ValueError("A risk-free rate is required to discount dynamic simulations.")
        discount = exp(-rate * self.days / 365)
        terminal = forward * np.exp(x)
        payoffs = discount * self.payoff(terminal)
        if params is None:
            # The log-Euler step preserves E[S_T/F_T] = 1 conditionally.
            # Fix the hedge before simulation, independently of simulated payoffs.
            scale = max(first_sigma * sqrt(self.days/365), 1e-12)
            hedge = float(ndtr(log(forward/self.strike)/scale + scale/2))
            if self.option_type == "put":
                hedge -= 1.
            payoffs -= discount * hedge * (terminal-forward)
        if not np.isfinite(payoffs).all():
            raise ArithmeticError("Nonfinite simulated payoff.")
        diagnostics = None
        if params is None and include_diagnostics:
            from derivpricing.analytics.local_check import forward_call

            diagnostics = {
                "actual_steps": steps,
                "wing_path_fraction": float(outside.mean()),
                "wing_step_fraction": outside_count / (steps*paths),
                "forward_control": hedge,
            }
            width = max(1.5, abs(log(self.strike/forward))+.5,
                        7*first_sigma*sqrt(self.days/365))
            if width <= 8 and steps <= 3000:
                cases = (("local_pde", 1., 16001), ("coarse_pde", 1., 8001),
                         ("wing_low", .75, 16001), ("wing_high", 1.25, 16001))
                for label, factor, size in cases:
                    value = forward_call(saved, self.days/365, forward, self.strike,
                                         discount, size=size, width=width, wing_scale=factor)
                    if self.option_type == "put":
                        value -= discount * (forward-self.strike)
                    diagnostics[label] = value
                diagnostics["mesh_change"] = diagnostics["local_pde"] - diagnostics["coarse_pde"]
            else:
                diagnostics["pde_warning"] = "Outside independent check grid limits"
        if params is not None and include_diagnostics:
            terminal_factor = np.exp(x)
            martingale = float(terminal_factor.mean())
            martingale_se = float(
                terminal_factor.std(ddof=1) / sqrt(paths)
            )
            diagnostics = {
                "scheme": "full_truncation Euler variance, log-Euler stock",
                "actual_steps": steps,
                "annualized_steps": annualized_steps,
                "negative_variance_proposals": negative_proposals,
                "negative_variance_proposal_frequency": (
                    negative_proposals / (paths * steps)
                ),
                "terminal_stock_martingale": martingale,
                "martingale_standard_error": martingale_se,
                "martingale_within_4se": (
                    abs(martingale - 1.0) <= 4.0 * martingale_se
                ),
                "feller_margin": (
                    2.0 * params["kappa"] * params["theta"] - params["xi"] ** 2
                ),
            }
        return MonteCarloResult(
            float(payoffs.mean()),
            float(payoffs.std(ddof=1) / sqrt(paths)),
            int(paths),
            diagnostics,
        )

    def _local_grids(self, market, steps):
        """Use Dupire on the shared smile range with a short-end SVI extension."""
        engine = market.vol_engine if hasattr(market, "vol_engine") else market
        engine._ensure_svi()
        p = engine.svi_params.sort_values("days")
        d = p.days.to_numpy(float)
        if len(d) < 2 or d[0] <= 0 or self.days > d[-1]:
            raise ValueError("Need two positive SVI maturities covering expiry.")
        vols_df = market.vols_df if hasattr(market, "vols_df") else engine.vols_df
        quotes = getattr(engine, "svi_quotes", vols_df).groupby("days")
        bounds = quotes.log_moneyness.agg(["min", "max"]).loc[d].to_numpy()
        forwards = quotes.forward.first().loc[d].to_numpy()
        for i in range(steps):
            t = (i + .5) * self.days / steps
            if t < d[0]:
                # w(k,t) = t / T1 * w(k,T1). Cancel t before evaluating at zero.
                row = p.iloc[0]
                k = np.linspace(*bounds[0], 513)
                y = k - row.m
                r = np.hypot(y, row.sigma)
                w = row.a + row.b * (row.rho*y + r)
                wk = row.b * (row.rho + y/r)
                wkk = row.b * row.sigma**2 / r**3
                u = t / d[0]
                if np.any(w <= 0):
                    raise ValueError("Nonpositive SVI variance on the first smile.")
                g = (1-k*wk/(2*w))**2 - u*wk**2/4*(1/w + u/4) + u*wkk/2
                if np.any(g <= 1e-10):
                    raise ValueError("Unstable short-end Dupire denominator.")
                sigma = np.sqrt((365/d[0]) * w/g)
            else:
                j = int(np.searchsorted(d, t, side="right"))
                lo = max(bounds[j-1, 0], bounds[j, 0])
                hi = min(bounds[j-1, 1], bounds[j, 1])
                if lo >= hi:
                    raise ValueError("Adjacent smiles have no shared strike range.")
                k = np.linspace(lo, hi, 513)
                f = exp(float(np.interp(t, d, np.log(forwards))))
                sigma = engine.dupire_vol(f * np.exp(k), t)
            if not np.isfinite(sigma).all():
                raise ValueError(f"Invalid local volatility at day {t:g}.")
            yield k, sigma

    def price_bsm(self, spot, rate, vol, q=0.0):
        """Use the project's BlackScholesModel when installed, else use the formula below."""
        self._check_market(spot, rate, vol, q)
        T = self.days / 365
        if T == 0 or vol == 0:
            return float(exp(-rate*T) * self.payoff(spot * exp((rate-q)*T)))

        try:
            from derivpricing.models.black_scholes import BlackScholesModel
        except ModuleNotFoundError as exc:
            # Standalone mode. Do not suppress missing dependencies inside the project.
            if exc.name not in ("derivpricing", "derivpricing.models",
                                "derivpricing.models.black_scholes"):
                raise
            std = vol * sqrt(T)
            d1 = (
                log(spot / self.strike)
                + (rate - q + 0.5 * vol**2) * T
            ) / std
            d2 = d1 - std
            discounted_strike = self.strike * exp(-rate * T)
            if self.option_type == "call":
                return float(
                    spot * exp(-q*T) * ndtr(d1)
                    - discounted_strike * ndtr(d2)
                )
            return float(
                discounted_strike * ndtr(-d2)
                - spot * exp(-q*T) * ndtr(-d1)
            )

        model = BlackScholesModel(
            spot,
            self.strike,
            rate,
            vol,
            T,
            dividend_yield=q,
        )
        if self.option_type == "call":
            return float(model.BSM_call())
        return float(model.BSM_put())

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
        """Frozen-volatility BSM greeks using one reusable MarketSnapshot."""
        from derivpricing.instruments.equity.market_adapter import (
            resolve_market,
            single_market_inputs,
        )

        market = resolve_market(market, ticker)
        spot, rate, volatility, q = single_market_inputs(
            market, self.days, strike=self.strike, vol_model=vol_model, vol=vol,
            option_type=self.option_type,
            spot=spot, rate=rate, dividend_yield=dividend_yield
        )
        return self.greeks(spot, rate, volatility, q)

    def forward(self, spot, rate, q=0.0):
        """Return the ACT/365 risk-neutral forward for this option."""
        if (
            not all(map(isfinite, (spot, rate, q)))
            or spot <= 0
            or self.days < 0
        ):
            raise ValueError("Require finite carry and positive spot.")
        return float(spot * exp((rate - q) * self.days / 365))

    def greeks(self, spot, rate, vol, q=0.0):
        """BSM per share. Vega per vol point, theta per calendar day, rho per bp."""
        self._check_market(spot, rate, vol, q)
        if self.days == 0 or vol == 0:
            raise ValueError("Use positive time and volatility for these Greeks.")

        T = self.days / 365
        std = vol * sqrt(T)
        d1 = (log(spot / self.strike) + (rate - q + 0.5 * vol**2) * T) / std
        d2 = d1 - std
        pdf = exp(-0.5 * d1**2) / sqrt(2 * pi)
        sign = 1 if self.option_type == "call" else -1
        bond = sign * self.strike * exp(-rate * T) * float(ndtr(sign * d2))
        yield_term = sign * q * spot * exp(-q*T) * float(ndtr(sign*d1))

        return {
            "delta": sign * exp(-q*T) * float(ndtr(sign * d1)),
            "gamma": exp(-q*T) * pdf / (spot * std),
            "vega": spot * exp(-q*T) * pdf * sqrt(T) / 100,
            "theta": (
                -spot * exp(-q*T) * pdf * vol / (2 * sqrt(T))
                - rate * bond
                + yield_term
            ) / 365,
            "rho": T * bond / 10_000,
        }

    def greeks_fd(self, spot, rate, vol, q=0.0):
        """Central differences of BSM price in the same units as greeks()."""
        from dataclasses import replace

        self._check_market(spot, rate, vol, q)
        if self.days == 0 or vol == 0:
            raise ValueError("Use positive time and volatility for these Greeks.")

        ds = spot * 1e-4
        dv = min(1e-4, vol / 2)
        dr = 1e-4
        dt = min(0.01, self.days / 2)  # Fraction of a calendar day
        price = self.price_bsm
        up = price(spot + ds, rate, vol, q)
        down = price(spot - ds, rate, vol, q)
        # As the clock advances, time remaining decreases.
        later = replace(self, days=self.days - dt).price_bsm(spot, rate, vol, q)
        earlier = replace(self, days=self.days + dt).price_bsm(spot, rate, vol, q)

        return {
            "delta": (up - down) / (2 * ds),
            "gamma": (up - 2 * price(spot, rate, vol, q) + down) / ds**2,
            "vega": (
                price(spot, rate, vol + dv, q)
                - price(spot, rate, vol - dv, q)
            )
            / (2 * dv * 100),
            "theta": (later - earlier) / (2 * dt),
            "rho": (
                price(spot, rate + dr, vol, q)
                - price(spot, rate - dr, vol, q)
            ) / (2 * dr * 10_000),
        }

    def compare_greeks(self, spot, rate, vol):
        """Compare closed-form sensitivities against independent price bumps."""
        import pandas as pd

        df = pd.DataFrame({"analytical": self.greeks(spot, rate, vol),
                           "finite_difference": self.greeks_fd(spot, rate, vol)})
        df["abs_error"] = (df.analytical - df.finite_difference).abs()
        return df

    def compare_delta_hedging(self, spot, rate, vol, paths=100_000, seed=42,
                              cost_bps=0.0, realized_vol=None):
        """Short one call, hedge with stock. Terminal USD per share.

        Start Monday. Trade weekdays vs Mondays, ignoring holidays.
        ACT/365, risk-neutral GBM, flat hedge IV, cash-settled expiry.
        Costs apply to all stock trades, including entry and liquidation.
        """
        import pandas as pd

        self._check_market(spot, rate, vol)
        sigma = vol if realized_vol is None else realized_vol
        if self.option_type != "call" or vol <= 0 or self.days <= 0 or int(self.days) != self.days:
            raise ValueError("Use a call with positive IV and positive whole calendar days.")
        if not isinstance(paths, (int, np.integer)) or paths < 2:
            raise ValueError("Use at least two paths.")
        if not all(isfinite(x) and x >= 0 for x in (sigma, cost_bps)):
            raise ValueError("Simulation volatility and costs must be nonnegative.")

        # Sell the option and buy the initial delta. Row 0 daily, row 1 weekly.
        rng = np.random.default_rng(seed)
        S = np.full(paths, spot, dtype=float)
        shares = np.full((2, paths), self.greeks(spot, rate, vol)["delta"])
        cash = self.price_bsm(spot, rate, vol) - shares * S
        fee = cost_bps / 10_000
        costs = fee * shares * S
        days = int(self.days)
        last = 0
        for day in range(1, days + 1):
            if day % 7 >= 5 and day != days:
                continue
            dt = (day - last) / 365
            last = day
            S *= np.exp((rate - 0.5*sigma**2)*dt + sigma*sqrt(dt)*rng.standard_normal(paths))
            cash *= exp(rate*dt)
            costs *= exp(rate*dt)

            if day == days:
                break
            T = (days - day) / 365
            delta = ndtr((np.log(S/self.strike) + (rate + 0.5*vol**2)*T) / (vol*sqrt(T)))
            active = 2 if day % 7 == 0 else 1
            trade = (delta - shares[:active]) * S
            cash[:active] -= trade
            costs[:active] += fee * np.abs(trade)
            shares[:active] = delta

        # Liquidate stock, pay the call holder and deduct accumulated costs.
        gross = cash + shares*S - self.payoff(S)
        costs += fee * np.abs(shares) * S
        net = gross - costs
        return pd.DataFrame({
            "mean_gross": gross.mean(axis=1),
            "mean_cost": costs.mean(axis=1),
            "mean_net": net.mean(axis=1),
            "pnl_std": net.std(axis=1, ddof=1),
            "pnl_p05": np.quantile(net, 0.05, axis=1),
        }, index=["daily", "weekly"])

    def price_mc(self, spot, rate, vol, paths=100_000, seed=None, method="regular",
                 q=0.0):
        """paths counts terminal payoffs, including both members of each pair."""
        self._check_market(spot, rate, vol, q)
        if method not in ("regular", "antithetic", "control"):
            raise ValueError("Use regular, antithetic or control.")
        if not isinstance(paths, (int, np.integer)) or paths < 2:
            raise ValueError("Use at least two paths.")
        paired = method == "antithetic"
        if paired and (paths < 4 or paths % 2):
            raise ValueError("Antithetic sampling needs an even path count >= 4.")

        T = self.days / 365
        if T == 0 or vol == 0:
            return MonteCarloResult(self.price_bsm(spot, rate, vol, q), 0.0, int(paths))

        n = paths // 2 if paired else paths
        z = np.random.default_rng(seed).standard_normal(n)
        drift, std, discount = (rate - q - 0.5*vol**2)*T, vol*sqrt(T), exp(-rate*T)
        terminal = spot * np.exp(drift + std*z)
        y = discount * self.payoff(terminal)

        if paired:
            opposite = spot * np.exp(drift - std*z)
            y = (y + discount * self.payoff(opposite)) / 2
        elif method == "control":
            # Fixed BSM delta as hedge ratio. E[discount * S_T] uses q carry.
            d1 = (log(spot/self.strike) + (rate - q + 0.5*vol**2)*T) / std
            beta = ndtr(d1) if self.option_type == "call" else -ndtr(-d1)
            y -= beta * (
                discount * terminal
                - spot * exp(-q*T)
            )

        if not np.isfinite(y).all():
            raise ArithmeticError("Nonfinite simulated payoff. Check inputs.")
        return MonteCarloResult(float(y.mean()), float(y.std(ddof=1)/sqrt(n)), int(paths))

    def compare_mc(self, spot, rate, vol, paths=1_000_000, seed=42, repeats=7):
        """One seeded price and SE per method, median runtime after warm-up."""
        from time import perf_counter

        import pandas as pd

        if not isinstance(repeats, int) or repeats < 1:
            raise ValueError("Use at least one timing repeat.")
        methods = ("regular", "antithetic", "control")
        runs = {m: [] for m in methods}
        results = {m: self.price_mc(spot, rate, vol, paths, seed, m) for m in methods}
        for i in range(repeats):
            j = i % len(methods)
            for m in methods[j:] + methods[:j]:
                start = perf_counter()
                self.price_mc(spot, rate, vol, paths, seed, m)
                runs[m].append(1000 * (perf_counter() - start))

        return pd.DataFrame([
            dict(method=m, paths=r.paths, price=r.price, standard_error=r.standard_error,
                 runtime_ms=np.median(runs[m])) for m, r in results.items()
        ]).set_index("method")

    def price_binomial(self, spot, rate, vol, steps=1000, q=0.0):
        """Cox-Ross-Rubinstein tree with European exercise."""
        self._check_market(spot, rate, vol, q)
        if not isinstance(steps, (int, np.integer)) or steps < 1:
            raise ValueError("Use a positive integer number of steps.")
        if self.days == 0 or vol == 0:
            return self.price_bsm(spot, rate, vol, q)

        dt = self.days / (365 * steps)
        h = vol * sqrt(dt)
        # Up and down factors are exp(h) and exp(-h). expm1 improves precision.
        if abs((rate - q) * dt) >= h:
            raise ValueError("Increase steps to obtain a valid risk-neutral probability.")
        p = expm1((rate - q) * dt + h) / expm1(2 * h)
        discount = exp(-rate * dt)

        up_moves = np.arange(steps + 1)
        terminal = spot * np.exp((2 * up_moves - steps) * h)
        values = self.payoff(terminal)
        for _ in range(steps):
            values = discount * (p * values[1:] + (1 - p) * values[:-1])
        return float(values[0])

    def price_crr_adjacent(self, spot, rate, vol, steps=1000, q=0.0):
        """Average CRR parity oscillations using neighboring tree sizes."""
        coarse = self.price_binomial(spot, rate, vol, steps, q)
        fine = self.price_binomial(spot, rate, vol, steps + 1, q)
        return CRRResult(
            price=(coarse + fine) / 2.0,
            method="adjacent",
            terminal_steps=(int(steps), int(steps) + 1),
            estimated_error=None,
            raw_prices={int(steps): coarse, int(steps) + 1: fine},
        )

    def price_crr_adaptive(
        self,
        spot,
        rate,
        vol,
        tolerance=1e-3,
        q=0.0,
        *,
        initial_steps=100,
        max_steps=12800,
        richardson=True,
    ):
        """Resolve adjacent CRR averages with an explicit error estimate.

        The estimate is the leading second-order Richardson estimate
        ``abs(fine - coarse) / 3``. The extrapolated value is exposed
        separately from both raw trees; it is not used by ``price_binomial``.
        """
        if not isfinite(tolerance) or tolerance <= 0:
            raise ValueError("CRR tolerance must be positive and finite.")
        if initial_steps < 1 or max_steps < 2 * initial_steps:
            raise ValueError("Require 1 <= initial_steps <= max_steps / 2.")
        n = int(initial_steps)
        iterations = 0
        coarse_result = self.price_crr_adjacent(spot, rate, vol, n, q)
        fine_result = self.price_crr_adjacent(spot, rate, vol, 2 * n, q)
        while True:
            iterations += 1
            estimated = abs(fine_result.price - coarse_result.price) / 3.0
            if estimated <= tolerance or 2 * n >= max_steps:
                break
            n *= 2
            coarse_result = fine_result
            fine_result = self.price_crr_adjacent(
                spot, rate, vol, 2 * n, q
            )
        value = (
            (4.0 * fine_result.price - coarse_result.price) / 3.0
            if richardson
            else fine_result.price
        )
        raw = {**coarse_result.raw_prices, **fine_result.raw_prices}
        return CRRResult(
            price=float(value),
            method="adaptive_richardson" if richardson else "adaptive_adjacent",
            terminal_steps=fine_result.terminal_steps,
            estimated_error=float(estimated),
            raw_prices=raw,
            iterations=iterations,
        )

    def price_pde(
        self, spot, rate, vol, space_steps=800, time_steps=400, q=0.0
    ):
        """Crank-Nicolson in log-forward space with two implicit startup half steps."""
        self._check_market(spot, rate, vol, q)
        if not isinstance(space_steps, (int, np.integer)) or space_steps < 4 or space_steps % 2:
            raise ValueError("Use an even number of space steps >= 4.")
        if not isinstance(time_steps, (int, np.integer)) or time_steps < 1:
            raise ValueError("Use a positive integer number of time steps.")

        T, K = self.days / 365, self.strike
        discount = exp(-rate * T)
        if T == 0 or vol == 0:
            return float(discount * self.payoff(spot * exp((rate-q)*T)))

        # x = log(F/K), U = V / discount. The PDE becomes
        # dU/dtau = 0.5 * vol**2 * (U_xx - U_x), tau = time remaining.
        target = log(spot / K) + (rate - q) * T
        std = vol * sqrt(T)
        width = abs(target) + 8 * std + 0.5 * std**2
        x = np.linspace(-width, width, space_steps + 1)
        dx, dt = 2 * width / space_steps, T / time_steps
        if dx >= 2 or width > 700:
            raise ValueError("Grid too coarse or extreme. Check units and grid size.")

        # At expiry the forward equals the stock. Freeze the far boundaries
        # at forward intrinsic value throughout the backward solve.
        u = self.payoff(K * np.exp(x))
        scale = vol**2 * dt / (4 * dx**2)
        left = scale * (1 + dx/2)
        mid = -2 * scale
        right = scale * (1 - dx/2)

        # Tridiagonal matrix I - dt*L/2 in SciPy's upper/main/lower storage.
        A = np.zeros((3, space_steps - 1))
        A[0, 1:] = -right
        A[1, :] = 1 - mid
        A[2, :-1] = -left

        # Replace the first full step with two implicit half steps to smooth
        # the kink at strike. Both use the same matrix as Crank-Nicolson.
        for step in range(time_steps + 1):
            rhs = u[1:-1].copy()
            if step >= 2:
                rhs += left*u[:-2] + mid*u[1:-1] + right*u[2:]
            rhs[0] += left*u[0]
            rhs[-1] += right*u[-1]
            u[1:-1] = solve_banded((1, 1), A, rhs)

        # Interpolate in forward price to preserve the linear payoff in the tails.
        return float(
            discount
            * np.interp(spot * exp((rate-q)*T), K * np.exp(x), u)
        )
