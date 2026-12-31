"""Equity IV, SVI and Dupire diagnostics. Rates and volatilities are decimals.

Time is in calendar days except for implied_volatility(expiry=...), which
takes an ACT/365 year fraction. The default dividend yield is zero.
"""

import warnings
from copy import copy
from dataclasses import dataclass
from itertools import combinations
from math import exp, isfinite, log, pi, sqrt

import numpy as np
import pandas as pd
from scipy.integrate import quad, quad_vec
from scipy.optimize import least_squares
from scipy.special import ndtr
from scipy.stats import norm


def implied_volatility(
    spot,
    strike,
    expiry,
    option_type,
    mkt_price=None,
    rate=None,
    dividend_yield=0.0,
):
    """Backward-compatible wrapper for the volatility solver.

    expiry is an ACT/365 year fraction. A market price is required for
    actual implied-volatility inversion; no volatility is silently guessed.
    """
    if mkt_price is None:
        raise ValueError("mkt_price is required to calculate implied volatility")

    # Import lazily to avoid module/class import cycles.
    return volEngine.implied_volatility(
        spot,
        strike,
        expiry,
        option_type,
        mkt_price,
        rate=rate,
        dividend_yield=dividend_yield,
    )


@dataclass(frozen=True)
class HestonModel:
    v0: float      # Initial variance, e.g. 0.30**2 for 30% instantaneous vol
    kappa: float   # Annual mean-reversion speed
    theta: float   # Long-run mean variance
    xi: float      # Volatility of variance (vol of vol)
    rho: float     # Correlation of stock and variance shocks

    event_day: float | None = None
    event_variance: float = 0.0

    def __post_init__(self):
        if self.event_day is not None and (not isfinite(self.event_day) or self.event_day <= 0):
            raise ValueError("Invalid event time")
        if (not isfinite(self.event_variance) or self.event_variance < 0
                or (self.event_variance and self.event_day is None)):
            raise ValueError("Invalid event variance")
        if not all(map(isfinite, (self.v0, self.kappa, self.theta, self.xi, self.rho))):
            raise ValueError("Heston parameters must be finite.")
        if min(self.v0, self.kappa, self.theta) <= 0 or self.xi < 0 or abs(self.rho) > 1:
            raise ValueError("Require v0, kappa, theta > 0, xi >= 0 and |rho| <= 1.")

    def _phi(self, u, T):
        """Characteristic function of log(S_T / F_T), with T in years."""
        kappa, theta, xi = self.kappa, self.theta, self.xi
        p = u * (u + 1j)
        # One independent mean-one lognormal multiplier at the announcement.
        jump = self.event_variance if self.event_day is not None and T >= self.event_day/365 else 0.
        if xi == 0:  # Deterministic variance, useful for a Black-Scholes test.
            w = theta*T + (self.v0 - theta) * (-np.expm1(-kappa*T)) / kappa
            return np.exp(-0.5 * p * (w + jump))

        beta = kappa - self.rho * xi * 1j * u
        d = np.sqrt(beta**2 + xi**2 * p)
        b = -xi**2 * p / (beta + d)  # Stable form of beta - d
        g = b / (beta + d)
        decay = -np.expm1(-d*T)       # 1 - exp(-d*T)
        z = g * decay / (1 - g)
        # A short log(1+z) expansion preserves tiny changes as xi approaches 0.
        log_ratio = z - z**2/2 + z**3/3 if abs(z) < 1e-5 else np.log(1 + z)

        C = kappa * theta * (b*T - 2*log_ratio) / xi**2
        D = b * decay / (xi**2 * (1 - g + g*decay))
        return np.exp(C + D*self.v0 - 0.5*p*jump)

    def call(self, spot, strike, days, rate, dividend_yield=0.0):
        """Price one European call per share using Lewis Fourier integration."""
        if not all(map(isfinite, (spot, strike, days, rate, dividend_yield))):
            raise ValueError("Inputs must be finite.")
        if min(spot, strike) <= 0 or days < 0 or dividend_yield < 0:
            raise ValueError("Require positive spot/strike and nonnegative yield/days.")
        if days == 0:
            return max(spot - strike, 0.0)

        T = days / 365
        discount = exp(-rate*T)
        forward = spot * exp((rate - dividend_yield) * T)
        asset_pv = spot * exp(-dividend_yield * T)
        x = log(forward / strike)

        def integrand(u):
            value = np.exp(1j*u*x) * self._phi(u - 0.5j, T)
            return value.real / (u**2 + 0.25)

        integral, error = quad(integrand, 0, np.inf, epsabs=1e-11, epsrel=1e-11, limit=300)
        scale = discount * sqrt(forward * strike) / pi
        price = asset_pv - scale * integral
        lower = max(asset_pv - strike * discount, 0.0)
        if error * scale > 1e-7 or not lower - 1e-8 <= price <= asset_pv + 1e-8:
            raise ArithmeticError("Check Fourier integration accuracy for this contract.")
        return float(min(asset_pv, max(lower, price)))

    def implied_volatility(self, spot, strike, days, rate, dividend_yield=0.0):
        """Quote the Heston call as a BSM IV using the existing FoMo solver."""
        price = self.call(spot, strike, days, rate, dividend_yield)
        return volEngine.implied_volatility(
            spot,
            strike,
            days / 365,
            "call",
            price,
            rate=rate,
            dividend_yield=dividend_yield,
        )



class volEngine:
    """Keep the option quotes and fitted smiles on the same snapshot."""

    def __init__(
        self,
        ticker,
        *,
        spot=None,
        option_chain=None,
        as_of=None,
        rate_curve=None,
        dividend_yield=None,
        discount_curve=None,
        dividend_curve=None,
    ):
        self.ticker = ticker
        self._supplied_spot = spot
        self._supplied_option_chain = option_chain
        self.rate_curve = rate_curve
        self.dividend_yield = (
            None if dividend_yield is None else float(dividend_yield)
        )
        self.discount_curve = discount_curve
        self.dividend_curve = dividend_curve
        self.as_of = as_of
        self.build_vol_surface()

    @staticmethod
    def implied_volatility(
        spot,
        strike,
        expiry,
        option_type,
        mkt_price,
        rate=None,
        dividend_yield=0.0,
    ):
        """Invert a European BSM price using Newton, then bisection if needed."""
        from derivpricing.models.black_scholes import BlackScholesModel

        t = expiry
        if not all(
            isfinite(x)
            for x in (spot, strike, t, mkt_price, rate or 0.0, dividend_yield)
        ) or min(spot, strike, t, mkt_price) <= 0:
            return None

        if rate is None:
            from derivpricing.analytics.interpol_r import interpolate_rates
            rate = interpolate_rates(t * 365)
        r = float(rate)
        if not isfinite(r):
            raise ValueError("Expected a finite annual rate.")

        # A finite, strictly positive IV requires a price inside these bounds.
        forward = spot * exp((r - dividend_yield) * t)
        spot_pv = spot * exp(-dividend_yield * t)
        discounted_strike = strike * exp(-r * t)
        if option_type == "call":
            lower, upper = max(spot_pv - discounted_strike, 0), spot_pv
        elif option_type == "put":
            lower, upper = max(discounted_strike - spot_pv, 0), discounted_strike
        else:
            raise ValueError("option_type must be 'call' or 'put'.")
        if not lower < mkt_price < upper:
            return None

        def option_price(vol):
            model = BlackScholesModel(
                spot,
                strike,
                r,
                vol,
                t,
                dividend_yield=dividend_yield,
            )
            return model.BSM_call() if option_type == "call" else model.BSM_put()

        price_tolerance = min(1e-12, mkt_price * 1e-10) + mkt_price * 1e-14
        # Start at peak vega. At the forward, use a positive initial guess.
        log_fk = log(forward / strike)
        vol = sqrt(2 * abs(log_fk) / t) if log_fk else 0.30
        for _ in range(10):
            d1 = (log_fk + 0.5 * vol**2 * t) / (vol * sqrt(t))
            vega = spot_pv * norm.pdf(d1) * sqrt(t)
            if vega < 1e-10:
                break
            new_vol = vol - (option_price(vol) - mkt_price) / vega
            if not isfinite(new_vol) or new_vol <= 0:
                break
            if abs(option_price(new_vol) - mkt_price) <= price_tolerance:
                return float(new_vol)
            vol = new_vol

        # Bracket the price before switching to bisection.
        low, high = 0.0, 1.0
        while option_price(high) < mkt_price:
            high *= 2
            if not isfinite(high):
                raise ArithmeticError("Could not bracket IV.")
        for _ in range(100):
            vol = (low + high) / 2
            diff = option_price(vol) - mkt_price
            if not isfinite(diff):
                return None
            if abs(diff) <= price_tolerance:
                return vol
            if diff < 0:
                low = vol
            else:
                high = vol
        return None

    @staticmethod
    def implied_volatilities(
        spot,
        strikes,
        expiries,
        option_types,
        market_prices,
        *,
        rates,
        dividend_yields,
    ):
        """Vectorized IV inversion with scalar-compatible active-mask fallback."""
        strikes = np.asarray(strikes, dtype=float)
        expiries = np.asarray(expiries, dtype=float)
        prices = np.asarray(market_prices, dtype=float)
        rates = np.asarray(rates, dtype=float)
        yields = np.asarray(dividend_yields, dtype=float)
        kinds = np.asarray(option_types, dtype=str)
        count = len(strikes)
        if any(
            len(values) != count
            for values in (expiries, prices, rates, yields, kinds)
        ):
            raise ValueError("IV batch inputs must have equal lengths")
        if count == 0:
            return np.empty(0, dtype=float)
        spot = float(spot)
        if not isfinite(spot) or spot <= 0:
            raise ValueError("Use a positive finite spot.")
        if (
            np.any(~np.isfinite(strikes))
            or np.any(strikes <= 0)
            or np.any(~np.isfinite(expiries))
            or np.any(expiries <= 0)
            or np.any(~np.isfinite(prices))
            or np.any(~np.isfinite(rates))
            or np.any(~np.isfinite(yields))
        ):
            raise ValueError("IV batch inputs must be finite with positive strike/expiry.")

        calls = kinds == "call"
        puts = kinds == "put"
        asset_pv = spot * np.exp(-yields * expiries)
        strike_pv = strikes * np.exp(-rates * expiries)
        lower = np.where(
            calls,
            np.maximum(asset_pv - strike_pv, 0.0),
            np.maximum(strike_pv - asset_pv, 0.0),
        )
        upper = np.where(calls, asset_pv, strike_pv)
        valid = (calls | puts) & (prices > lower) & (prices < upper)
        result = np.full(count, np.nan, dtype=float)
        if not valid.any():
            return result

        T = expiries[valid]
        target = prices[valid]
        is_call = calls[valid]
        discounted_asset = asset_pv[valid]
        discounted_strike = strike_pv[valid]
        forward_log = np.log(spot / strikes[valid]) + (
            rates[valid] - yields[valid]
        ) * T
        vol = np.where(
            forward_log,
            np.sqrt(2.0 * np.abs(forward_log) / T),
            0.30,
        )
        tolerance = np.minimum(1e-12, target * 1e-10) + target * 1e-14

        def price_and_vega(current):
            width = current * np.sqrt(T)
            d1 = (forward_log + 0.5 * current * current * T) / width
            d2 = d1 - width
            call = discounted_asset * ndtr(d1) - discounted_strike * ndtr(d2)
            price = np.where(
                is_call, call, discounted_strike * ndtr(-d2) - discounted_asset * ndtr(-d1)
            )
            vega = discounted_asset * norm.pdf(d1) * np.sqrt(T)
            return price, vega

        for _ in range(10):
            calculated, vega = price_and_vega(vol)
            residual = calculated - target
            active = (np.abs(residual) > tolerance) & (vega >= 1e-10)
            if not active.any():
                break
            proposal = vol[active] - residual[active] / vega[active]
            good = np.isfinite(proposal) & (proposal > 0)
            indices = np.flatnonzero(active)[good]
            if not len(indices):
                break
            vol[indices] = proposal[good]

        calculated = price_and_vega(vol)[0]
        solved = np.abs(calculated - target) <= tolerance
        pending = ~solved
        low = np.zeros(len(vol), dtype=float)
        high = np.ones(len(vol), dtype=float)
        for _ in range(16):
            current, _ = price_and_vega(high)
            expand = pending & (current < target)
            if not expand.any():
                break
            high[expand] *= 2.0
            pending &= np.isfinite(high)
        for _ in range(100):
            if not pending.any():
                break
            middle = (low + high) * 0.5
            calculated, _ = price_and_vega(middle)
            difference = calculated - target
            hit = pending & (np.abs(difference) <= tolerance)
            vol[hit] = middle[hit]
            solved[hit] = True
            pending[hit] = False
            below = pending & (difference < 0)
            low[below] = middle[below]
            high[pending & ~below] = middle[pending & ~below]
        result[np.flatnonzero(valid)[solved]] = vol[solved]
        return result

    def build_vol_surface(self):
        """Refresh OTM quotes, using one rate per expiry for both forward and IV."""
        from derivpricing.analytics.interpol_r import (
            interpolate_rate_curve,
            interpolate_rates,
        )
        from derivpricing.marketdata.quotes import YahooFinanceQuotes

        market = YahooFinanceQuotes()
        if self._supplied_spot is not None:
            spot = float(self._supplied_spot)
        else:
            spot = float(market.get_stock_price(self.ticker))
        if not isfinite(spot) or spot <= 0:
            raise ValueError("Expected a positive spot price.")
        if self._supplied_option_chain is not None:
            df = self._supplied_option_chain.copy()
        else:
            df = market.get_full_options_chain(self.ticker).copy()
        quote_funnel = df.attrs.get("quote_funnel")
        schema = {"days": float, "strike": float, "mid": float, "option_type": str}
        if len(df) == 0:
            # An empty archive may have lost its columns in a JSON round trip.
            for name, dtype in schema.items():
                df[name] = pd.Series(dtype=dtype)
        elif missing := sorted(set(schema) - set(df.columns)):
            raise ValueError(f"Option chain missing required columns: {', '.join(missing)}")
        df = df.dropna(subset=list(schema))
        df = df[(df.days > 0) & (df.strike > 0) & (df.mid > 0)].copy()
        df["option_type"] = df["option_type"].str.strip().str.lower()

        # The rate helper takes days. BSM and the forward formula take years.
        if self.discount_curve is not None:
            rates = {
                d: self.discount_curve.zero_rate(float(d))
                for d in df["days"].unique()
            }
        elif self.rate_curve is None:
            rates = {d: interpolate_rates(d) for d in df["days"].unique()}
        else:
            rates = {}
            for days in df["days"].unique():
                rate, extrapolated = interpolate_rate_curve(
                    self.rate_curve, days
                )
                if extrapolated:
                    warnings.warn(
                        f"Interest rate extrapolated to {days:g} days "
                        "using an endpoint tenor.",
                        RuntimeWarning,
                        stacklevel=2,
                    )
                rates[days] = rate
        df["rate_cc"] = df["days"].map(rates)
        if not np.isfinite(df["rate_cc"]).all():
            raise ValueError("Missing or invalid rate for an expiry.")
        df["years_act365"] = df["days"] / 365
        if self.dividend_curve is None and (
            self.dividend_yield is None
            or not isfinite(self.dividend_yield)
            or self.dividend_yield < 0
        ):
            raise ValueError(
                "Dividend yield is required for volEngine market calibration; "
                "pass 0.0 only when zero dividends are confirmed."
            )
        if self.dividend_curve is not None and self.discount_curve is not None:
            by_maturity_q = {
                days: self.dividend_curve.dividend_yield(
                    spot, float(days), self.discount_curve
                )
                for days in df["days"].unique()
            }
            by_maturity_forward = {
                days: self.dividend_curve.forward_price(
                    spot, float(days), self.discount_curve
                )
                for days in df["days"].unique()
            }
        else:
            by_maturity_q = {
                days: self.dividend_yield for days in df["days"].unique()
            }
            by_maturity_forward = {
                days: spot
                * exp(
                    (rates[days] - self.dividend_yield)
                    * float(days)
                    / 365.0
                )
                for days in df["days"].unique()
            }
        df["dividend_yield"] = df["days"].map(by_maturity_q)
        df["forward"] = df["days"].map(by_maturity_forward)
        df["log_moneyness"] = np.log(df["strike"] / df["forward"])

        if quote_funnel is None:
            quote_funnel = {
                "schema_version": 1,
                "summary": {
                    "raw_quotes": int(len(df)),
                    "financially_valid": int(len(df)),
                    "rejected": 0,
                },
                "rejections": [],
                "by_expiry": [],
            }
        forward_rejections = []
        is_otm = (
            df.option_type.eq("put") & df.strike.lt(df.forward)
        ) | (
            df.option_type.eq("call") & df.strike.ge(df.forward)
        )
        selected = df.loc[is_otm]
        inverted = self.implied_volatilities(
            spot,
            selected.strike.to_numpy(float),
            selected.years_act365.to_numpy(float),
            selected.option_type.to_numpy(),
            selected.mid.to_numpy(float),
            rates=selected.rate_cc.to_numpy(float),
            dividend_yields=selected.dividend_yield.to_numpy(float),
        )
        inverted_by_position = dict(zip(selected.index, inverted))
        iv_values = []
        for row in df.itertuples():
            row_is_otm = (
                row.option_type == "put" and row.strike < row.forward
            ) or (
                row.option_type == "call" and row.strike >= row.forward
            )
            if not row_is_otm:
                iv_values.append(None)
                forward_rejections.append(
                    {
                        "contract_symbol": str(
                            getattr(row, "contract_symbol", "")
                        ),
                        "expiry": str(getattr(row, "expiry", "")),
                        "option_type": str(row.option_type),
                        "strike": float(row.strike),
                        "forward": float(row.forward),
                        "first_failure_stage": "forward_otm",
                        "rejection_reasons": ["NOT_FORWARD_OTM"],
                    }
                )
                continue
            iv = inverted_by_position.get(row.Index)
            iv_values.append(None if np.isnan(iv) else float(iv))
            if iv is None or np.isnan(iv):
                asset_pv = spot * exp(
                    -row.dividend_yield * row.years_act365
                )
                strike_pv = row.strike * exp(
                    -row.rate_cc * row.years_act365
                )
                if row.option_type == "call":
                    lower, upper = max(asset_pv - strike_pv, 0.0), asset_pv
                else:
                    lower, upper = max(strike_pv - asset_pv, 0.0), strike_pv
                reason = (
                    "NO_ARBITRAGE_BOUND_FAILURE"
                    if not lower < row.mid < upper
                    else "IV_INVERSION_FAILURE"
                )
                forward_rejections.append(
                    {
                        "contract_symbol": str(
                            getattr(row, "contract_symbol", "")
                        ),
                        "expiry": str(getattr(row, "expiry", "")),
                        "option_type": str(row.option_type),
                        "strike": float(row.strike),
                        "forward": float(row.forward),
                        "first_failure_stage": "iv_inversion",
                        "rejection_reasons": [reason],
                    }
                )
        df["iv_mid"] = iv_values
        iv_frame = df.dropna(subset=["iv_mid"]).copy()
        forward_otm_count = int(
            sum(
                (row.option_type == "put" and row.strike < row.forward)
                or (row.option_type == "call" and row.strike >= row.forward)
                for row in df.itertuples()
            )
        )
        quote_funnel["rejections"].extend(forward_rejections)
        quote_funnel["rejection_reason_counts"] = dict(
            sorted(
                {
                    reason: sum(
                        reason in row.get("rejection_reasons", ())
                        for row in quote_funnel["rejections"]
                    )
                    for reason in {
                        reason
                        for row in quote_funnel["rejections"]
                        for reason in row.get("rejection_reasons", ())
                    }
                }.items()
            )
        )
        quote_funnel["volatility"] = {
            "financially_valid": int(len(df)),
            "missing_spot": 0 if isfinite(spot) and spot > 0 else int(len(df)),
            "invalid_forwards": int(
                (~np.isfinite(df.forward) | (df.forward <= 0)).sum()
            ),
            "forward_otm_selected": forward_otm_count,
            "no_arbitrage_bound_failures": int(
                sum(
                    "NO_ARBITRAGE_BOUND_FAILURE"
                    in item["rejection_reasons"]
                    for item in forward_rejections
                )
            ),
            "iv_inversion_failures": int(
                sum(
                    "IV_INVERSION_FAILURE"
                    in item["rejection_reasons"]
                    for item in forward_rejections
                )
            ),
            "retained_iv_observations": int(len(iv_frame)),
        }
        from derivpricing.marketdata.quality import volatility_capability_matrix

        capability = volatility_capability_matrix(iv_frame)
        quote_funnel["volatility"].update(
            {
                "svi_eligible_observations": capability[
                    "svi_eligible_observations"
                ],
                "svi_eligible_maturities": capability[
                    "svi_eligible_maturities"
                ],
            }
        )
        quote_funnel["forward_checks"] = []
        for days, group in df.groupby("days", sort=True):
            quote_funnel["forward_checks"].append(
                {
                    "days": int(days),
                    "spot": float(spot),
                    "forward": float(group.forward.iloc[0]),
                    "minimum_strike": float(group.strike.min()),
                    "maximum_strike": float(group.strike.max()),
                    "calls_below_forward": int(
                        (
                            group.option_type.eq("call")
                            & group.strike.lt(group.forward)
                        ).sum()
                    ),
                    "calls_above_forward": int(
                        (
                            group.option_type.eq("call")
                            & group.strike.ge(group.forward)
                        ).sum()
                    ),
                    "puts_below_forward": int(
                        (
                            group.option_type.eq("put")
                            & group.strike.lt(group.forward)
                        ).sum()
                    ),
                    "puts_above_forward": int(
                        (
                            group.option_type.eq("put")
                            & group.strike.ge(group.forward)
                        ).sum()
                    ),
                    "valid_otm_observations": int(
                        (
                            (
                                group.option_type.eq("call")
                                & group.strike.ge(group.forward)
                            )
                            | (
                                group.option_type.eq("put")
                                & group.strike.lt(group.forward)
                            )
                        ).sum()
                    ),
                    "retained_iv_observations": int(
                        (
                            iv_frame.days.to_numpy() == int(days)
                        ).sum()
                    )
                    if not iv_frame.empty
                    else 0,
                    "svi_eligible_observations": int(
                        (
                            iv_frame.days.to_numpy() == int(days)
                        ).sum()
                    )
                    if (
                        not iv_frame.empty
                        and iv_frame.loc[
                            iv_frame.days == int(days), "strike"
                        ].nunique()
                        >= 5
                    )
                    else 0,
                }
            )
        self.quote_funnel = quote_funnel
        df = iv_frame
        df["total_variance"] = df["iv_mid"]**2 * df["years_act365"]

        self.spot = spot
        self.vols_df = df.sort_values(["days", "log_moneyness"])
        self._set_svi_support([])
        self.svi_params = None  # A new snapshot requires a new fit.
        return self.vols_df

    def plot_vol_surface(self):

        """Plot the current quotes without refreshing the data or changing the fit."""
        import plotly.express as px

        vols_df = self.vols_df.sort_values(["days", "log_moneyness"]).copy()
        vols_df["expiry"] = vols_df["expiry"].astype(str)

        fig = px.line_3d(
            vols_df,
            x="log_moneyness",
            y="years_act365",
            z="iv_mid",
            color="expiry",
            markers=True,
            hover_data=["strike", "mid", "option_type"],
            title="3D Implied Volatility Smiles",
            template="plotly_white"
        )

        fig.update_layout(
            scene=dict(
                xaxis_title="Log Moneyness",
                yaxis_title="Time to Expiry",
                zaxis_title="Implied Volatility",
                zaxis_tickformat=".2%"
            ),
            width=1100,
            height=800
        )

        fig.show()

        fig = px.line(
            vols_df,
            x="log_moneyness",
            y="iv_mid",
            color="expiry",
            markers=True,
            hover_data=["strike", "mid", "option_type", "forward"],
            title="Implied Volatility Smiles",
            template="plotly_white"
        )

        fig.update_layout(
            xaxis_title="Log Moneyness ln(K/F)",
            yaxis_title="Implied Volatility",
            yaxis_tickformat=".2%",
            hovermode="closest"
        )

        fig.add_vline(x=0, line_dash="dash", line_color="gray")

        fig.show()

    def interpolate_smile(self, days_to_expiry, strike):
        smile = self.vols_df[self.vols_df["days"] == days_to_expiry].copy()
        if not np.isfinite(strike) or len(smile) < 2:
            return None
        smile = smile.sort_values("log_moneyness")
        if strike < smile["strike"].min() or strike > smile["strike"].max():
            return None
        forward = smile["forward"].iloc[0]
        k = np.log(strike / forward)

        w = np.interp(k, smile["log_moneyness"],smile["total_variance"])
        T = days_to_expiry / 365
        iv = np.sqrt(w / T)
        return float(iv)

    def vol_surface_checks(self):

        df = self.vols_df
        errors = []

        # 1. Butterfly arbitrage check
        for (days, option_type), group in df.groupby(
            ["days", "option_type"]
        ):
            group = group.sort_values("strike")

            strikes = group["strike"].to_numpy()
            prices = group["mid"].to_numpy()

            slopes = np.diff(prices) / np.diff(strikes)

            if np.any(np.diff(slopes) < -1e-10):
                errors.append(
                    f"Butterfly violation: {days} days, {option_type}"
                )

        # 2. Calendar arbitrage check
        smiles = list(df.groupby("days"))

        for (d1, s1), (d2, s2) in combinations(smiles, 2):

            s1 = s1.sort_values("log_moneyness")
            s2 = s2.sort_values("log_moneyness")

            k1 = s1["log_moneyness"].to_numpy()
            k2 = s2["log_moneyness"].to_numpy()

            # Common log-moneyness range
            k = np.union1d(k1, k2)

            k = k[
                (k >= max(k1.min(), k2.min())) &
                (k <= min(k1.max(), k2.max()))
            ]

            w1 = np.interp(k, k1, s1["total_variance"])
            w2 = np.interp(k, k2, s2["total_variance"])

            if np.any(w2 < w1 - 1e-12):
                errors.append(
                    f"Calendar violation: {d1} and {d2} days"
                )

        return errors

    def interpolate_volsurface(self, days_to_expiry, strike):

        if not np.isfinite(strike) or strike <= 0:
            return None
        expiries = np.sort(self.vols_df["days"].unique())
        if days_to_expiry in expiries:
            return self.interpolate_smile(days_to_expiry, strike)
        if days_to_expiry < expiries.min() or days_to_expiry > expiries.max():
            return None

        # 2. Identify neighboring expiries
        d1 = expiries[expiries < days_to_expiry].max()
        d2 = expiries[expiries > days_to_expiry].min()
        weight = (days_to_expiry - d1) / (d2 - d1)

        # 3. Calculate target forward
        f1 = self.vols_df.loc[self.vols_df["days"] == d1, "forward"].iloc[0]
        f2 = self.vols_df.loc[self.vols_df["days"] == d2, "forward"].iloc[0]

        forward = f1 * (f2 / f1) ** weight

        # 4. Maintain constant log-moneyness
        k = np.log(strike / forward)
        k1 = f1 * np.exp(k)  # strike corresponding to d1
        k2 = f2 * np.exp(k)  # strike corresponding to d2

        # 5. Interpolate both smiles
        iv1 = self.interpolate_smile(d1, k1)
        iv2 = self.interpolate_smile(d2, k2)

        if iv1 is None or iv2 is None:
            return None

        # 6. Calculate total implied variance
        w1 = iv1**2 * (d1 / 365)
        w2 = iv2**2 * (d2 / 365)

        # Calendar arbitrage check
        if w2 < w1 - 1e-12:
            raise ValueError("Total variance decreases with maturity")

        # 7. Interpolate total variance
        w = (1 - weight) * w1 + weight * w2

        # 8. Convert back to IV
        return float(np.sqrt(w / (days_to_expiry / 365)))

    # SVI section:
    @property
    def svi_quotes(self):
        """Observations defining SVI support. Keep the market chain intact."""
        return getattr(self, "_svi_frame", self.vols_df)

    def _set_svi_support(self, rejected):
        self.svi_exclusions = rejected
        self._svi_frame = self.vols_df
        if rejected:
            keep = np.ones(len(self.vols_df), dtype=bool)
            for row in rejected:
                keep &= ~((self.vols_df.days == row["days"]) &
                          (self.vols_df.strike == row["strike"])).to_numpy()
            self._svi_frame = self.vols_df.loc[keep].copy()

    def _isolated_wings(self):
        """One pass per side. Do not screen a quote on implied volatility alone."""
        rejected = []
        if not {"bid", "ask", "strike"}.issubset(self.vols_df.columns):
            return rejected
        for day, group in self.vols_df.groupby("days"):
            group = group.sort_values("log_moneyness")
            if len(group) < 5 or group.strike.duplicated().any():
                continue
            gaps = np.diff(group.log_moneyness.to_numpy(float))
            median = np.median(gaps)
            if not np.isfinite(median) or median <= 0:
                continue
            for i in (0, -1):
                row = group.iloc[i]
                if (gaps[i] > 4 * median and pd.notna(row.bid) and pd.notna(row.ask)
                        and np.isfinite(row.ask) and 0 <= row.bid < 0.10 * row.ask):
                    rejected.append({
                        "days": int(day), "strike": float(row.strike),
                        "gap_ratio": float(gaps[i] / median),
                        "bid_ask_ratio": float(row.bid / row.ask),
                    })
        return rejected

    def calibrate_svi(self, *, screen_wings=True):
        """Fit one ticker, shortest expiry first. Enforce calendar order on quoted overlaps."""
        from derivpricing.analytics.svi_guard import denominator, safe_interval
        from derivpricing.marketdata.quality import require_volatility_source

        self.svi_failures = {}
        self.svi_fit_stats = {}
        self.svi_params = None
        self._set_svi_support(self._isolated_wings() if screen_wings else [])
        if self.svi_exclusions:
            warnings.warn(
                f"SVI excluded {len(self.svi_exclusions)} isolated wide wing quotes. "
                "See the Volatility Lab for details.", RuntimeWarning, stacklevel=2,
            )
        require_volatility_source(self.svi_quotes, "SVI")

        def exclude(day, reason):
            self.svi_failures[int(day)] = str(reason)
            warnings.warn(f"SVI excluded {day} days: {reason}", RuntimeWarning, stacklevel=2)

        rows, history = [], []
        bounds = ([1e-10, 0, -0.999, -1, 1e-5], [np.inf, 2, 0.999, 1, 2])

        def shape(k, b, rho, m, s):
            x = k - m
            return b * (rho * x + np.hypot(x, s))  # w(k) = a + shape(k)

        for days, df in self.svi_quotes.groupby("days", sort=True):
            k, iv = df[["log_moneyness", "iv_mid"]].to_numpy(float).T
            if days <= 0 or len(np.unique(k)) < 5:
                exclude(days, "Invalid expiry or fewer than five strikes")
                continue
            if not np.isfinite([k, iv]).all() or np.any(iv <= 0):
                exclude(days, "Invalid log-moneyness or IV")
                continue

            T = days / 365
            w = iv**2 * T
            b = max(np.ptp(w) / np.ptp(k), 1e-9)
            rho = np.clip(np.polyfit(k, w, 1)[0] / b, -0.9, 0.9)
            x0 = [w.min(), b, rho, np.median(k), np.ptp(k) / 4]
            overlaps = []

            def min_a(b, rho, m, s):
                floor = -b * s * np.sqrt(1 - rho**2)  # positive variance with slack
                for grid, earlier_w, h in overlaps:
                    gap = earlier_w - shape(grid, b, rho, m, s)
                    # Earlier w is convex and current w'' <= b/s. Cover the gap between nodes.
                    floor = max(floor, gap.max() + b * h**2 / (8 * s))
                return floor

            def raw(p):
                slack, b, rho, m, s = p
                return min_a(b, rho, m, s) + slack, b, rho, m, s

            def errors(p):
                a, b, rho, m, s = raw(p)
                model = a + shape(k, b, rho, m, s)
                return np.r_[100 * (np.sqrt(model / T) - iv), b / 0.10]

            used_retry = False

            def solve(start):
                nonlocal used_retry
                alternate = [w.min() / 2, b / 2, 0., k[w.argmin()], np.ptp(k) / 2]
                # A smooth robust loss avoids the Huber transition on noisy slices.
                # The retry accepts smaller relative improvements in the objective.
                for seed, loss in ((start, "huber"), (alternate, "soft_l1")):
                    used_retry |= loss == "soft_l1"
                    fit = least_squares(
                        errors, np.clip(seed, *bounds), bounds=bounds,
                        method="trf", loss=loss, x_scale="jac", max_nfev=1500,
                        ftol=1e-8 if loss == "huber" else 1e-6,
                    )
                    if fit.success and np.isfinite(fit.x).all():
                        return raw(fit.x)
                exclude(days, fit.message)
                return None

            params = solve(x0)
            if params is None:
                continue
            conflict = None
            for prior_days, lo, hi, (a, *rest) in history:
                left, right = max(lo, k.min()), min(hi, k.max())
                if left <= right:
                    grid = np.linspace(left, right, 1001)
                    earlier = a + shape(grid, *rest)
                    overlaps.append((grid, earlier, np.diff(grid).max()))
                    # Compare the standalone fit with each accepted shorter slice.
                    gap = earlier - (params[0] + shape(grid, *params[1:]))
                    j = int(np.argmax(gap))
                    if gap[j] > 0 and (not conflict or gap[j] > conflict["variance_gap"]):
                        conflict = {
                            "prior_days": int(prior_days),
                            "log_moneyness": float(grid[j]),
                            "variance_gap": float(gap[j]),
                        }

            independent = params
            # Refit only when the original a falls below the new lower bound.
            if params[0] < min_a(*params[1:]):
                params = solve([1e-10, *params[1:]])
                if params is None:
                    continue

            calendar_refit = params is not independent

            def safe(candidate):
                if not safe_interval(candidate, k.min(), k.max(), short=not history):
                    return False
                if not history:
                    return True
                _, lo, hi, prior = history[-1]
                left, right = max(lo, k.min()), min(hi, k.max())
                return left >= right or safe_interval(candidate, left, right, prior)

            repair = None
            if not safe(params):
                # Refit the smile, retaining the calendar floor. Include nodes near
                # the moving vertex to resolve narrow smiles between quote strikes.
                nodes = np.linspace(k.min(), k.max(), 129)
                offsets = np.geomspace(.1, 1000, 32)
                offsets = np.r_[-offsets, 0, offsets]

                def penalized(p):
                    candidate = raw(p)
                    near = np.clip(p[3] + p[4]*offsets, k.min(), k.max())
                    g = denominator(candidate, np.r_[nodes, near])
                    return np.r_[errors(p), 100*np.minimum(g - .035, 0)]

                seed = [params[0] - min_a(*params[1:]), *params[1:]]
                seed[-1] = max(seed[-1], np.ptp(k)/30)
                refit = least_squares(
                    penalized, np.clip(seed, *bounds), bounds=bounds,
                    x_scale="jac", ftol=1e-6, max_nfev=500,
                )
                if refit.success and safe(raw(refit.x)):
                    params = raw(refit.x)
                    repair = "constrained"
                else:
                    # Reduce slope and re-estimate the level from quoted variance.
                    # Maintain calendar order and never clamp g or local variance.
                    _, slope, corr, center, width = params
                    for weight in np.linspace(.98, .02, 49):
                        rest = (weight*slope, corr, center, width)
                        level = np.median(w - shape(k, *rest))
                        candidate = (max(level, min_a(*rest)+1e-10), *rest)
                        if safe(candidate):
                            params = candidate
                            repair = "slope_reduction"
                            break
                    else:
                        exclude(days, "Cannot establish positive Dupire denominator")
                        continue

            def fitted(parameters):
                return np.sqrt((parameters[0] + shape(k, *parameters[1:])) / T)

            error = 100 * (fitted(params) - iv)
            before = 100 * (fitted(independent) - iv)
            self.svi_fit_stats[int(days)] = {
                "quotes": len(iv),
                "calendar_refit": calendar_refit,
                "density_repair": repair,
                "solver_retry": used_retry,
                "largest_pre_refit_conflict": conflict,
                "standalone_rmse": float(np.sqrt(np.mean(before**2))),
                "surface_rmse": float(np.sqrt(np.mean(error**2))),
                "mean_error": float(error.mean()),
                "max_error": float(np.max(np.abs(error))),
            }
            history.append((days, k.min(), k.max(), params))
            rows.append([days, *params])

        if not rows:
            raise ValueError("SVI unavailable. No expiry passed calibration.")

        self.svi_params = pd.DataFrame(rows, columns=["days", "a", "b", "rho", "m", "sigma"])
        return self.svi_params

    def _ensure_svi(self):
        """Fit once per market snapshot."""
        params = getattr(self, "svi_params", None)
        if params is None or params.empty:
            self.svi_params = self.calibrate_svi()

    def plot_svi(self):
        import plotly.graph_objects as go

        self._ensure_svi()
        rmse = {}

        for p in self.svi_params.itertuples():
            df = self.svi_quotes[self.svi_quotes["days"] == p.days]
            k = df["log_moneyness"].to_numpy()
            iv = df["iv_mid"].to_numpy()

            def svi_iv(k):
                x = k - p.m
                w = p.a + p.b * (p.rho*x + np.sqrt(x**2 + p.sigma**2))
                return np.sqrt(w * 365 / p.days)

            rmse[p.days] = 100 * np.sqrt(np.mean((iv - svi_iv(k))**2))

            grid = np.linspace(k.min(), k.max(), 200)

            fig = go.Figure()
            fig.add_scatter(x=k, y=iv, mode="markers", name="Observed IV")
            fig.add_scatter(x=grid, y=svi_iv(grid), mode="lines", name="SVI")
            fig.update_layout(title=f"{p.days} Days | RMSE: {rmse[p.days]:.3f}",
                            xaxis_title="Log Moneyness",
                            yaxis_title="IV", yaxis_tickformat=".1%")
            fig.show()

        return pd.Series(rmse, name="RMSE (vol points)")

    def svi_surface_checks(self):
        """Check finite SVI ranges using adaptive continuous diagnostics."""
        from derivpricing.validation.volatility.svi import (
            adaptive_butterfly_minimum,
            adaptive_calendar_minimum,
        )

        self._ensure_svi()
        limits = self.svi_quotes.groupby("days")["log_moneyness"].agg(
            lo="min", hi="max"
        )
        params = self.svi_params.join(limits, on="days").sort_values("days")
        smiles = list(params.itertuples())

        butterfly, calendar = [], []

        # 1. Butterfly arbitrage
        for p in smiles:
            minimum = adaptive_butterfly_minimum(p, p.lo, p.hi)
            if minimum["minimum_g"] < -1e-10:
                butterfly.append(p.days)

        # 2. Calendar arbitrage
        for p, q in combinations(smiles, 2):
            lo, hi = max(p.lo, q.lo), min(p.hi, q.hi)

            if lo > hi:
                continue

            minimum = adaptive_calendar_minimum(p, q, lo, hi)
            if minimum["minimum_increment"] < -1e-10:
                calendar.append((p.days, q.days))

        return {"butterfly": butterfly, "calendar": calendar}

    def get_svi_iv(
        self,
        days_to_expiry,
        strike,
        max_extrapolation_days: float = 30,
        *,
        event_day=None,
    ):
        """Interpolate SVI variance, with controlled flat-forward extrapolation."""
        self._ensure_svi()
        p = self.svi_params.sort_values("days")
        d = p["days"]
        if not isfinite(max_extrapolation_days) or max_extrapolation_days < 0:
            raise ValueError("max_extrapolation_days must be finite and nonnegative")
        if (
            not isfinite(days_to_expiry)
            or not isfinite(strike)
            or strike <= 0
            or days_to_expiry <= 0
            or days_to_expiry < d.min()
            or days_to_expiry > d.max() + max_extrapolation_days
        ):
            return None

        if days_to_expiry > d.max():
            if event_day is not None and (not isfinite(event_day) or event_day <= 0
                    or event_day > d.nlargest(2).min() and event_day <= days_to_expiry):
                raise ValueError("Cannot extrapolate an event interval")
            if len(p) < 2:
                return None

            terminal = p.tail(2)
            d1, d2 = terminal["days"].to_numpy()
            quotes = self.svi_quotes.groupby("days")
            f1, f2 = quotes["forward"].first().loc[[d1, d2]]
            log_forward = np.log(f2) + (
                (days_to_expiry - d2)
                / (d2 - d1)
                * (np.log(f2) - np.log(f1))
            )
            k = np.log(strike) - log_forward

            limits = quotes["log_moneyness"].agg(["min", "max"]).loc[[d1, d2]]
            if not limits["min"].max() - 1e-12 <= k <= limits["max"].min() + 1e-12:
                return None

            x = k - terminal.m
            w = terminal.a + terminal.b * (
                terminal.rho * x + np.hypot(x, terminal.sigma)
            )
            w1, w2 = w.to_numpy()
            if not np.isfinite([w1, w2]).all() or min(w1, w2) <= 0:
                raise ValueError("Check terminal SVI variance.")

            forward_variance = (w2 - w1) / (d2 - d1)
            if forward_variance < 0:
                raise ValueError("Negative forward variance in terminal SVI smiles.")

            from .svi_guard import safe_extension

            if not safe_extension(
                tuple(terminal.iloc[0][["a", "b", "rho", "m", "sigma"]]),
                tuple(terminal.iloc[1][["a", "b", "rho", "m", "sigma"]]),
                limits["min"].max(), limits["max"].min(),
                (days_to_expiry - d2) / (d2 - d1),
            ):
                raise ValueError("Unsafe SVI extrapolation: check calendar and butterfly risk.")

            total_variance = w2 + forward_variance * (days_to_expiry - d2)
            if not isfinite(total_variance) or total_variance <= 0:
                raise ValueError("Extrapolated total variance must be positive and finite.")

            warnings.warn(
                "SVI volatility extrapolated beyond the last calibrated maturity.",
                RuntimeWarning,
                stacklevel=2,
            )
            return float(np.sqrt(total_variance * 365 / days_to_expiry))

        # 1. Find surrounding expiries
        d1, d2 = d[d <= days_to_expiry].max(), d[d >= days_to_expiry].min()
        p = p[d.between(d1, d2)]

        # 2. Interpolate forward and calculate log-moneyness
        quotes = self.svi_quotes.groupby("days")
        f = quotes["forward"].first().loc[p.days]
        k = np.log(strike) - np.interp(days_to_expiry, p.days, np.log(f))

        # 3. Avoid extrapolation
        limits = quotes["log_moneyness"].agg(["min", "max"]).loc[p.days]
        if not limits["min"].max() - 1e-12 <= k <= limits["max"].min() + 1e-12:
            return None

        # 4. Calculate SVI total variance
        x = k - p.m
        w = p.a + p.b * (p.rho*x + np.hypot(x, p.sigma))

        if not np.isfinite(w).all() or (w <= 0).any() or (np.diff(w) < -1e-12).any():
            raise ValueError("Invalid SVI variance or calendar ordering.")
        if event_day is not None:
            from .expiry import variance_weight

            if not isfinite(event_day) or event_day <= 0:
                raise ValueError("Invalid event time")
            if d1 < event_day <= d2:
                if limits["min"].max() > 0 or limits["max"].min() < 0:
                    raise ValueError("Event clock requires ATM coverage in both smiles")
                atm = p.a + p.b * (np.hypot(p.m, p.sigma) - p.rho*p.m)
                weight = variance_weight(d1, d2, days_to_expiry, *atm, event_day=event_day)
                return sqrt(((1-weight)*w.iloc[0] + weight*w.iloc[1])*365/days_to_expiry)
        # 5. Interpolate total variance and return IV
        return float(np.sqrt(np.interp(days_to_expiry, p.days, w) * 365 / days_to_expiry))

    def dupire_vol(self, S, t, tolerance=1e-10):
        """Local volatility at stock level S after t calendar days. No extrapolation."""
        if not isfinite(tolerance) or tolerance < 0:
            raise ValueError("tolerance must be finite and nonnegative.")
        self._ensure_svi()
        p = self.svi_params.sort_values("days")
        S = np.asarray(S, dtype=float)
        if len(p) < 2 or not p.days.iloc[0] <= t <= p.days.iloc[-1]:
            return None if S.ndim == 0 else np.full_like(S, np.nan)

        # Use the right time derivative at a quoted expiry, left at the final one.
        i = min(p.days.searchsorted(t, side="right"), len(p) - 1)
        left, right = p.iloc[i-1], p.iloc[i]
        d1, d2 = left.days, right.days
        u = (t - d1) / (d2 - d1)

        # Evaluate both SVI smiles at the same log-forward moneyness.
        quotes = self.svi_quotes.groupby("days")
        f1, f2 = quotes.forward.first().loc[[d1, d2]]
        F = f1**(1-u) * f2**u
        valid = np.isfinite(S) & (S > 0)
        k = np.log(np.where(valid, S, F) / F)
        limits = quotes.log_moneyness.agg(["min", "max"]).loc[[d1, d2]]
        valid &= (limits["min"].max() - 1e-12 <= k) & (k <= limits["max"].min() + 1e-12)
        if not np.any(valid):
            return None if S.ndim == 0 else np.full_like(S, np.nan)
        k = k[valid]

        def smile(row):
            x = k - row.m
            r = np.hypot(x, row.sigma)
            w = row.a + row.b * (row.rho*x + r)
            wk = row.b * (row.rho + x/r)
            wkk = row.b * row.sigma**2 / r**3
            return np.array([w, wk, wkk])

        a, b = smile(left), smile(right)
        if not np.all((a[0] > 0) & (b[0] >= a[0]) & np.isfinite(b[0])):
            raise ValueError("Check SVI variance and calendar ordering.")
        w, wk, wkk = (1-u)*a + u*b
        wt = (b[0] - a[0]) * 365 / (d2 - d1)
        g = (1 - k*wk/(2*w))**2 - wk**2/4 * (1/w + 0.25) + wkk/2
        if not np.all(np.isfinite(g) & (g > tolerance)):
            raise ValueError("Unstable Dupire denominator.")

        vol = np.sqrt(wt / g)
        if S.ndim == 0:
            return float(vol[0])
        result = np.full_like(S, np.nan)
        result[valid] = vol
        return result

    def validate_dupire(self, S=265, t=30, tol_bp=1.0, *, bump_check=False):
        """Check one stock level and day. Optional bumps test numerical sensitivity."""
        self._ensure_svi()
        if not np.isfinite(tol_bp) or tol_bp < 0:
            raise ValueError("Use a finite nonnegative tolerance.")
        import QuantLib as ql

        p = self.svi_params.sort_values("days")
        actual = self.dupire_vol(S, t)
        if actual is None or not np.isfinite(actual):
            raise ValueError("Choose a point inside the calibrated surface.")
        if (p.days - t).abs().min() <= 0.0001 * 365:
            raise ValueError("QuantLib's time bump crosses an expiry. Test between expiries.")

        # A flat 20% implied surface must give 20% local volatility.
        flat = copy(self)
        flat.svi_params = p.assign(a=0.20**2 * p.days / 365, b=0.0)
        flat_vol = flat.dupire_vol(S, t)

        # Normalize by the forward so both implementations interpolate at fixed K/F.
        f = self.svi_quotes.groupby("days").forward.first().loc[p.days]
        z = float(S / np.exp(np.interp(t, p.days, np.log(f))))
        T = t / 365
        ref, dc = ql.Settings.instance().evaluationDate, ql.Actual365Fixed()
        dates = [ref + int(d) for d in p.days]
        smiles = [ql.SviSmileSection(r.days / 365, 1.0, [r.a, r.b, r.sigma, r.rho, r.m])
                for r in p.itertuples()]
        black = ql.PiecewiseBlackVarianceSurface(ref, dates, smiles, dc)
        zero = ql.YieldTermStructureHandle(ql.FlatForward(ref, 0.0, dc))
        local = ql.LocalVolSurface(ql.BlackVolTermStructureHandle(black), zero, zero, 1.0)

        # Recompute Dupire from normalized Black call prices, using wider strike bumps.
        def call(x, time):
            return ql.blackFormula(ql.Option.Call, x, 1.0, np.sqrt(black.blackVariance(time, x)))
        h, dt = z * 1e-4, 1e-5
        ct = (call(z, T+dt) - call(z, T-dt)) / (2*dt)
        czz = (call(z+h, T) - 2*call(z, T) + call(z-h, T)) / h**2
        if not np.isfinite([czz, ct]).all() or czz <= 0 or ct < 0:
            raise ValueError("Invalid call curvature or time slope.")
        price_vol = np.sqrt(2 * ct / (z**2 * czz))

        # One volatility basis point = 0.0001 in decimal volatility.
        checks = pd.DataFrame({
            "engine": [flat_vol, actual, actual],
            "reference": [0.20, price_vol, local.localVol(T, z)],
        }, index=["Flat 20%", "Black call differences", "QuantLib LocalVolSurface"])
        if bump_check:
            # Hold the time derivative fixed and vary only the log-strike step.
            var, k, dt = black.blackVariance, np.log(z), min(1e-4, T/2)
            w = var(T, z)
            wt = (var(T+dt, z) - var(T-dt, z)) / (2*dt)
            for h in (1e-5, 1e-4):
                up, down = var(T, z*np.exp(h)), var(T, z/np.exp(h))
                wk = (up - down) / (2*h)
                wkk = (up - 2*w + down) / h**2
                g = (1-k*wk/(2*w))**2 - wk**2/4 * (1/w + 0.25) + wkk/2
                value = np.sqrt(wt/g) if g > 0 and wt >= 0 else np.nan
                checks.loc[f"Variance step {h:.0e}"] = [actual, value]

        checks["error_bp"] = 1e4 * (checks.engine - checks.reference).abs()
        limits = [1e-7] + [tol_bp] * (len(checks)-1)  # The flat case is exact up to roundoff.
        checks["status"] = np.where(checks.error_bp <= limits, "PASS", "REVIEW")
        return checks

    def validate_dupire_grid(self, spots=None, days=None, tol_bp=1.0, *, S=None, t=None):
        """Return one row per (stock, day). Scalars and sequences both work.

        validate_dupire_grid(S=265, t=30) checks one point.
        validate_dupire_grid(spots=[260, 265], days=[15, 30]) checks four.
        Without arguments, use the original 250 to 280 grid between expiries.
        """
        if (S is not None and spots is not None) or (t is not None and days is not None):
            raise TypeError("Use either S or spots, and either t or days.")
        if not np.isfinite(tol_bp) or tol_bp < 0:
            raise ValueError("Use a finite nonnegative tolerance.")
        if S is not None:
            spots = S
        if t is not None:
            days = t

        self._ensure_svi()
        if spots is None:
            spots = range(250, 281, 5)
        if days is None:
            # At an expiry the time derivative can jump. Test inside each interval.
            d = sorted(self.svi_params.days.unique())
            days = []
            for left, right in zip(d, d[1:]):
                interior = range(int(left) + 1, int(right))
                days.extend(interior or [(left + right) / 2])

        spots = [spots] if np.isscalar(spots) else list(spots)
        days = [days] if np.isscalar(days) else list(days)
        if not spots or not days:
            raise ValueError("Provide at least one stock level and one test day.")

        columns = {
            "flat_bp": "Flat 20%",
            "call_bp": "Black call differences",
            "ql_bp": "QuantLib LocalVolSurface",
            "step_1e_5_bp": "Variance step 1e-05",
            "step_1e_4_bp": "Variance step 1e-04",
        }
        rows = []
        for day in days:
            for stock in spots:
                row = {"days": day, "stock": stock}
                try:
                    checks = self.validate_dupire(stock, day, tol_bp, bump_check=True)
                    ref = checks.loc["QuantLib LocalVolSurface"]
                    row["local_vol"], row["ql_vol"] = ref["engine"], ref["reference"]
                    for col, label in columns.items():
                        row[col] = checks.at[label, "error_bp"]
                    failed = checks.index[checks.status == "REVIEW"]
                    row["status"] = "REVIEW" if len(failed) else "PASS"
                    row["reason"] = ", ".join(failed)
                except (ValueError, RuntimeError) as exc:
                    row.update(status="UNCHECKED", reason=str(exc))
                rows.append(row)

        return pd.DataFrame(rows, columns=[
            "days", "stock", "local_vol", "ql_vol", *columns, "status", "reason"
        ])


    #Heston Model:
    def heston_initial_guess(self):
        from scipy.optimize import minimize_scalar

        self._ensure_svi()
        p = self.svi_params.sort_values("days")
        limits = self.svi_quotes.groupby("days").log_moneyness.agg(["min", "max"])
        atm = limits[(limits["min"] <= 0) & (limits["max"] >= 0)]
        p = p[(p.days >= 7) & p.days.isin(atm.index)]
        if len(p) < 4:
            raise ValueError("Need four ATM-covered expiries of at least 7 days.")

        # Annualized SVI variance and its first two k-derivatives at k = 0.
        T = p.days / 365
        r = np.hypot(p.m, p.sigma)
        v = (p.a + p.b * (r - p.rho * p.m)) / T
        slope = p.b * (p.rho - p.m / r) / T
        curve = p.b * p.sigma**2 / (T * r**3)

        v0, theta = v.head(3).median(), v.iloc[-1]
        s, c = slope.head(3).median(), curve.head(3).median()
        xi = max(np.sqrt(6 * v0 * c + 7 * s**2), 1e-6)
        rho = 2 * s / xi

        # ATM IV squared is a proxy for expected average variance.
        def loss(k):
            avg = theta + (v0 - theta) * (-np.expm1(-k * T)) / (k * T)
            return ((avg - v)**2).mean()

        kappa = 2.0 if np.isclose(v0, theta) else minimize_scalar(
            loss, bounds=(0.05, 30), method="bounded"
        ).x
        return dict(v0=float(v0), kappa=float(kappa), theta=float(theta),
                    xi=float(xi), rho=float(rho))

    def get_heston_iv(self, days_to_expiry, strike, params=None):
        # 1. Get calibrated parameters
        if params is None:
            params = getattr(self, "heston_params", None)
            if getattr(self, "_heston_snapshot", self.vols_df) is not self.vols_df:
                params = None  # Quotes were refreshed after calibration.

        if params is None:
            params = self.calibrate_heston()

        # 2. Get market inputs
        spot = self.spot
        if self.discount_curve is not None:
            rate = self.discount_curve.zero_rate(days_to_expiry)
        elif self.rate_curve is None:
            from derivpricing.analytics.interpol_r import interpolate_rates

            rate = interpolate_rates(days_to_expiry)
        else:
            from derivpricing.analytics.interpol_r import interpolate_rate_curve

            rate, extrapolated = interpolate_rate_curve(
                self.rate_curve, days_to_expiry
            )
            if extrapolated:
                warnings.warn(
                    f"Interest rate extrapolated to {days_to_expiry:g} days "
                    "using an endpoint tenor.",
                    RuntimeWarning,
                    stacklevel=2,
                )
        T = days_to_expiry / 365

        # 3. Calculate Heston call price
        dividend_yield = (
            self.dividend_curve.dividend_yield(
                spot, days_to_expiry, self.discount_curve
            )
            if self.dividend_curve is not None
            else self.dividend_yield
        )
        model = HestonModel(**params)
        price = model.call(
            spot,
            strike,
            days_to_expiry,
            rate,
            dividend_yield,
        )

        # 4. Convert Heston price to BSM implied volatility
        return self.implied_volatility(
            spot,
            strike,
            T,
            "call",
            price,
            rate=rate,
            dividend_yield=dividend_yield,
        )

    def calibrate_heston(
        self,
        *,
        enforce_feller=False,
        start=None,
        min_days=7,
        max_spread=0.50,
        holdout_day=None,
        event_day=None,
        regularization=0.0,
    ):
        """Fit one parameter set across expiries. max_spread is (ask-bid)/mid.

        Pass start as a parameter dict to try another seed. Run again after
        refreshing quotes. Set holdout_day to exclude one expiry from the fit
        and the automatic SVI seed, then score it separately. The diagnostics
        describe this fit's snapshot only. Optional event_day is ACT/365 days
        from the close, including a fraction for after-close news. A positive
        regularization adds weak parameter priors in vol points.
        """
        names = ("v0", "kappa", "theta", "xi", "rho")
        bounds = ([1e-5, 0.01, 1e-5, 0.0001, -0.999], [2., 50., 2., 5., 0.999])
        df = self.vols_df.copy()
        numeric = [
            "days",
            "strike",
            "rate_cc",
            "bid",
            "ask",
            "mid",
            "iv_mid",
            "dividend_yield",
        ]
        ok = np.isfinite(df[numeric]).all(axis=1)
        ok &= (df.days >= min_days) & (df.days > 0) & (df.strike > 0) & (df.iv_mid > 0)
        ok &= (df.bid > 0) & (df.ask >= df.bid) & (df.mid > 0)
        ok &= df.option_type.isin(["call", "put"])
        df = df[ok].copy()
        df["spread"] = (df.ask - df.bid) / df.mid
        df = df[df.spread <= max_spread].copy()
        train = (
            (df.days != holdout_day).to_numpy()
            if holdout_day is not None
            else np.ones(len(df), bool)
        )
        if holdout_day is not None and train.all():
            raise ValueError("No eligible quotes for the requested holdout day.")
        n_days = df.loc[train, "days"].nunique()
        if train.sum() < 6 or n_days < 2:
            raise ValueError("Need at least six valid quotes over multiple expiries.")

        if not isfinite(regularization) or regularization < 0:
            raise ValueError("Invalid regularization")
        if event_day is not None:
            maturities = df.days[train]
            if not (maturities.min() < event_day <= maturities.max() and n_days >= 3):
                raise ValueError("Need three training tenors bracketing the event")
            names += ("event_variance",)
            bounds[0].append(0.)
            bounds[1].append(1.)
        spot = float(self.spot)
        T = df.days.to_numpy(float) / 365
        dk = df.strike.to_numpy(float) * np.exp(-df.rate_cc.to_numpy(float) * T)
        asset_pv = spot * np.exp(-df.dividend_yield.to_numpy(float) * T)
        x = np.log(asset_pv / dk)
        puts = df.option_type.to_numpy() == "put"
        if np.any(np.where(puts, x < -1e-10, x > 1e-10)):
            raise ValueError("Expected OTM quotes using the zero-dividend forward.")
        inputs = (x, T, asset_pv, dk, puts)
        fit_inputs = (x[train], T[train], asset_pv[train], dk[train], puts[train])
        market = df.iv_mid.to_numpy(float)[train]
        # Give tighter quotes more weight and each maturity equal total weight.
        weight = 1 / (0.05 + df.spread)
        scale = np.sqrt(weight / weight.groupby(df.days).transform("sum")).to_numpy()[train]

        # In constrained mode the fourth optimizer variable is a fraction
        # of the admissible xi range. Recompute it at every trial point.
        xi_min, xi_max = bounds[0][3], bounds[1][3]

        def cap(kappa, theta):
            return min(xi_max, np.sqrt(2 * kappa * theta) * (1 - 1e-10))

        def unpack(p):
            v0, kappa, theta, xi, rho = p[:5]
            if enforce_feller:
                xi = xi_min + xi * (cap(kappa, theta) - xi_min)
            jump = p[5] if event_day is not None else 0.
            return HestonModel(v0, kappa, theta, xi, rho, event_day, jump)

        def residuals(params):
            price = _heston_prices(unpack(params), *fit_inputs)
            return 100 * scale * (_heston_ivs(price, *fit_inputs) - market)

        def objective(params):
            errors = residuals(params)
            if not regularization:
                return errors
            m = unpack(params)
            # Dampen weakly identified directions in short, sparse chains.
            prior = [log(m.kappa/2), log(m.theta/m.v0), m.xi, m.rho]
            return np.r_[errors, regularization * np.array(prior)]

        seed = start
        if seed is None:
            source = self
            if holdout_day is not None:
                source = copy(self)
                source.vols_df = self.vols_df[self.vols_df.days != holdout_day].copy()
                source.svi_params = None
            seed = source.heston_initial_guess()
        if event_day is not None:
            seed = {"event_variance": 0.0025, **seed}
        x0 = np.clip([seed[n] for n in names], *bounds)
        if enforce_feller:
            x0[3] = np.clip((x0[3] - xi_min) / (cap(x0[1], x0[2]) - xi_min), 0, 1)
            bounds[0][3], bounds[1][3] = 0., 1.
        fit = least_squares(objective, x0, bounds=bounds, method="trf",
                            x_scale="jac", diff_step=1e-5, max_nfev=200)
        if not fit.success:
            raise RuntimeError(fit.message)

        model = unpack(fit.x)
        df["sample"] = np.where(train, "fit", "holdout")
        df["model_price"] = _heston_prices(model, *inputs)
        df["model_iv"] = _heston_ivs(df.model_price.to_numpy(), *inputs)
        df["error_vol_pts"] = 100 * (df.model_iv - df.iv_mid)
        df["inside"] = df.model_price.between(df.bid, df.ask)
        df["price_error"] = df.model_price - df.mid

        def rmse(errors):
            return float(np.sqrt(np.mean(errors**2)))

        summary = df.groupby("days").agg(
            sample=("sample", "first"),
            quotes=("strike", "size"), iv_rmse_pts=("error_vol_pts", rmse),
            price_rmse=("price_error", rmse), inside_pct=("inside", lambda z: 100*z.mean()))
        margin = 2 * model.kappa * model.theta - model.xi**2
        at_limit = np.isclose(fit.x, bounds[0]) | np.isclose(fit.x, bounds[1])
        checks = {
            "enforce_feller": enforce_feller,
            "longest_fit_days": int(df.days[train].max()),
            "converged": fit.success,
            "quotes": int(train.sum()),
            "excluded": len(self.vols_df) - len(df),
            "iv_rmse_pts": rmse(df.error_vol_pts[train]),
            "inside_pct": float(100 * df.inside[train].mean()),
            "weighted_rmse_before": float(np.linalg.norm(residuals(x0))/np.sqrt(n_days)),
            "weighted_rmse_after": float(np.linalg.norm(fit.fun[:train.sum()])/np.sqrt(n_days)),
            "feller_margin": float(margin), "feller_ok": bool(margin >= 0),
            "at_bound": [n for n, hit in zip(names, at_limit) if hit],
        }
        if holdout_day is not None:
            checks["holdout_iv_rmse_pts"] = rmse(df.error_vol_pts[~train])
            checks["holdout_inside_pct"] = float(100*df.inside[~train].mean())
        checks["regularization"] = regularization
        if event_day is not None:
            checks.update(event_day=float(event_day), event_variance=float(model.event_variance))
        self.heston_summary = summary
        self.heston_checks = checks
        self.heston_fit = df
        self._heston_snapshot = self.vols_df
        self.heston_params = {n: float(getattr(model, n)) for n in names}
        if event_day is not None:
            self.heston_params["event_day"] = float(event_day)
        return self.heston_params.copy()

    def compare_heston(self, **kwargs):
        """Fit both modes with the same quotes. Preserve the current engine fit."""
        rows = []
        for enforce in (False, True):
            trial = copy(self)
            params = trial.calibrate_heston(enforce_feller=enforce, **kwargs)
            rows.append({**params, **trial.heston_checks})
        return pd.DataFrame(rows).set_index("enforce_feller")


def _heston_prices(model, x, T, asset_pv, discounted_strike, puts):
    """Reuse a single Fourier integration for all strikes at each expiry."""
    calls = np.empty_like(x)
    for t in np.unique(T):
        idx = T == t
        k = x[idx]

        def integrand(u):
            phi = model._phi(u - 0.5j, t)
            return (np.exp(1j*u*k) * phi).real / (u*u + 0.25)

        integral, err = quad_vec(integrand, 0, np.inf, epsabs=1e-10, epsrel=1e-10)
        if not np.isfinite(err) or err > 1e-7:
            raise ArithmeticError(f"Fourier integration failed at {t*365:g} days.")
        calls[idx] = (
            asset_pv[idx]
            - np.sqrt(asset_pv[idx] * discounted_strike[idx]) * integral / np.pi
        )

    # Put-call parity, so each model price is compared to its original quote.
    return np.where(puts, calls - asset_pv + discounted_strike, calls)


def _heston_ivs(price, x, T, asset_pv, discounted_strike, puts):
    """Batch BSM inversion by bisection. x = log(F/K)."""
    sign = np.where(puts, -1., 1.)
    lo, hi = np.zeros_like(x), np.full_like(x, 8.)
    if np.any(~np.isfinite(price)) or np.any(price < -1e-8):
        raise ArithmeticError("Invalid model price.")
    for _ in range(40):
        vol = (lo + hi) / 2
        std = vol * np.sqrt(T)
        d1 = x / std + std / 2
        value = sign * (
            asset_pv * ndtr(sign * d1)
            - discounted_strike * ndtr(sign * (d1 - std))
        )
        lo, hi = np.where(value < price, vol, lo), np.where(value < price, hi, vol)
    if np.any(hi >= 8.):
        raise ArithmeticError("IV above the 800% bracket.")
    return np.where(price <= 0, 0., (lo + hi) / 2)
