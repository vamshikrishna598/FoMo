"""Lookback-option API adapter. Financial analytics stay in derivpricing."""

from datetime import datetime, timezone
from math import exp, isfinite
from time import monotonic, perf_counter
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from derivpricing.instruments.equity.lookback import LookbackOption
from derivpricing.instruments.equity.market_adapter import single_market_inputs
from derivpricing.marketdata.snapshot import MarketSnapshot


class Manual(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    spot: float = Field(gt=0)
    rate: float = Field(ge=-0.5, le=0.5)
    dividend_yield: float = Field(ge=-0.5, le=1)
    vol: float = Field(gt=0.001, le=3)


class Overrides(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    spot: float | None = Field(default=None, gt=0)
    rate: float | None = Field(default=None, ge=-0.5, le=0.5)
    dividend_yield: float | None = Field(default=None, ge=-0.5, le=1)
    vol: float | None = Field(default=None, gt=0.001, le=3)


class Numerical(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    paths: int = Field(default=100_000, ge=100, le=2_000_000)
    steps: int = Field(default=30, ge=1, le=20_000)
    seed: int = Field(default=42, ge=0, le=2**32 - 1)
    analytics_paths: int = Field(default=10_000, ge=100, le=100_000)


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    ticker: str = Field(pattern=r"^[A-Z][A-Z0-9.\-]{0,11}$")
    instrument: Literal["lookback"] = "lookback"
    strike: float | None = Field(default=None, gt=0)
    days: int = Field(gt=0, le=3650)
    option_type: Literal["call", "put"]
    historical_extreme: float | None = Field(default=None, gt=0)
    engine: Literal["analytic", "mc"] = "analytic"
    vol_model: Literal["market_iv", "linear", "svi", "manual"] = "svi"
    monitoring: Literal["continuous", "discrete"] = "continuous"
    bridge: bool | None = None
    manual: Manual | None = None
    overrides: Overrides = Field(default_factory=Overrides)
    numerical: Numerical = Field(default_factory=Numerical)
    refresh: bool = False

    @property
    def strike_style(self):
        return "floating" if self.strike is None else "fixed"


LookbackTicket = Ticket
_cache = {}


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket: Ticket
    tolerance: float = Field(default=0.02, gt=0, le=10)


def snapshot(symbol, refresh):
    old = _cache.get(symbol)
    if refresh or old is None or monotonic() - old[0] >= 300:
        snap = MarketSnapshot(symbol)
        if len(_cache) >= 5:
            del _cache[next(iter(_cache))]
        _cache[symbol] = (
            monotonic(),
            snap,
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
    return _cache[symbol][1:]


def number(value):
    result = float(value)
    if not isfinite(result):
        raise ValueError("Backend returned a non-finite value.")
    return result


def _public_inputs(snap):
    getter = getattr(snap, "get_resolved_market_inputs", None)
    resolved = getter() if getter is not None else getattr(
        snap, "resolved_market_inputs", {}
    )
    result = {}
    for name, item in resolved.items():
        if not isinstance(item, dict) or "value" not in item:
            continue
        value = item["value"]
        if isinstance(value, (int, float, np.integer, np.floating)):
            result[name] = {
                "value": float(value),
                "source": item.get("source", "unknown"),
            }
    return result


def _resolve_inputs(ticket, snap=None):
    if ticket.manual is not None:
        manual = ticket.manual
        return (
            None,
            None,
            None,
            manual.spot,
            manual.rate,
            manual.dividend_yield,
            manual.vol,
            {
                "spot": {"value": manual.spot, "source": "manual"},
                "rate": {"value": manual.rate, "source": "manual"},
                "dividend_yield": {
                    "value": manual.dividend_yield,
                    "source": "manual",
                },
                "volatility": {"value": manual.vol, "source": "manual"},
            },
        )

    if snap is None:
        snap, fetched = snapshot(ticket.ticker, ticket.refresh)
    else:
        fetched = None
    overrides = ticket.overrides
    spot, rate, vol, q = single_market_inputs(
        snap,
        ticket.days,
        strike=ticket.strike,
        vol_model=ticket.vol_model,
        vol=overrides.vol,
        option_type=ticket.option_type,
        spot=overrides.spot,
        rate=overrides.rate,
        dividend_yield=overrides.dividend_yield,
    )
    return (
        snap,
        fetched,
        str(getattr(snap, "as_of", "") or "") or None,
        spot,
        rate,
        q,
        vol,
        _public_inputs(snap),
    )


def _uses_bridge(ticket):
    if ticket.bridge is not None:
        return ticket.bridge
    return ticket.monitoring == "continuous"


def _trade(ticket):
    return LookbackOption(
        ticket.strike,
        ticket.days,
        ticket.option_type,
        ticket.historical_extreme,
    )


def _price_result(ticket, trade, spot, rate, q, vol):
    if ticket.engine == "analytic":
        return trade.price_analytic(spot, rate, vol, q)
    if ticket.engine == "mc":
        numerical = ticket.numerical
        return trade.price_mc(
            spot,
            rate,
            vol,
            numerical.paths,
            numerical.seed,
            numerical.steps,
            q,
            _uses_bridge(ticket),
        )
    raise ValueError(f"Unsupported lookback engine: {ticket.engine}")


def _result_summary(result):
    if not hasattr(result, "price"):
        return {
            "price": number(result),
            "standard_error": None,
            "ci95": None,
            "paths": None,
        }
    price = number(result.price)
    standard_error = number(result.standard_error)
    return {
        "price": price,
        "standard_error": standard_error,
        "ci95": [
            price - 1.96 * standard_error,
            price + 1.96 * standard_error,
        ],
        "paths": int(result.paths),
    }


def _bridge_analytics(ticket, trade, spot, rate, q, vol):
    paths = min(ticket.numerical.analytics_paths, ticket.numerical.paths)
    continuous = _result_summary(
        trade.price_mc(
            spot,
            rate,
            vol,
            paths,
            ticket.numerical.seed,
            ticket.numerical.steps,
            q,
            True,
        )
    )
    discrete = _result_summary(
        trade.price_mc(
            spot,
            rate,
            vol,
            paths,
            ticket.numerical.seed,
            ticket.numerical.steps,
            q,
            False,
        )
    )
    analytic = number(trade.price_analytic(spot, rate, vol, q))
    return {
        "analytic_continuous": analytic,
        "brownian_bridge": continuous,
        "discrete_observation": discrete,
        "continuous_mc_minus_analytic": continuous["price"] - analytic,
        "discrete_minus_bridge": discrete["price"] - continuous["price"],
        "paths": paths,
        "steps": ticket.numerical.steps,
        "seed": ticket.numerical.seed,
        "selected_monitoring": (
            "continuous" if _uses_bridge(ticket) else "discrete"
        ),
        "note": (
            "Discrete observation samples only the grid extrema. Brownian "
            "bridge samples each intra-step GBM extreme."
        ),
    }


def _observed_extreme(trade, underlying):
    if trade.historical_extreme is None:
        raise ValueError("A historical extreme is required for chart valuation.")
    return (max if trade.uses_high else min)(
        float(underlying), trade.historical_extreme
    )


def _chart(ticket, trade, spot, rate, q, vol):
    anchors = [spot, ticket.historical_extreme]
    if ticket.strike is not None:
        anchors.append(ticket.strike)
    low = max(min(float(value) for value in anchors if value is not None) * 0.55, 0.01)
    high = max(float(value) for value in anchors if value is not None) * 1.45
    grid = np.linspace(low, high, 121)
    curves = {}
    for fraction in (0.0, 0.5, 1.0):
        remaining_days = max(0, int(round(ticket.days * (1 - fraction))))
        horizon_trade = LookbackOption(
            ticket.strike,
            remaining_days,
            ticket.option_type,
            ticket.historical_extreme,
        )
        rows = []
        for underlying in grid:
            underlying = float(underlying)
            observed = _observed_extreme(horizon_trade, underlying)
            rows.append(
                {
                    "spot": underlying,
                    "value": number(
                        horizon_trade.price_analytic(
                            underlying, rate, vol, q
                        )
                    ),
                    "expiry_payoff": number(
                        horizon_trade.payoff(underlying, observed)
                    ),
                    "remaining_days": remaining_days,
                    "historical_extreme": observed,
                }
            )
        curves[str(fraction)] = rows
    return curves


def _history(ticket):
    if ticket.historical_extreme is None:
        return {
            "status": "unknown",
            "available": False,
            "source": "absent",
            "historical_extreme": None,
            "extreme_kind": "high" if (
                LookbackOption(
                    ticket.strike, ticket.days, ticket.option_type
                ).uses_high
            ) else "low",
        }
    return {
        "status": "known",
        "available": True,
        "source": "user",
        "historical_extreme": ticket.historical_extreme,
        "extreme_kind": "high" if _trade(ticket).uses_high else "low",
    }


def analyse(ticket, snap=None):
    if ticket.engine != "mc" and ticket.monitoring == "discrete":
        raise ValueError("Discrete monitoring requires the Monte Carlo engine.")
    snap, fetched, as_of, spot, rate, q, vol, sources = _resolve_inputs(
        ticket, snap
    )
    history = _history(ticket)

    if history["available"]:
        trade = _trade(ticket)
        started = perf_counter()
        result = _result_summary(
            _price_result(ticket, trade, spot, rate, q, vol)
        )
        greeks = {
            key: number(value)
            for key, value in trade.greeks(spot, rate, vol, q).items()
        }
        curve = _chart(ticket, trade, spot, rate, q, vol)
        bridge = _bridge_analytics(ticket, trade, spot, rate, q, vol)
        price = result["price"]
        runtime_ms = (perf_counter() - started) * 1000
    else:
        result = {
            "price": None,
            "standard_error": None,
            "ci95": None,
            "paths": None,
        }
        price = None
        greeks = None
        curve = {}
        bridge = None
        runtime_ms = 0.0

    quote_timestamps = (
        {
            name: str(value)
            for name, value in snap.quote_timestamps.items()
        }
        if snap is not None
        else {}
    )
    return {
        "instrument": "lookback",
        "ticker": ticket.ticker,
        "strike": ticket.strike,
        "strike_style": ticket.strike_style,
        "option_type": ticket.option_type,
        "days": ticket.days,
        "inputs": {
            "spot": spot,
            "rate": rate,
            "dividend_yield": q,
            "vol": vol,
        },
        "price": price,
        "pricing_status": (
            "ok" if history["available"] else "unknown_history"
        ),
        "standard_error": result["standard_error"],
        "ci95": result["ci95"],
        "greeks": greeks,
        "greek_method": "Finite-difference continuous-monitoring risk",
        "history": history,
        "engine": ticket.engine,
        "model": "manual" if ticket.manual is not None else ticket.vol_model,
        "monitoring": (
            "continuous"
            if ticket.engine != "mc" or _uses_bridge(ticket)
            else "discrete"
        ),
        "bridge": _uses_bridge(ticket),
        "bridge_analytics": bridge,
        "curve": curve,
        "chart": {
            "status": "ok" if curve else "unavailable",
            "methodology": "Continuous analytic reference",
            "curves": curve,
            "reason": (
                None
                if curve
                else "Historical path extreme was not supplied."
            ),
        },
        "validation": {
            "valid": True,
            "history_status": history["status"],
            "pricing_available": history["available"],
            "engine_supported": True,
            "strike_style": ticket.strike_style,
            "extreme_kind": history["extreme_kind"],
            "continuous_engine": ticket.engine == "analytic",
            "warnings": (
                [
                    "Price, Greeks, charts and bridge analytics are "
                    "unavailable because the historical path extreme was "
                    "not supplied."
                ]
                if not history["available"]
                else []
            ),
        },
        "runtime_ms": runtime_ms,
        "loaded": fetched,
        "as_of": as_of,
        "sources": sources,
        "quote_timestamps": quote_timestamps,
        "discount_factor": exp(-rate * ticket.days / 365),
    }


analyze = analyse


def comparison(request, snap=None):
    request = ComparisonRequest.model_validate(request)
    ticket = request.ticket
    snap, _, _, spot, rate, q, vol, _ = _resolve_inputs(ticket, snap)
    trade = _trade(ticket)
    if ticket.historical_extreme is None:
        raise ValueError("Historical extreme is required for lookback comparison.")
    analytics = _bridge_analytics(ticket, trade, spot, rate, q, vol)
    reference = analytics["analytic_continuous"]
    rows = [
        {
            "name": name,
            "engine": "analytic" if name == "Analytic Continuous" else "mc",
            "price": number(value),
            "difference": number(value - reference),
            "standard_error": se,
            "runtime_ms": 0.0,
            "status": "review"
            if abs(value - reference) > request.tolerance
            else "ok",
            "error": None,
        }
        for name, value, se in (
            ("Analytic Continuous", reference, None),
            (
                "MC Brownian Bridge",
                analytics["brownian_bridge"]["price"],
                analytics["brownian_bridge"]["standard_error"],
            ),
            (
                "MC Discrete",
                analytics["discrete_observation"]["price"],
                analytics["discrete_observation"]["standard_error"],
            ),
        )
    ]
    return {
        "tolerance": request.tolerance,
        "rows": rows,
        "references": {"analytic": reference},
        "analytics": analytics,
    }


compare = comparison
