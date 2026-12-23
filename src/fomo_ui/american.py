"""American-option API adapter. Pricing is delegated to derivpricing."""

from math import isfinite
from time import perf_counter
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from derivpricing.instruments.equity.AmericanOption import AmericanOption
from derivpricing.instruments.equity.market_adapter import single_market_inputs
from derivpricing.marketdata.snapshot import MarketSnapshot

from .european import Manual, Overrides, public_inputs


class Numerical(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    paths: int = Field(default=100_000, ge=2, le=2_000_000)
    steps: int = Field(default=1_000, ge=1, le=20_000)
    time_steps: int = Field(default=400, ge=10, le=5_000)
    space_steps: int = Field(default=600, ge=20, le=5_000)
    seed: int = Field(default=42, ge=0, le=2**32 - 1)


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    ticker: str = Field(pattern=r"^[A-Z][A-Z0-9.\-]{0,11}$")
    instrument: Literal["american"] = "american"
    strike: float = Field(gt=0)
    days: int = Field(gt=0, le=3650)
    option_type: Literal["call", "put"]
    engine: Literal["binomial", "pde", "lsm"] = "binomial"
    vol_model: Literal["market_iv", "linear", "svi", "manual"] = "svi"
    manual: Manual | None = None
    overrides: Overrides = Field(default_factory=Overrides)
    numerical: Numerical = Field(default_factory=Numerical)
    refresh: bool = False
    contracts: int = Field(default=1, ge=1, le=1_000_000)
    multiplier: int = Field(default=100, ge=1, le=10_000)
    entry_premium: float | None = Field(default=None, ge=0)
    position: Literal["long", "short"] = "long"

    @model_validator(mode="after")
    def validate_market_mode(self):
        explicit_vol = (
            self.manual.vol
            if self.manual is not None
            else self.overrides.vol
        )
        if explicit_vol is not None and explicit_vol <= 0.001:
            raise ValueError("American Greeks require volatility greater than 0.001")
        if (
            self.manual is None
            and self.vol_model == "manual"
            and self.overrides.vol is None
        ):
            raise ValueError("manual volatility requires overrides.vol or manual inputs")
        return self


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket: Ticket
    tolerance: float = Field(default=0.02, gt=0, le=10)


AmericanRequest = Ticket
AmericanComparisonRequest = ComparisonRequest
AmericanOptionRequest = Ticket
AnalysisRequest = Ticket
Request = Ticket


def validate_ticket(ticket):
    ticket = Ticket.model_validate(ticket)
    AmericanOption(ticket.strike, ticket.days, ticket.option_type)
    return ticket


validate = validate_ticket
validate_product = validate_ticket


def _inputs(ticket, snap):
    if ticket.manual is not None:
        manual = ticket.manual
        return (
            manual.spot,
            manual.rate,
            manual.vol,
            manual.dividend_yield,
            {
                "spot": {"value": manual.spot, "source": "manual"},
                "rate": {"value": manual.rate, "source": "manual"},
                "dividend_yield": {
                    "value": manual.dividend_yield,
                    "source": "manual",
                },
                "volatility": {"value": manual.vol, "source": "manual"},
            },
            None,
        )

    market = snap if snap is not None else MarketSnapshot(ticket.ticker)
    if market.ticker.upper() != ticket.ticker.upper():
        raise ValueError("The supplied MarketSnapshot belongs to a different ticker")
    overrides = ticket.overrides
    spot, rate, vol, q = single_market_inputs(
        market,
        ticket.days,
        strike=ticket.strike,
        vol_model=ticket.vol_model,
        vol=overrides.vol,
        option_type=ticket.option_type,
        spot=overrides.spot,
        rate=overrides.rate,
        dividend_yield=overrides.dividend_yield,
    )
    return spot, rate, vol, q, public_inputs(market), market


def _price(trade, engine, spot, rate, vol, q, numerical, result=False):
    if engine == "binomial":
        return trade.price_binomial(
            spot, rate, vol, steps=numerical.steps, q=q
        )
    if engine == "pde":
        return trade.price_pde(
            spot,
            rate,
            vol,
            space_steps=numerical.space_steps,
            time_steps=numerical.time_steps,
            q=q,
        )
    return trade.price_lsm(
        spot,
        rate,
        vol,
        paths=numerical.paths,
        seed=numerical.seed,
        steps=numerical.steps,
        q=q,
        return_result=result,
    )


def _finite(value, *, optional=False):
    if value is None and optional:
        return None
    result = float(value)
    if not isfinite(result):
        if optional:
            return None
        raise ValueError("Backend returned a non-finite value.")
    return result


def _greeks(trade, spot, rate, vol, q):
    values = trade.greeks(spot, rate, vol, q=q)
    return {
        key: _finite(value, optional=True)
        for key, value in values.items()
        if key in {"delta", "gamma", "vega", "theta", "rho"}
    }


def _position(ticket, price):
    sign = 1.0 if ticket.position == "long" else -1.0
    scale = ticket.contracts * ticket.multiplier
    entry = price if ticket.entry_premium is None else ticket.entry_premium
    premium = entry * scale
    return {
        "entry_premium": _finite(entry),
        "entry_source": "model" if ticket.entry_premium is None else "user",
        "position_scale": scale,
        "position_sign": sign,
        "position_market_value": sign * price * scale,
        "position_pnl": sign * (price - entry) * scale,
        "premium_paid_or_received": sign * premium,
        "break_even": (
            ticket.strike + entry
            if ticket.option_type == "call"
            else ticket.strike - entry
        ),
    }


def chart_data(ticket, spot, rate, vol, q, price, entry):
    """Build a repriced American spot chart using the CRR source API."""
    ticket = validate_ticket(ticket)
    grid = np.linspace(spot * 0.6, spot * 1.4, 13)
    points = []
    sign = 1.0 if ticket.position == "long" else -1.0
    scale = ticket.contracts * ticket.multiplier
    trade = AmericanOption(ticket.strike, ticket.days, ticket.option_type)
    nearest = int(np.argmin(np.abs(grid - spot)))
    for index, underlying in enumerate(grid):
        value = price if index == nearest else _finite(
            trade.price_binomial(
                float(underlying),
                rate,
                vol,
                steps=ticket.numerical.steps,
                q=q,
            )
        )
        payoff = _finite(trade.payoff(float(underlying)))
        points.append(
            {
                "spot": _finite(underlying),
                "value": value,
                "payoff": payoff,
                "position_value": sign * scale * value,
                "pnl": sign * (value - entry),
                "pnl_position": sign * scale * (value - entry),
            }
        )
    return points


def analyse(ticket, snap=None):
    ticket = validate_ticket(ticket)
    spot, rate, vol, q, sources, market = _inputs(ticket, snap)
    trade = AmericanOption(ticket.strike, ticket.days, ticket.option_type)

    started = perf_counter()
    result = _price(
        trade,
        ticket.engine,
        spot,
        rate,
        vol,
        q,
        ticket.numerical,
        result=True,
    )
    runtime_ms = (perf_counter() - started) * 1000
    standard_error = getattr(result, "standard_error", None)
    price = _finite(result.price if hasattr(result, "price") else result)
    greeks = _greeks(trade, spot, rate, vol, q)
    position = _position(ticket, price)
    entry = position["entry_premium"]
    chart = chart_data(ticket, spot, rate, vol, q, price, entry)
    early_premium = _finite(
        trade.early_exercise_premium(
            spot, rate, vol, steps=min(ticket.numerical.steps, 500), q=q
        )
    )
    if early_premium < -1e-8:
        raise ValueError("Backend returned an invalid early-exercise premium.")

    if ticket.option_type == "call":
        is_itm = spot > ticket.strike
    else:
        is_itm = spot < ticket.strike
    moneyness = (
        "ATM" if abs(spot - ticket.strike) <= 0.01 * ticket.strike
        else "ITM" if is_itm else "OTM"
    )
    timestamps = (
        {key: str(value) for key, value in market.quote_timestamps.items()}
        if market is not None
        else {}
    )
    return {
        "instrument": "american",
        "strike": ticket.strike,
        "days": ticket.days,
        "option_type": ticket.option_type,
        "engine": ticket.engine,
        "model": "manual" if ticket.manual else ticket.vol_model,
        "inputs": {
            "spot": _finite(spot),
            "rate": _finite(rate),
            "vol": _finite(vol),
            "dividend_yield": _finite(q),
        },
        "price": price,
        "standard_error": _finite(standard_error, optional=True),
        "ci95": (
            [
                _finite(price - 1.96 * standard_error),
                _finite(price + 1.96 * standard_error),
            ]
            if standard_error is not None
            else None
        ),
        "greeks": greeks,
        "intrinsic": _finite(trade.payoff(spot)),
        "time_value": _finite(price - trade.payoff(spot)),
        "early_exercise_premium": early_premium,
        "moneyness": moneyness,
        "position": position,
        "chart": chart,
        "curve": {"0.0": chart},
        "chart_methodology": (
            "Selected engine at the current time"
            if ticket.engine == "binomial"
            else "CRR repricing at the current time"
        ),
        "runtime_ms": _finite(runtime_ms),
        "sources": sources,
        "as_of": str(market.as_of) if market is not None else None,
        "quote_timestamps": timestamps,
    }


def comparison(request, snap=None):
    request = ComparisonRequest.model_validate(request)
    ticket = validate_ticket(request.ticket)
    spot, rate, vol, q, _, market = _inputs(ticket, snap)
    trade = AmericanOption(ticket.strike, ticket.days, ticket.option_type)
    rows = []
    references = {}

    def run(name, engine):
        started = perf_counter()
        try:
            numerical = ticket.numerical
            result = _price(
                trade, engine, spot, rate, vol, q, numerical, result=True
            )
            value = _finite(
                result.price if hasattr(result, "price") else result
            )
            se = getattr(result, "standard_error", None)
            rows.append(
                {
                    "name": name,
                    "engine": engine,
                    "price": value,
                    "standard_error": _finite(se, optional=True),
                    "runtime_ms": _finite(
                        (perf_counter() - started) * 1000
                    ),
                    "status": "ok",
                    "error": None,
                    "difference": None,
                }
            )
            return value
        except Exception as exc:
            rows.append(
                {
                    "name": name,
                    "engine": engine,
                    "price": None,
                    "standard_error": None,
                    "runtime_ms": _finite(
                        (perf_counter() - started) * 1000
                    ),
                    "status": "failed",
                    "error": str(exc),
                    "difference": None,
                }
            )
            return None

    references["pde"] = run("PDE", "pde")
    run("Binomial", "binomial")
    run("LSM Monte Carlo", "lsm")
    for row in rows:
        if row["price"] is None or references["pde"] is None:
            continue
        row["difference"] = row["price"] - references["pde"]
        if abs(row["difference"]) > request.tolerance:
            row["status"] = "review"
    return {
        "tolerance": request.tolerance,
        "rows": rows,
        "references": references,
        "snapshot": (
            {
                "ticker": market.ticker,
                "as_of": str(market.as_of),
            }
            if market is not None
            else None
        ),
    }


compare = comparison

