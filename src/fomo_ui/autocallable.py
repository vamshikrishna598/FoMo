"""Structured backend adapter for single-name and worst-of Autocallable notes."""

from time import perf_counter
from typing import Literal

import numpy as np
from pydantic import Field, field_validator, model_validator

from derivpricing.instruments.equity.autocallable import Autocallable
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


class AutocallOverrides(FiniteModel):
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


class AutocallNumerical(FiniteModel):
    paths: int = Field(default=100_000, ge=100, le=2_000_000)
    seed: int = Field(default=42, ge=0, le=2**32 - 1)
    greek_bump: float = Field(default=0.01, gt=0, lt=1)


class AutocallTicket(FiniteModel):
    tickers: tuple[str, ...] = ()
    ticker: str | None = None
    initial_spots: tuple[float, ...] = ()
    observation_days: tuple[int, ...]
    coupon: float = Field(ge=0)
    coupon_barrier: float = Field(default=0.80, gt=0)
    call_barrier: float | tuple[float, ...] = 1.0
    knock_in: float = Field(default=0.60, gt=0, le=1)
    memory: bool = True
    notional: float = Field(default=1000.0, gt=0)
    monitoring: Literal["maturity", "observation", "daily"] = "maturity"
    first_call: int = Field(default=1, ge=1)
    already_hit: bool = False
    missed_coupons: int = Field(default=0, ge=0)
    vol_model: Literal["market_iv", "linear", "svi", "manual"] = "svi"
    correlation: list[list[float]] | None = None
    overrides: AutocallOverrides = Field(default_factory=AutocallOverrides)
    vols: float | list[float] | tuple[float, ...] | None = None
    numerical: AutocallNumerical = Field(default_factory=AutocallNumerical)
    include_greeks: bool = True
    instrument: Literal["autocallable"] = "autocallable"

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
            raise ValueError("Autocallable tickers must be distinct.")
        if self.initial_spots and len(self.initial_spots) != len(names):
            raise ValueError("Initial fixings must match the number of tickers.")
        if self.vols is not None and (
            self.overrides.vol is not None or self.overrides.vols is not None
        ):
            raise ValueError("Supply volatility overrides in one location only.")
        self.tickers = tuple(names)
        return self


Ticket = AutocallTicket
Request = AutocallTicket
AutocallableTicket = AutocallTicket
Overrides = AutocallOverrides
Numerical = AutocallNumerical


def analyse(ticket: AutocallTicket | dict, markets=None):
    ticket = ticket if isinstance(ticket, AutocallTicket) else AutocallTicket.model_validate(ticket)
    snapshots = load_markets(list(ticket.tickers), markets)
    overrides = ticket.overrides
    vols = (
        ticket.vols
        if ticket.vols is not None
        else overrides.vol
        if overrides.vol is not None
        else overrides.vols
    )
    final_day = ticket.observation_days[-1]
    spots, rate, volatility, q = multi_market_inputs(
        snapshots,
        final_day,
        vol_model=ticket.vol_model,
        vols=nested_vector(vols),
        spot=nested_vector(overrides.spot),
        rate=overrides.rate,
        dividend_yield=nested_vector(overrides.dividend_yield),
    )
    correlation, correlation_source = correlation_details(
        snapshots, ticket.correlation
    )
    initial_spots = (
        tuple(ticket.initial_spots) if ticket.initial_spots else tuple(spots)
    )
    trade = Autocallable(
        initial_spots=initial_spots,
        observation_days=ticket.observation_days,
        coupon=ticket.coupon,
        coupon_barrier=ticket.coupon_barrier,
        call_barrier=ticket.call_barrier,
        knock_in=ticket.knock_in,
        memory=ticket.memory,
        notional=ticket.notional,
        monitoring=ticket.monitoring,
        first_call=ticket.first_call,
        already_hit=ticket.already_hit,
        missed_coupons=ticket.missed_coupons,
    )
    started = perf_counter()
    result = trade.price_mc(
        spots,
        rate,
        volatility,
        correlation,
        q,
        ticket.numerical.paths,
        ticket.numerical.seed,
    )
    runtime_ms = (perf_counter() - started) * 1000.0
    payload = result_payload(result)
    greeks = (
        trade.greeks(
            spots,
            rate,
            volatility,
            correlation,
            q,
            ticket.numerical.paths,
            ticket.numerical.seed,
            ticket.numerical.greek_bump,
        )
        if ticket.include_greeks
        else {}
    )
    performance = np.asarray(spots) / np.asarray(initial_spots)
    sources = market_sources(snapshots)
    sources["correlation"] = correlation_source
    worst_today = finite(min(performance), "worst performance")
    survival = max(0.0, 1.0 - sum(payload["call_probabilities"]))
    output = {
        "product": "autocallable",
        "instrument": "Autocallable",
        "contract": {
            "tickers": list(ticket.tickers),
            "initial_spots": list(initial_spots),
            "observation_days": list(ticket.observation_days),
            "coupon": ticket.coupon,
            "coupon_barrier": ticket.coupon_barrier,
            "call_barrier": json_value(trade.call_barrier),
            "knock_in": ticket.knock_in,
            "memory": ticket.memory,
            "notional": ticket.notional,
            "monitoring": ticket.monitoring,
            "first_call": ticket.first_call,
        },
        "inputs": {
            "maturity_days": final_day,
            "forwards": json_value(
                np.asarray(spots) * np.exp((rate - np.asarray(q)) * final_day / 365)
            ),
            "discount_factor": float(np.exp(-rate * final_day / 365)),
            "vol_source": "Override" if vols is not None else ticket.vol_model,
            "spots": json_value(spots),
            "performance": json_value(performance),
            "rate": rate,
            "dividend_yields": json_value(q),
            "volatilities": json_value(volatility),
            "correlation": correlation_source,
        },
        "price": finite(payload["price"]),
        "standard_error": finite(payload["standard_error"]),
        "ci95": json_value(result.ci95),
        "paths": payload["paths"],
        "runtime_ms": finite(runtime_ms, "runtime_ms"),
        "result": payload,
        "greeks": json_value(greeks, "greeks"),
        "analytics": {
            "coupon_pv": payload["coupon_pv"],
            "principal_pv": payload["principal_pv"],
            "call_probabilities": payload["call_probabilities"],
            "conditional_maturity_probability": survival,
            "maturity_probability": payload["maturity_probability"],
            "loss_probability": payload["loss_probability"],
            "expected_life_years": payload["expected_life_years"],
            "fair_coupon": payload["fair_coupon"],
            "worst_performance": worst_today,
            "distance_to_coupon_barrier": worst_today - ticket.coupon_barrier,
            "distance_to_knock_in": worst_today - ticket.knock_in,
            "current_coupon_eligible": worst_today >= ticket.coupon_barrier,
            "current_knock_in_breached": (
                ticket.already_hit
                or (
                    ticket.monitoring != "maturity"
                    and worst_today <= ticket.knock_in
                )
            ),
        },
        "lifecycle": {
            "state": "running" if ticket.already_hit or ticket.missed_coupons else "inception",
            "already_hit": ticket.already_hit,
            "missed_coupons": ticket.missed_coupons,
            "next_observation_day": ticket.observation_days[0],
            "maturity_day": ticket.observation_days[-1],
            "remaining_observation_days": list(ticket.observation_days),
            "coupon_memory": ticket.memory,
        },
        "correlation": correlation_source,
        "sources": sources,
        "market_metadata": market_metadata(snapshots),
        "limitations": [
            "Risk-neutral simulation uses constant-volatility correlated GBM and a fixed seed.",
            "Daily monitoring is limited to the simulated daily grid and "
            "disclosed convention.",
            "Current spot does not prove historical barrier breaches; prior "
            "state must be supplied.",
            "No issuer credit spread, stochastic rates, recovery, liquidity "
            "or path-data reconciliation is included.",
        ],
    }
    return json_value(output, "autocall_analysis")


analyze = analyse


class AutocallComparisonRequest(FiniteModel):
    ticket: AutocallTicket
    tolerance: float = Field(default=0.02, gt=0, le=10)


ComparisonRequest = AutocallComparisonRequest


def comparison(request: AutocallComparisonRequest | dict, markets=None, snap=None):
    request = (
        request
        if isinstance(request, AutocallComparisonRequest)
        else AutocallComparisonRequest.model_validate(request)
    )
    ticket = request.ticket
    snapshots = load_markets(list(ticket.tickers), markets)
    full = ticket.numerical.paths
    quick = max(500, full // 4)
    rows = []
    for name, paths in (("Quick MC", quick), ("Full MC", full)):
        trial = ticket.model_copy(
            update={"numerical": ticket.numerical.model_copy(
                update={"paths": paths}
            )}
        )
        started = perf_counter()
        result = analyse(trial, snapshots)
        rows.append({
            "name": name,
            "engine": "mc",
            "price": finite(result["price"]),
            "difference": None,
            "standard_error": finite(result["standard_error"]),
            "runtime_ms": finite((perf_counter() - started) * 1000.0),
            "status": "ok",
            "error": None,
        })
    reference = rows[-1]["price"]
    for row in rows:
        row["difference"] = row["price"] - reference
        if abs(row["difference"]) > request.tolerance:
            row["status"] = "review"
    return {
        "tolerance": request.tolerance,
        "rows": rows,
        "references": {"full_mc": reference},
    }


compare = comparison

