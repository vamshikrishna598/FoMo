"""Barrier-option API adapter. Financial analytics stay in derivpricing."""

from datetime import datetime, timezone
from math import exp, isfinite
from time import monotonic, perf_counter
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from derivpricing.instruments.equity.barrier import BarrierOption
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
    space_steps: int = Field(default=600, ge=4, le=5_000)
    time_steps: int = Field(default=400, ge=4, le=5_000)


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    ticker: str = Field(pattern=r"^[A-Z][A-Z0-9.\-]{0,11}$")
    instrument: Literal["barrier"] = "barrier"
    strike: float = Field(gt=0)
    days: int = Field(gt=0, le=3650)
    option_type: Literal["call", "put"]
    barrier: float = Field(gt=0)
    barrier_type: Literal["down_out", "down_in", "up_out", "up_in"] = "down_out"
    already_hit: bool | None = None
    engine: Literal["analytic", "mc", "pde"] = "analytic"
    vol_model: Literal["market_iv", "linear", "svi", "manual"] = "svi"
    monitoring: Literal["continuous", "discrete"] = "continuous"
    bridge: bool | None = None
    manual: Manual | None = None
    overrides: Overrides = Field(default_factory=Overrides)
    numerical: Numerical = Field(default_factory=Numerical)
    refresh: bool = False


BarrierTicket = Ticket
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
    effective_model = "manual" if ticket.vol_model == "manual" else ticket.vol_model
    overrides = ticket.overrides
    spot, rate, vol, q = single_market_inputs(
        snap,
        ticket.days,
        strike=ticket.strike,
        vol_model=effective_model,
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


def _trade(ticket, already_hit):
    return BarrierOption(
        ticket.strike,
        ticket.days,
        ticket.option_type,
        ticket.barrier,
        ticket.barrier_type,
        already_hit,
    )


def _uses_bridge(ticket):
    if ticket.bridge is not None:
        return ticket.bridge
    return ticket.monitoring == "continuous"


def _price_result(ticket, trade, spot, rate, q, vol):
    numerical = ticket.numerical
    if ticket.engine == "analytic":
        return trade.price_analytic(spot, rate, vol, q)
    if ticket.engine == "pde":
        return trade.price_pde(
            spot,
            rate,
            vol,
            numerical.space_steps,
            numerical.time_steps,
            q,
        )
    if ticket.engine == "mc":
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
    raise ValueError(f"Unsupported barrier engine: {ticket.engine}")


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
            "Discrete observation samples only the grid dates. Brownian bridge "
            "integrates intra-step barrier touching under the GBM model."
        ),
    }


def _chart(ticket, trade, spot, rate, q, vol):
    anchors = (spot, ticket.strike, ticket.barrier)
    low = max(min(anchors) * 0.55, 0.01)
    high = max(anchors) * 1.45
    grid = np.linspace(low, high, 121)
    curves = {}
    for fraction in (0.0, 0.5, 1.0):
        remaining_days = max(0, int(round(ticket.days * (1 - fraction))))
        horizon_trade = BarrierOption(
            ticket.strike,
            remaining_days,
            ticket.option_type,
            ticket.barrier,
            ticket.barrier_type,
            trade.already_hit,
        )
        rows = []
        for underlying in grid:
            underlying = float(underlying)
            value = number(
                horizon_trade.price_analytic(
                    underlying, rate, vol, q
                )
            )
            payoff = number(
                horizon_trade.payoff(underlying, horizon_trade.already_hit)
            )
            rows.append(
                {
                    "spot": underlying,
                    "value": value,
                    "expiry_payoff": payoff,
                    "remaining_days": remaining_days,
                    "touch_at_observation": bool(
                        horizon_trade._hit(underlying)
                    ),
                }
            )
        curves[str(fraction)] = rows
    return curves


def _history(ticket, spot):
    probe = _trade(ticket, False)
    current_observation_hits = bool(probe._hit(spot))
    if ticket.already_hit is not None:
        return {
            "status": "known",
            "available": True,
            "source": "user",
            "already_hit": bool(ticket.already_hit),
            "current_observation_hits": current_observation_hits,
            "state": (
                bool(ticket.already_hit) or current_observation_hits
            ),
        }
    if current_observation_hits:
        return {
            "status": "known_from_current_observation",
            "available": True,
            "source": "current_observation",
            "already_hit": None,
            "current_observation_hits": True,
            "state": True,
        }
    return {
        "status": "unknown",
        "available": False,
        "source": "absent",
        "already_hit": None,
        "current_observation_hits": False,
        "state": None,
    }


def _known_state(history):
    if history["status"] == "known":
        return history["state"]
    if history["status"] == "known_from_current_observation":
        return True
    return None


def _scenario(ticket, spot, rate, q, vol, state):
    trade = _trade(ticket, state)
    started = perf_counter()
    result = _result_summary(_price_result(ticket, trade, spot, rate, q, vol))
    runtime_ms = (perf_counter() - started) * 1000
    greeks = {
        key: number(value)
        for key, value in trade.greeks(spot, rate, vol, q).items()
    }
    return {
        "result": result,
        "greeks": greeks,
        "curve": _chart(ticket, trade, spot, rate, q, vol),
        "bridge_analytics": _bridge_analytics(
            ticket, trade, spot, rate, q, vol
        ),
        "runtime_ms": runtime_ms,
    }


def analyse(ticket, snap=None):
    if ticket.engine != "mc" and ticket.monitoring == "discrete":
        raise ValueError("Discrete monitoring requires the Monte Carlo engine.")
    snap, fetched, as_of, spot, rate, q, vol, sources = _resolve_inputs(
        ticket, snap
    )
    history = _history(ticket, spot)
    state = _known_state(history)

    if state is None:
        scenarios = {
            "not_touched": _scenario(
                ticket, spot, rate, q, vol, False
            ),
            "touched": _scenario(ticket, spot, rate, q, vol, True),
        }
        price = None
        result = {
            "price": None,
            "standard_error": None,
            "ci95": None,
            "paths": None,
        }
        greeks = None
        curve = {}
        bridge = None
        runtime_ms = sum(
            scenario["runtime_ms"] for scenario in scenarios.values()
        )
    else:
        scenarios = {}
        scenario = _scenario(ticket, spot, rate, q, vol, state)
        result = scenario["result"]
        price = result["price"]
        greeks = scenario["greeks"]
        curve = scenario["curve"]
        bridge = scenario["bridge_analytics"]
        runtime_ms = scenario["runtime_ms"]

    quote_timestamps = (
        {
            name: str(value)
            for name, value in snap.quote_timestamps.items()
        }
        if snap is not None
        else {}
    )
    return {
        "instrument": "barrier",
        "ticker": ticket.ticker,
        "strike": ticket.strike,
        "barrier": ticket.barrier,
        "barrier_type": ticket.barrier_type,
        "option_type": ticket.option_type,
        "days": ticket.days,
        "inputs": {
            "spot": spot,
            "rate": rate,
            "dividend_yield": q,
            "vol": vol,
        },
        "price": price,
        "pricing_status": "ok" if state is not None else "unknown_history",
        "standard_error": result["standard_error"],
        "ci95": result["ci95"],
        "greeks": greeks,
        "greek_method": "Finite-difference continuous-monitoring risk",
        "history": history,
        "scenarios": scenarios,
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
            "status": "ok" if curve else "scenario_required",
            "methodology": "Continuous analytic reference",
            "curves": curve,
            "scenario_curves": {
                name: scenario["curve"]
                for name, scenario in scenarios.items()
            },
        },
        "validation": {
            "valid": True,
            "history_status": history["status"],
            "pricing_available": state is not None,
            "engine_supported": True,
            "spot_barrier_relation": (
                "alive"
                if not history["current_observation_hits"]
                else "triggered"
            ),
            "continuous_engine": ticket.engine in {"analytic", "pde"},
            "warnings": (
                [
                    "Price and Greeks are unavailable because prior barrier "
                    "touch history was not supplied."
                ]
                if state is None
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
    state = _known_state(_history(ticket, spot))
    if state is None:
        state = False
    trade = _trade(ticket, state)
    analytics = _bridge_analytics(ticket, trade, spot, rate, q, vol)
    pde = ticket.model_copy(
        update={"engine": "pde", "monitoring": "continuous"}
    )
    rows = []
    for name, engine, value in (
        ("Analytic Continuous", "analytic", analytics["analytic_continuous"]),
        ("PDE Continuous", "pde", _price_result(pde, trade, spot, rate, q, vol)),
        ("MC Brownian Bridge", "mc", analytics["brownian_bridge"]["price"]),
        ("MC Discrete", "mc", analytics["discrete_observation"]["price"]),
    ):
        difference = value - analytics["analytic_continuous"]
        rows.append(
            {
                "name": name,
                "engine": engine,
                "price": number(value),
                "difference": number(difference),
                "standard_error": (
                    analytics["brownian_bridge"]["standard_error"]
                    if "Brownian" in name
                    else analytics["discrete_observation"]["standard_error"]
                    if "Discrete" in name
                    else None
                ),
                "runtime_ms": 0.0,
                "status": "review"
                if abs(difference) > request.tolerance
                else "ok",
                "error": None,
            }
        )
    return {
        "tolerance": request.tolerance,
        "rows": rows,
        "references": {"analytic": analytics["analytic_continuous"]},
        "analytics": analytics,
    }


compare = comparison
