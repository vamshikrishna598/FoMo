"""Structured backend adapter for BasketOption."""

from time import perf_counter
from typing import Literal

import numpy as np
from pydantic import Field, field_validator, model_validator

from derivpricing.instruments.equity.basket import BasketOption
from derivpricing.instruments.equity.market_adapter import multi_market_inputs

from ._structured import (
    FiniteModel,
    correlation_details,
    finite,
    json_value,
    load_markets,
    market_metadata,
    market_sources,
    nested_vector,
    result_payload,
)


class BasketOverrides(FiniteModel):
    spot: float | list[float] | tuple[float, ...] | None = None
    rate: float | None = None
    dividend_yield: float | list[float] | tuple[float, ...] | None = None
    vol: float | list[float] | tuple[float, ...] | None = None
    vols: float | list[float] | tuple[float, ...] | None = None

    @model_validator(mode="after")
    def one_volatility_field(self):
        if self.vol is not None and self.vols is not None:
            raise ValueError("Use either vol or vols, not both.")
        return self


class BasketNumerical(FiniteModel):
    paths: int = Field(default=100_000, ge=100, le=2_000_000)
    seed: int = Field(default=42, ge=0, le=2**32 - 1)


class BasketTicket(FiniteModel):
    tickers: tuple[str, ...] = ()
    ticker: str | None = None
    strike: float = Field(gt=0)
    days: int = Field(gt=0, le=3650)
    option_type: Literal["call", "put"]
    weights: tuple[float, ...] | None = None
    average: Literal["arithmetic", "geometric"] = "arithmetic"
    vol_model: Literal["market_iv", "linear", "svi", "manual"] = "svi"
    correlation: list[list[float]] | None = None
    overrides: BasketOverrides = Field(default_factory=BasketOverrides)
    vols: float | list[float] | tuple[float, ...] | None = None
    numerical: BasketNumerical = Field(default_factory=BasketNumerical)
    include_greeks: bool = True
    instrument: Literal["basket"] = "basket"

    @field_validator("tickers")
    @classmethod
    def normalise_tickers(cls, value):
        return tuple(str(item).strip().upper() for item in value)

    @model_validator(mode="after")
    def complete_contract(self):
        names = list(self.tickers)
        if self.ticker is not None:
            ticker = self.ticker.strip().upper()
            if names and names != [ticker]:
                raise ValueError("ticker and tickers describe different baskets.")
            names = [ticker]
        if not names:
            raise ValueError("Supply tickers or ticker.")
        if len(set(names)) != len(names):
            raise ValueError("Basket tickers must be distinct.")
        weights = self.weights or tuple([1.0 / len(names)] * len(names))
        if len(weights) != len(names):
            raise ValueError("Weights must match the number of tickers.")
        if any(weight < 0 for weight in weights) or abs(sum(weights) - 1.0) > 1e-10:
            raise ValueError("Weights must be nonnegative and sum to one.")
        if self.vols is not None and (
            self.overrides.vol is not None or self.overrides.vols is not None
        ):
            raise ValueError("Supply volatility overrides in one location only.")
        self.tickers = tuple(names)
        self.weights = tuple(weights)
        return self


Ticket = BasketTicket
Request = BasketTicket
BasketOptionTicket = BasketTicket
Overrides = BasketOverrides
Numerical = BasketNumerical


def analyse(ticket: BasketTicket | dict, markets=None):
    ticket = ticket if isinstance(ticket, BasketTicket) else BasketTicket.model_validate(ticket)
    snapshots = load_markets(list(ticket.tickers), markets)
    overrides = ticket.overrides
    vols = (
        ticket.vols
        if ticket.vols is not None
        else overrides.vol
        if overrides.vol is not None
        else overrides.vols
    )
    spots, rate, volatility, q = multi_market_inputs(
        snapshots,
        ticket.days,
        vol_model=ticket.vol_model,
        vols=nested_vector(vols),
        spot=nested_vector(overrides.spot),
        rate=overrides.rate,
        dividend_yield=nested_vector(overrides.dividend_yield),
    )
    correlation, correlation_source = correlation_details(
        snapshots, ticket.correlation
    )
    trade = BasketOption(
        ticket.strike,
        ticket.days,
        ticket.option_type,
        ticket.weights,
        ticket.average,
    )

    started = perf_counter()
    if ticket.average == "geometric":
        value = trade.price_geometric(
            spots, rate, volatility, correlation, q
        )
        payload = {
            "price": finite(value),
            "standard_error": 0.0,
            "paths": 0,
        }
    else:
        result = trade.price_mc(
            spots,
            rate,
            volatility,
            correlation,
            q,
            ticket.numerical.paths,
            ticket.numerical.seed,
        )
        payload = result_payload(result)
    runtime_ms = (perf_counter() - started) * 1000.0

    price = finite(payload["price"])
    standard_error = finite(payload["standard_error"])
    if ticket.include_greeks:
        greeks = trade.greeks(
            spots,
            rate,
            volatility,
            correlation,
            q,
            ticket.numerical.paths,
            ticket.numerical.seed,
        )
    else:
        greeks = {}
    weights = np.asarray(ticket.weights, dtype=float)
    spot_level = finite(weights @ spots, "basket spot")
    forward_level = finite(
        weights @ (spots * np.exp((rate - q) * ticket.days / 365.0)),
        "basket forward",
    )
    intrinsic = finite(trade.payoff(spot_level), "intrinsic")
    sources = market_sources(snapshots)
    sources["correlation"] = correlation_source

    output = {
        "product": "basket",
        "instrument": "BasketOption",
        "contract": {
            "tickers": list(ticket.tickers),
            "strike": ticket.strike,
            "days": ticket.days,
            "option_type": ticket.option_type,
            "weights": list(ticket.weights),
            "average": ticket.average,
        },
        "inputs": {
            "spots": json_value(spots),
            "rate": rate,
            "dividend_yields": json_value(q),
            "volatilities": json_value(volatility),
            "correlation": correlation_source,
        },
        "price": price,
        "standard_error": standard_error,
        "ci95": [price - 1.96 * standard_error, price + 1.96 * standard_error],
        "paths": payload["paths"],
        "runtime_ms": finite(runtime_ms, "runtime_ms"),
        "result": {
            **payload,
            "ci95": [price - 1.96 * standard_error, price + 1.96 * standard_error],
        },
        "greeks": json_value(greeks, "greeks"),
        "analytics": {
            "basket_spot": spot_level,
            "basket_forward": forward_level,
            "moneyness": "ATM"
            if abs(spot_level / ticket.strike - 1.0) <= 0.01
            else "ITM"
            if (ticket.option_type == "call" and spot_level > ticket.strike)
            or (ticket.option_type == "put" and spot_level < ticket.strike)
            else "OTM",
            "intrinsic": intrinsic,
            "time_value": price - intrinsic,
            "effective_assets": int(np.count_nonzero(weights)),
            "geometric_control_variate": ticket.average == "arithmetic",
            "pricing_method": "analytic_geometric"
            if ticket.average == "geometric"
            else "correlated_gbm_monte_carlo",
        },
        "lifecycle": {
            "state": "inception",
            "elapsed_days": 0,
            "remaining_days": ticket.days,
            "observation_style": "terminal",
        },
        "correlation": correlation_source,
        "sources": sources,
        "market_metadata": market_metadata(snapshots),
        "limitations": [
            "Only long-only baskets with fixed, nonnegative weights are supported.",
            "Arithmetic pricing is Monte Carlo under correlated GBM; "
            "Greeks reuse the fixed seed.",
            "Volatility is static and correlation is spot-return correlation, "
            "not implied correlation.",
            "No discrete dividends, jumps, transaction costs or funding/basis "
            "adjustment is modeled.",
        ],
    }
    return json_value(output, "basket_analysis")


analyze = analyse


class BasketComparisonRequest(FiniteModel):
    ticket: BasketTicket
    tolerance: float = Field(default=0.02, gt=0, le=10)


ComparisonRequest = BasketComparisonRequest


def comparison(request: BasketComparisonRequest | dict, markets=None, snap=None):
    request = (
        request
        if isinstance(request, BasketComparisonRequest)
        else BasketComparisonRequest.model_validate(request)
    )
    ticket = request.ticket
    snapshots = load_markets(list(ticket.tickers), markets)
    overrides = ticket.overrides
    vols = ticket.vols if ticket.vols is not None else (
        overrides.vol if overrides.vol is not None else overrides.vols
    )
    spots, rate, volatility, q = multi_market_inputs(
        snapshots, ticket.days, ticket.vol_model, nested_vector(vols),
        spot=nested_vector(overrides.spot), rate=overrides.rate,
        dividend_yield=nested_vector(overrides.dividend_yield),
    )
    correlation, _ = correlation_details(snapshots, ticket.correlation)
    geometric_trade = BasketOption(
        ticket.strike, ticket.days, ticket.option_type,
        ticket.weights, "geometric"
    )
    arithmetic_trade = BasketOption(
        ticket.strike, ticket.days, ticket.option_type,
        ticket.weights, "arithmetic"
    )
    reference = finite(
        geometric_trade.price_geometric(spots, rate, volatility, correlation, q)
    )
    rows = [{
        "name": "Geometric Analytic", "engine": "geometric",
        "price": reference, "difference": 0.0, "standard_error": None,
        "runtime_ms": 0.0, "status": "ok", "error": None,
    }]
    for name, trade in (
        ("Arithmetic MC", arithmetic_trade),
        ("Geometric MC", geometric_trade),
    ):
        started = perf_counter()
        result = trade.price_mc(
            spots, rate, volatility, correlation, q,
            ticket.numerical.paths, ticket.numerical.seed
        )
        value = finite(result.price)
        difference = value - reference
        rows.append({
            "name": name, "engine": "mc", "price": value,
            "difference": difference,
            "standard_error": finite(result.standard_error),
            "runtime_ms": (perf_counter() - started) * 1000.0,
            "status": "review" if abs(difference) > request.tolerance else "ok",
            "error": None,
        })
    return {
        "tolerance": request.tolerance,
        "rows": rows,
        "references": {"geometric": reference},
    }


compare = comparison

