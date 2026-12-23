"""Structured backend adapter for VarianceSwap."""

from math import exp, sqrt
from time import perf_counter
from typing import Literal

from pydantic import AliasChoices, Field, model_validator

from derivpricing.instruments.equity.market_adapter import single_market_inputs
from derivpricing.instruments.equity.variance_swap import VarianceSwap

from ._structured import (
    FiniteModel,
    finite,
    json_value,
    load_markets,
    market_metadata,
    market_sources,
    result_payload,
)


class VarianceOverrides(FiniteModel):
    spot: float | None = Field(default=None, gt=0)
    rate: float | None = None
    dividend_yield: float | None = Field(default=None, ge=-0.5, le=1)
    vol: float | None = Field(default=None, gt=0)


class VarianceNumerical(FiniteModel):
    paths: int = Field(default=100_000, ge=100, le=2_000_000)
    seed: int = Field(default=42, ge=0, le=2**32 - 1)


class VarianceTicket(FiniteModel):
    ticker: str
    strike_vol: float = Field(ge=0)
    days: int = Field(gt=0, le=3650)
    observations: int = Field(gt=0, le=10_000)
    notional: float = Field(default=1.0, gt=0)
    annualization: float = Field(default=252.0, gt=0)
    engine: Literal["fair_variance", "flat_strip"] = "fair_variance"
    vol_model: Literal["market_iv", "linear", "svi", "manual"] = "svi"
    overrides: VarianceOverrides = Field(default_factory=VarianceOverrides)
    numerical: VarianceNumerical = Field(default_factory=VarianceNumerical)
    observed_prices: tuple[float, ...] = Field(
        default=(), validation_alias=AliasChoices("observed_prices", "fixings")
    )
    remaining_variance: float | None = Field(default=None, ge=0)
    remaining_days: float | None = Field(default=None, ge=0)
    include_greeks: bool = True
    include_mc: bool = True
    instrument: Literal["variance"] = "variance"

    @model_validator(mode="after")
    def lifecycle_inputs(self):
        if (self.remaining_variance is None) != (self.remaining_days is None):
            raise ValueError("Supply remaining_variance and remaining_days together.")
        if self.observed_prices and len(self.observed_prices) < 2:
            raise ValueError("observed_prices requires the initial fixing plus a close.")
        if self.remaining_variance is not None and len(self.observed_prices) < 2:
            raise ValueError("Lifecycle valuation requires observed closing prices.")
        if len(self.observed_prices) > self.observations + 1:
            raise ValueError("observed_prices exceeds the contract observation schedule.")
        if self.remaining_days is not None and self.remaining_days >= self.days:
            raise ValueError("remaining_days must be less than original days.")
        return self


Ticket = VarianceTicket
Request = VarianceTicket
VarianceSwapTicket = VarianceTicket
Overrides = VarianceOverrides
Numerical = VarianceNumerical


def _lifecycle(trade, ticket, rate, fair_variance):
    observed = len(ticket.observed_prices) - 1
    remaining_observations = ticket.observations - max(observed, 0)
    data = {
        "state": "inception" if not ticket.observed_prices else "running",
        "observations_completed": max(observed, 0),
        "remaining_observations": remaining_observations,
        "original_days": ticket.days,
        "remaining_days": (
            ticket.days
            if ticket.remaining_days is None
            else ticket.remaining_days
        ),
        "settlement_ready": observed == ticket.observations,
    }
    if ticket.observed_prices:
        realized = trade.realized_variance(ticket.observed_prices)
        data["realized_variance_partial"] = realized
        data["realized_vol_partial"] = sqrt(realized)
    if ticket.remaining_variance is not None:
        data["mark_to_market"] = trade.mark_to_market(
            ticket.observed_prices,
            ticket.remaining_variance,
            ticket.remaining_days,
            rate,
        )
    elif observed == ticket.observations and ticket.observed_prices:
        data["settlement_cashflow"] = trade.settle(ticket.observed_prices)
    else:
        data["forecast_fair_variance"] = fair_variance
    return data


def analyse(ticket: VarianceTicket | dict, market=None, markets=None):
    ticket = ticket if isinstance(ticket, VarianceTicket) else VarianceTicket.model_validate(ticket)
    supplied = markets if markets is not None else (
        [market] if market is not None else None
    )
    snapshot = load_markets([ticket.ticker], supplied)[0]
    overrides = ticket.overrides
    spot, rate, volatility, q = single_market_inputs(
        snapshot,
        ticket.days,
        strike=snapshot.spot if overrides.spot is None else overrides.spot,
        vol_model=ticket.vol_model,
        vol=overrides.vol,
        spot=overrides.spot,
        rate=overrides.rate,
        dividend_yield=overrides.dividend_yield,
    )
    trade = VarianceSwap(
        ticket.strike_vol,
        ticket.days,
        ticket.observations,
        ticket.notional,
        ticket.annualization,
    )
    started = perf_counter()
    if ticket.engine == "fair_variance":
        fair_variance = trade.fair_variance(rate, volatility, q)
        strip = None
    else:
        forward, strikes, premiums = trade.flat_strip(
            spot, rate, volatility, q
        )
        fair_variance = trade.strip_variance(
            forward, rate, strikes, premiums
        )
        strip = {
            "forward": finite(forward),
            "strike_count": len(strikes),
            "strike_min": finite(min(strikes)),
            "strike_max": finite(max(strikes)),
        }
    price = trade.price(fair_variance, rate)
    runtime_ms = (perf_counter() - started) * 1000.0

    monte_carlo = (
        result_payload(
            trade.price_mc(
                rate,
                volatility,
                q,
                ticket.numerical.paths,
                ticket.numerical.seed,
            )
        )
        if ticket.include_mc
        else None
    )
    greeks = (
        trade.greeks_from_market(
            market=snapshot,
            engine=ticket.engine,
            vol_model=ticket.vol_model,
            vol=overrides.vol,
            spot=overrides.spot,
            rate=overrides.rate,
            dividend_yield=overrides.dividend_yield,
        )
        if ticket.include_greeks
        else {}
    )
    fair_variance_standard_error = (
        finite(monte_carlo["standard_error"]) if monte_carlo is not None else 0.0
    )
    discount_factor = exp(-rate * ticket.days / 365.0)
    price_standard_error = (
        fair_variance_standard_error
        * ticket.notional
        * 10_000.0
        * discount_factor
    )
    coverage = trade.variance_strip_report(
        market=snapshot, vol_model=ticket.vol_model
    )
    sources = market_sources([snapshot])
    output = {
        "product": "variance_swap",
        "product_id": "variance",
        "instrument": "VarianceSwap",
        "contract": {
            "ticker": ticket.ticker,
            "strike_vol": ticket.strike_vol,
            "strike_variance": ticket.strike_vol**2,
            "days": ticket.days,
            "observations": ticket.observations,
            "notional": ticket.notional,
            "annualization": ticket.annualization,
            "engine": ticket.engine,
        },
        "inputs": {
            "spot": spot,
            "rate": rate,
            "dividend_yield": q,
            "volatility": volatility,
        },
        "price": finite(price),
        "fair_variance": finite(fair_variance),
        "fair_vol": finite(sqrt(fair_variance)),
        "strike_variance": ticket.strike_vol**2,
        "variance_spread": finite(fair_variance - ticket.strike_vol**2),
        "standard_error": finite(price_standard_error),
        "ci95": [
            finite(price - 1.96 * price_standard_error),
            finite(price + 1.96 * price_standard_error),
        ],
        "runtime_ms": finite(runtime_ms, "runtime_ms"),
        "result": {
            "price": finite(price),
            "fair_variance": finite(fair_variance),
            "standard_error": finite(price_standard_error),
            "fair_variance_standard_error": fair_variance_standard_error,
            "fair_variance_ci95": (
                json_value(monte_carlo["ci95"])
                if monte_carlo
                else [fair_variance, fair_variance]
            ),
            "discount_factor": finite(discount_factor),
            "payoff": finite(trade.payoff(fair_variance)),
            "monte_carlo": monte_carlo,
            "flat_strip": strip,
        },
        "greeks": json_value(greeks, "greeks"),
        "analytics": {
            "variance_notional_per_point": ticket.notional * 10_000.0,
            "fair_minus_strike": finite(fair_variance - ticket.strike_vol**2),
            "fair_vol_minus_strike_vol": finite(
                sqrt(fair_variance) - ticket.strike_vol
            ),
            "vega01_equivalent": (
                finite(trade.price(
                    trade.fair_variance(rate, volatility + 0.01, q), rate
                ) - price)
                if ticket.engine == "fair_variance"
                else None
            ),
            "strip_coverage": json_value(coverage, "strip_coverage"),
        },
        "lifecycle": json_value(
            _lifecycle(trade, ticket, rate, fair_variance), "lifecycle"
        ),
        "sources": sources,
        "market_metadata": market_metadata([snapshot]),
        "limitations": [
            "The fair-variance engine assumes constant-volatility GBM and equally spaced returns.",
            "The flat-strip engine is a synthetic Black-Scholes strip, not a "
            "market-strike replication.",
            "The uncapped payoff can be large; path discretization and "
            "jump/variance risk are not modeled.",
            "Observed market option-chain coverage is reported separately and "
            "is not silently substituted.",
        ],
    }
    return json_value(output, "variance_analysis")


analyze = analyse


class VarianceComparisonRequest(FiniteModel):
    ticket: VarianceTicket
    tolerance: float = Field(default=0.02, gt=0, le=10)


ComparisonRequest = VarianceComparisonRequest


def comparison(request: VarianceComparisonRequest | dict, markets=None, snap=None):
    request = (
        request
        if isinstance(request, VarianceComparisonRequest)
        else VarianceComparisonRequest.model_validate(request)
    )
    ticket = request.ticket
    snapshot = load_markets([ticket.ticker], markets)[0]
    spot, rate, volatility, q = single_market_inputs(
        snapshot, ticket.days, strike=snapshot.spot,
        vol_model=ticket.vol_model, vol=ticket.overrides.vol,
        spot=ticket.overrides.spot, rate=ticket.overrides.rate,
        dividend_yield=ticket.overrides.dividend_yield,
    )
    trade = VarianceSwap(
        ticket.strike_vol, ticket.days, ticket.observations,
        ticket.notional, ticket.annualization
    )
    fair = trade.fair_variance(rate, volatility, q)
    analytic = trade.price(fair, rate)
    started = perf_counter()
    mc = trade.price_mc(
        rate, volatility, q, ticket.numerical.paths, ticket.numerical.seed
    )
    forward, strikes, premiums = trade.flat_strip(spot, rate, volatility, q)
    strip_variance = trade.strip_variance(forward, rate, strikes, premiums)
    strip = trade.price(strip_variance, rate)
    rows = []
    for name, engine, value, se in (
        ("Analytic Fair Variance", "fair_variance", analytic, 0.0),
        ("Synthetic Strip", "flat_strip", strip, 0.0),
        ("Monte Carlo", "mc", mc.price, mc.standard_error),
    ):
        difference = value - analytic
        rows.append({
            "name": name, "engine": engine, "price": finite(value),
            "difference": finite(difference), "standard_error": finite(se),
            "runtime_ms": 0.0 if engine != "mc" else (perf_counter() - started) * 1000.0,
            "status": "review" if abs(difference) > request.tolerance else "ok",
            "error": None,
        })
    return {
        "tolerance": request.tolerance, "rows": rows,
        "references": {"analytic": analytic},
    }


compare = comparison

