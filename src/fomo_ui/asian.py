"""Asian-option API adapter. Pricing is delegated to derivpricing."""

from math import isfinite
from time import perf_counter
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from derivpricing.instruments.equity.asian import AsianOption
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
    instrument: Literal["asian"] = "asian"
    strike: float = Field(gt=0)
    days: int = Field(gt=0, le=3650)
    option_type: Literal["call", "put"]
    average: Literal["arithmetic", "geometric"] = "arithmetic"
    fixing_days: tuple[int, ...] | None = None
    past_fixings: tuple[float, ...] = ()
    engine: Literal["auto", "analytic", "geometric", "mc"] = "auto"
    control: bool | None = None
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
        explicit_vol = (
            self.manual.vol
            if self.manual is not None
            else self.overrides.vol
        )
        if explicit_vol is not None and explicit_vol <= 0.001:
            raise ValueError("Asian Greeks require volatility greater than 0.001")
        if (
            self.manual is None
            and self.vol_model == "manual"
            and self.overrides.vol is None
        ):
            raise ValueError("manual volatility requires overrides.vol or manual inputs")
        if self.average == "arithmetic" and self.engine in {
            "analytic",
            "geometric",
        }:
            raise ValueError("arithmetic-average options require Monte Carlo pricing")
        if self.fixing_days is not None:
            days = self.fixing_days
            if any(day <= 0 or day > self.days for day in days):
                raise ValueError("future fixing days must be within (0, days]")
            if any(left >= right for left, right in zip(days, days[1:])):
                raise ValueError("future fixing days must increase strictly")
        if any(not isfinite(value) or value <= 0 for value in self.past_fixings):
            raise ValueError("past fixings must be finite and positive")
        if not self.past_fixings and self.fixing_days == ():
            raise ValueError("at least one fixing observation is required")
        if self.control and self.average == "geometric":
            raise ValueError("geometric options do not use a control variate")
        return self


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket: Ticket
    tolerance: float = Field(default=0.02, gt=0, le=10)


AsianRequest = Ticket
AsianComparisonRequest = ComparisonRequest
AsianOptionRequest = Ticket
AnalysisRequest = Ticket
Request = Ticket


def validate_ticket(ticket):
    ticket = Ticket.model_validate(ticket)
    AsianOption(
        ticket.strike,
        ticket.days,
        ticket.option_type,
        ticket.average,
        ticket.fixing_days,
        ticket.past_fixings,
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


def _resolved_engine(ticket):
    if ticket.engine != "auto":
        return ticket.engine
    return "analytic" if ticket.average == "geometric" else "mc"


def _price(trade, ticket, spot, rate, vol, q, *, control=None, engine=None):
    selected = _resolved_engine(ticket) if engine is None else engine
    if selected in {"analytic", "geometric"}:
        return trade.price_geometric(spot, rate, vol, q)
    return trade.price_mc(
        spot,
        rate,
        vol,
        paths=ticket.numerical.paths,
        seed=ticket.numerical.seed,
        q=q,
        control=ticket.control if control is None else control,
    )


def _scalar(result):
    return _finite(result.price if hasattr(result, "price") else result)


def _position(ticket, price):
    sign = 1.0 if ticket.position == "long" else -1.0
    scale = ticket.contracts * ticket.multiplier
    entry = price if ticket.entry_premium is None else ticket.entry_premium
    return {
        "entry_premium": _finite(entry),
        "entry_source": "model" if ticket.entry_premium is None else "user",
        "position_scale": scale,
        "position_sign": sign,
        "position_market_value": sign * price * scale,
        "position_pnl": sign * (price - entry) * scale,
        "premium_paid_or_received": sign * entry * scale,
        "break_even": (
            ticket.strike + entry
            if ticket.option_type == "call"
            else ticket.strike - entry
        ),
    }


def chart_data(ticket, spot, rate, vol, q, price, entry):
    ticket = validate_ticket(ticket)
    trade = AsianOption(
        ticket.strike,
        ticket.days,
        ticket.option_type,
        ticket.average,
        ticket.fixing_days,
        ticket.past_fixings,
    )
    grid = np.linspace(spot * 0.6, spot * 1.4, 9)
    points = []
    sign = 1.0 if ticket.position == "long" else -1.0
    scale = ticket.contracts * ticket.multiplier
    nearest = int(np.argmin(np.abs(grid - spot)))
    for index, underlying in enumerate(grid):
        value = price if index == nearest else _scalar(
            _price(trade, ticket, float(underlying), rate, vol, q)
        )
        hypothetical_payoff = _finite(trade.payoff(float(underlying)))
        points.append(
            {
                "spot": _finite(underlying),
                "value": value,
                "payoff_at_hypothetical_average": hypothetical_payoff,
                "position_value": sign * scale * value,
                "pnl": sign * (value - entry),
                "pnl_position": sign * scale * (value - entry),
            }
        )
    return points


def analyse(ticket, snap=None):
    ticket = validate_ticket(ticket)
    spot, rate, vol, q, sources, market = _inputs(ticket, snap)
    trade = AsianOption(
        ticket.strike,
        ticket.days,
        ticket.option_type,
        ticket.average,
        ticket.fixing_days,
        ticket.past_fixings,
    )
    started = perf_counter()
    result = _price(trade, ticket, spot, rate, vol, q)
    runtime_ms = (perf_counter() - started) * 1000
    standard_error = getattr(result, "standard_error", None)
    price = _scalar(result)
    greek_result = trade.greeks(
        spot,
        rate,
        vol,
        q=q,
        paths=ticket.numerical.paths,
        seed=ticket.numerical.seed,
    )
    greeks = {
        key: _finite(value, optional=True)
        for key, value in greek_result.items()
    }
    position = _position(ticket, price)
    chart = chart_data(
        ticket, spot, rate, vol, q, price, position["entry_premium"]
    )
    timestamps = (
        {key: str(value) for key, value in market.quote_timestamps.items()}
        if market is not None
        else {}
    )
    effective_engine = _resolved_engine(ticket)
    return {
        "instrument": "asian",
        "strike": ticket.strike,
        "days": ticket.days,
        "option_type": ticket.option_type,
        "average": ticket.average,
        "fixing_days": list(trade.fixing_days),
        "past_fixings": list(trade.past_fixings),
        "engine": effective_engine,
        "requested_engine": ticket.engine,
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
        "position": position,
        "chart": chart,
        "curve": {"0.0": chart},
        "chart_methodology": (
            "Selected Asian pricer at each current spot"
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
    trade = AsianOption(
        ticket.strike,
        ticket.days,
        ticket.option_type,
        ticket.average,
        ticket.fixing_days,
        ticket.past_fixings,
    )
    rows = []
    references = {}

    def run(name, engine, *, control=None):
        started = perf_counter()
        try:
            result = _price(
                trade,
                ticket,
                spot,
                rate,
                vol,
                q,
                control=control,
                engine=engine,
            )
            price = _scalar(result)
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

    references["analytic"] = run(
        "Geometric Analytic", "geometric"
    )
    if ticket.average == "geometric":
        run("Geometric Monte Carlo", "mc", control=False)
        reference = references["analytic"]
    else:
        reference = run("Arithmetic MC Control", "mc", control=True)
        run("Arithmetic MC Independent", "mc", control=False)
        references["mc"] = reference
    for row in rows:
        if row["price"] is None or reference is None:
            continue
        row["difference"] = row["price"] - reference
        if (
            row["name"] != "Geometric Analytic"
            and abs(row["difference"]) > request.tolerance
        ):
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

