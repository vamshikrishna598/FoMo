"""Digital-option API adapter. Pricing is delegated to derivpricing."""

from math import isfinite
from time import perf_counter
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from derivpricing.instruments.equity.digital import DigitalOption
from derivpricing.instruments.equity.market_adapter import single_market_inputs
from derivpricing.marketdata.snapshot import MarketSnapshot

from .european import Manual, Overrides, public_inputs


class Numerical(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    paths: int = Field(default=100_000, ge=2, le=2_000_000)
    seed: int = Field(default=42, ge=0, le=2**32 - 1)


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    ticker: str = Field(pattern=r"^[A-Z][A-Z0-9.\-]{0,11}$")
    instrument: Literal["digital"] = "digital"
    strike: float = Field(gt=0)
    days: int = Field(gt=0, le=3650)
    option_type: Literal["call", "put"]
    payout_type: Literal["cash", "asset"] = "cash"
    payout: float = Field(default=1.0, gt=0)
    width: float = Field(default=1.0, gt=0)
    engine: Literal["bsm", "mc", "spread"] = "bsm"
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
    def validate_product(self):
        if self.engine == "spread" and self.width >= 2 * self.strike:
            raise ValueError("spread width must be less than twice the strike")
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


DigitalRequest = Ticket
DigitalComparisonRequest = ComparisonRequest
DigitalOptionRequest = Ticket
AnalysisRequest = Ticket
Request = Ticket


def validate_ticket(ticket):
    ticket = Ticket.model_validate(ticket)
    DigitalOption(
        ticket.strike,
        ticket.days,
        ticket.option_type,
        ticket.payout_type,
        ticket.payout,
    )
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


def _finite(value, *, optional=False):
    if value is None and optional:
        return None
    result = float(value)
    if not isfinite(result):
        if optional:
            return None
        raise ValueError("Backend returned a non-finite value.")
    return result


def _price(trade, engine, spot, rate, vol, q, ticket):
    if engine == "bsm":
        return trade.price_bsm(spot, rate, vol, q)
    if engine == "mc":
        return trade.price_mc(
            spot,
            rate,
            vol,
            paths=ticket.numerical.paths,
            seed=ticket.numerical.seed,
            q=q,
        )
    return trade.price_spread(spot, rate, vol, ticket.width, q)


def _scalar(result):
    return _finite(result.price if hasattr(result, "price") else result)


def _position(ticket, price):
    sign = 1.0 if ticket.position == "long" else -1.0
    scale = ticket.contracts * ticket.multiplier
    entry = price if ticket.entry_premium is None else ticket.entry_premium
    maximum_profit = None
    maximum_loss = None
    if ticket.payout_type == "cash":
        net_payout = (ticket.payout - entry) * scale
        maximum_profit = net_payout if sign > 0 else entry * scale
        maximum_loss = entry * scale if sign > 0 else net_payout
    elif sign > 0:
        maximum_loss = entry * scale
    return {
        "entry_premium": _finite(entry),
        "entry_source": "model" if ticket.entry_premium is None else "user",
        "position_scale": scale,
        "position_sign": sign,
        "position_market_value": sign * price * scale,
        "position_pnl": sign * (price - entry) * scale,
        "premium_paid_or_received": sign * entry * scale,
        "maximum_profit": maximum_profit,
        "maximum_loss": maximum_loss,
    }


def chart_data(ticket, spot, rate, vol, q, price, entry):
    ticket = validate_ticket(ticket)
    trade = DigitalOption(
        ticket.strike,
        ticket.days,
        ticket.option_type,
        ticket.payout_type,
        ticket.payout,
    )
    grid = np.linspace(spot * 0.6, spot * 1.4, 21)
    points = []
    sign = 1.0 if ticket.position == "long" else -1.0
    scale = ticket.contracts * ticket.multiplier
    nearest = int(np.argmin(np.abs(grid - spot)))
    for index, underlying in enumerate(grid):
        value = price if index == nearest else _finite(
            _scalar(
                _price(
                    trade,
                    ticket.engine,
                    float(underlying),
                    rate,
                    vol,
                    q,
                    ticket,
                )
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
    trade = DigitalOption(
        ticket.strike,
        ticket.days,
        ticket.option_type,
        ticket.payout_type,
        ticket.payout,
    )
    started = perf_counter()
    result = _price(trade, ticket.engine, spot, rate, vol, q, ticket)
    runtime_ms = (perf_counter() - started) * 1000
    standard_error = getattr(result, "standard_error", None)
    price = _finite(result.price if hasattr(result, "price") else result)
    greeks = {
        key: _finite(value, optional=True)
        for key, value in trade.greeks(spot, rate, vol, q).items()
    }
    position = _position(ticket, price)
    chart = chart_data(
        ticket, spot, rate, vol, q, price, position["entry_premium"]
    )
    triggered = bool(trade.payoff(spot))
    timestamps = (
        {key: str(value) for key, value in market.quote_timestamps.items()}
        if market is not None
        else {}
    )
    return {
        "instrument": "digital",
        "strike": ticket.strike,
        "days": ticket.days,
        "option_type": ticket.option_type,
        "payout_type": ticket.payout_type,
        "payout": ticket.payout,
        "spread_width": ticket.width,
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
        "triggered_at_spot": triggered,
        "position": position,
        "chart": chart,
        "curve": {"0.0": chart},
        "chart_methodology": "Selected digital pricing engine at each spot",
        "runtime_ms": _finite(runtime_ms),
        "sources": sources,
        "as_of": str(market.as_of) if market is not None else None,
        "quote_timestamps": timestamps,
    }


def comparison(request, snap=None):
    request = ComparisonRequest.model_validate(request)
    ticket = validate_ticket(request.ticket)
    spot, rate, vol, q, _, market = _inputs(ticket, snap)
    trade = DigitalOption(
        ticket.strike,
        ticket.days,
        ticket.option_type,
        ticket.payout_type,
        ticket.payout,
    )
    rows = []
    references = {}

    def run(name, engine):
        started = perf_counter()
        try:
            result = _price(trade, engine, spot, rate, vol, q, ticket)
            price = _finite(
                result.price if hasattr(result, "price") else result
            )
            se = getattr(result, "standard_error", None)
            rows.append(
                {
                    "name": name,
                    "engine": engine,
                    "price": price,
                    "standard_error": _finite(se, optional=True),
                    "runtime_ms": _finite(
                        (perf_counter() - started) * 1000
                    ),
                    "status": "ok",
                    "error": None,
                    "difference": None,
                }
            )
            return price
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

    references["bsm"] = run("BSM", "bsm")
    run("Monte Carlo", "mc")
    run("Vanilla Spread", "spread")
    for row in rows:
        if row["price"] is None or references["bsm"] is None:
            continue
        row["difference"] = row["price"] - references["bsm"]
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

