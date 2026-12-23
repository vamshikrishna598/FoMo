"""Greek, sequential and Shapley P&L attribution."""

from __future__ import annotations

from dataclasses import asdict, replace
from itertools import permutations
from math import factorial
from typing import Any, Iterable, Mapping

import numpy as np

from derivpricing.portfolio import Portfolio, PortfolioEngine, Trade
from derivpricing.risk import MarketScenario, portfolio_greeks, scenario_value

from .cashflows import (
    CashEvent,
    cash_view_pnl,
    contractual_cashflow_check,
    event_ledger,
    position_reconciliation,
    position_view_pnl,
)
from .contracts import AttributionSettings, PnLEndpoint, PnLEndpoints, PnLRun
from .controls import independent_controls


def _serialise_greeks(values: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: dict(value) if isinstance(value, Mapping) else float(value)
        for key, value in values.items()
    }


def greek_attribution(
    target: Portfolio | Trade,
    engine: PortfolioEngine,
    moves: Mapping[str, Any],
    *,
    mode: str = "extended",
) -> dict[str, Any]:
    """Attribute endpoint movement with opening signed risks."""
    opening = float(engine.value(target))
    greeks = portfolio_greeks(
        target,
        engine,
        higher_order=mode == "extended",
    )
    factors: dict[str, float] = {}
    spot_moves = moves.get("spot", 0.0)
    ds = float(spot_moves) if not isinstance(spot_moves, Mapping) else 0.0
    div = float(moves.get("dividend_yield", 0.0))
    dr = float(moves.get("rate", 0.0))
    # portfolio_greeks differentiates with respect to decimal volatility.
    dvol = float(moves.get("vol", 0.0))
    elapsed = float(moves.get("time", 0.0))

    def scalar(name: str) -> float:
        value = greeks.get(name, 0.0)
        if isinstance(value, Mapping):
            return float(sum(float(item) for item in value.values()))
        return float(value)

    delta_values = greeks.get("delta", 0.0)
    if isinstance(spot_moves, Mapping) and isinstance(delta_values, Mapping):
        factors["delta"] = sum(
            float(delta_values.get(ticker, 0.0)) * float(change)
            for ticker, change in spot_moves.items()
        )
    else:
        factors["delta"] = scalar("delta") * ds
    if mode in {"delta_gamma", "extended"}:
        gamma_values = greeks.get("gamma", 0.0)
        factors["gamma"] = (
            sum(
                0.5 * float(gamma_values.get(ticker, 0.0)) * float(change) ** 2
                for ticker, change in spot_moves.items()
            )
            if isinstance(spot_moves, Mapping) and isinstance(gamma_values, Mapping)
            else 0.5 * scalar("gamma") * ds * ds
        )
    if mode != "delta":
        factors["vega"] = scalar("vega") * dvol
        factors["rho"] = scalar("rho") * dr
        factors["dividend"] = scalar("dividend_delta") * div
        if "theta" in greeks:
            factors["theta"] = scalar("theta") * elapsed
    if mode == "extended":
        factors["vanna"] = scalar("vanna") * ds * dvol
        factors["volga"] = 0.5 * scalar("vomma") * dvol**2
    estimate = float(sum(factors.values()))
    return {
        "opening_value": opening,
        "greeks": _serialise_greeks(greeks),
        "factors": factors,
        "estimate": estimate,
        "mode": mode,
        "unavailable_terms": [
            term for term in ("theta", "credit", "correlation")
            if term == "theta" and "theta" not in greeks
            or term != "theta"
        ],
        "units": {
            "spot": "currency",
            "volatility": "decimal",
            "rates": "decimal",
            "dividend": "decimal",
            "time": "calendar days",
        },
    }


def _sequential(
    target: Portfolio | Trade,
    engine: PortfolioEngine,
    moves: Mapping[str, Any],
    *,
    order: Iterable[str],
    reverse: bool = False,
) -> dict[str, Any]:
    """Reprice isolated factor states in an explicit telescoping order."""
    base = float(engine.value(target))
    state = {name: 0.0 for name in ("spot", "vol", "rate", "dividend_yield", "time")}
    state["correlation"] = None
    state["credit"] = 0.0
    rows: list[dict[str, Any]] = []
    factors = tuple(order)
    if reverse:
        state.update({factor: moves[factor] for factor in factors if factor in moves})
        state.update(
            {
                key: value
                for key, value in moves.items()
                if key in state and key not in factors
            }
        )
        current = float(
            scenario_value(
                target,
                engine,
                MarketScenario(
                    name="reverse-sequential-opening-state",
                    spot=state["spot"],
                    vol=state["vol"],
                    rate=state["rate"],
                    dividend_yield=state["dividend_yield"],
                    credit=state["credit"],
                    correlation=state["correlation"],
                    time=state["time"],
                    relative={"spot": False, "vol": False},
                ),
            )
        )
        full_endpoint = current
    else:
        current = base
    iteration = reversed(factors) if reverse else iter(factors)
    for factor in iteration:
        if factor not in moves:
            rows.append({"factor": factor, "input": None, "pv": current, "pnl": 0.0})
            continue
        if reverse:
            state[factor] = 0.0 if factor != "correlation" else None
        else:
            state[factor] = moves[factor]
        scenario = MarketScenario(
            name=f"{'reverse-' if reverse else ''}sequential-{factor}",
            spot=state["spot"],
            vol=state["vol"],
            rate=state["rate"],
            dividend_yield=state["dividend_yield"],
            credit=state["credit"],
            correlation=state["correlation"],
            time=state["time"],
            relative={"spot": False, "vol": False},
        )
        next_value = float(scenario_value(target, engine, scenario))
        incremental = current - next_value if reverse else next_value - current
        rows.append(
            {
                "factor": factor,
                "input": moves[factor],
                "pv": next_value,
                "pnl": incremental,
            }
        )
        current = next_value
    endpoint = full_endpoint if reverse else current
    return {
        "opening_value": base,
        "closing_value": endpoint if reverse else current,
        "change": sum(float(row["pnl"]) for row in rows),
        "rows": rows,
        "arithmetic_closure": (
            current - base - sum(row["pnl"] for row in rows)
            if not reverse
            else sum(row["pnl"] for row in rows)
            - (float(
                scenario_value(
                    target,
                    engine,
                    MarketScenario(
                        name="reverse-sequential-endpoint",
                        spot=moves.get("spot", 0.0),
                        vol=moves.get("vol", 0.0),
                        rate=moves.get("rate", 0.0),
                        dividend_yield=moves.get("dividend_yield", 0.0),
                        credit=moves.get("credit", 0.0),
                        correlation=moves.get("correlation"),
                        time=moves.get("time", 0.0),
                        relative={"spot": False, "vol": False},
                    ),
                )
            ) - base)
        ),
        "order": factors,
        "reverse": reverse,
    }


def sequential_attribution(
    target: Portfolio | Trade,
    engine: PortfolioEngine,
    moves: Mapping[str, Any],
    *,
    order: Iterable[str],
) -> dict[str, Any]:
    """Reprice isolated factor states in an explicit telescoping order."""
    return _sequential(target, engine, moves, order=order)


def reverse_sequential_attribution(
    target: Portfolio | Trade,
    engine: PortfolioEngine,
    moves: Mapping[str, Any],
    *,
    order: Iterable[str],
) -> dict[str, Any]:
    """Remove factor shocks from the closing state in reverse order."""
    return _sequential(target, engine, moves, order=order, reverse=True)


def _scenario_from_subset(
    factors: tuple[str, ...],
    moves: Mapping[str, Any],
) -> dict[str, Any]:
    values = {"name": "coalition", "relative": {"spot": False, "vol": False}}
    for factor in factors:
        values[factor] = moves.get(factor, 0.0)
    return values


def shapley_attribution(
    target: Portfolio | Trade,
    engine: PortfolioEngine,
    moves: Mapping[str, Any],
    factors: Iterable[str],
    *,
    budget: int = 4096,
    seed: int = 42,
) -> dict[str, Any]:
    """Exact Shapley for small sets; seeded permutation estimates otherwise."""
    names = tuple(item for item in factors if item in moves)
    if not names:
        return {"factors": {}, "estimate": 0.0, "permutations": 0, "uncertainty": {}}
    base = float(engine.value(target))
    cache: dict[frozenset[str], float] = {frozenset(): base}

    def value(subset: frozenset[str]) -> float:
        if subset not in cache:
            cache[subset] = float(
                scenario_value(
                    target,
                    engine,
                    _scenario_from_subset(tuple(subset), moves),
                )
            )
        return cache[subset]

    factorial_bound = factorial(len(names))
    contributions = {name: 0.0 for name in names}
    uncertainty = {name: 0.0 for name in names}
    if factorial_bound <= budget:
        orders = tuple(permutations(names))
        samples = np.empty((len(orders), len(names)))
        for row, order in enumerate(orders):
            coalition: frozenset[str] = frozenset()
            before = value(coalition)
            for column, factor in enumerate(order):
                coalition = coalition | {factor}
                after = value(coalition)
                samples[row, names.index(factor)] = after - before
                before = after
        means = samples.mean(axis=0)
        errors = (
            samples.std(axis=0, ddof=1) / np.sqrt(len(samples))
            if len(samples) > 1
            else np.zeros(len(names))
        )
    else:
        rng = np.random.default_rng(seed)
        count = min(int(budget), factorial_bound)
        samples = np.empty((count, len(names)))
        for row in range(count):
            order = tuple(rng.permutation(names).tolist())
            coalition = frozenset()
            before = value(coalition)
            for factor in order:
                coalition = coalition | {factor}
                after = value(coalition)
                samples[row, names.index(factor)] = after - before
                before = after
        means = samples.mean(axis=0)
        errors = samples.std(axis=0, ddof=1) / np.sqrt(count)
    for index, name in enumerate(names):
        contributions[name] = float(means[index])
        uncertainty[name] = float(errors[index])
    return {
        "factors": contributions,
        "estimate": float(sum(contributions.values())),
        "endpoint": value(frozenset(names)) - base,
        "efficiency_error": float(sum(contributions.values()) - (value(frozenset(names)) - base)),
        "permutations": len(samples),
        "uncertainty": uncertainty,
        "standard_errors": dict(uncertainty),
        "coalition_valuations": len(cache),
        "exact": factorial_bound <= budget,
    }


def _endpoint_trade_rows(endpoint: PnLEndpoint) -> list[dict[str, Any]]:
    target = endpoint.target
    trades = target.trades if isinstance(target, Portfolio) else (target,)
    return [
        {
            **trade.to_dict(),
            "snapshot_id": endpoint.snapshot_id,
            "timestamp": endpoint.timestamp,
            "market_value": float(endpoint.engine.value(trade)),
        }
        for trade in trades
    ]


def _infer_endpoint_moves(
    endpoints: PnLEndpoints,
    existing: Mapping[str, Any],
) -> dict[str, Any]:
    moves = dict(existing)
    opening_engine = endpoints.opening.engine
    closing_engine = endpoints.closing.engine
    common = sorted(set(opening_engine.context.tickers) & set(closing_engine.context.tickers))
    if common and "spot" not in moves:
        differences = {
            ticker: (
                float(closing_engine.context.market(ticker).spot)
                - float(opening_engine.context.market(ticker).spot)
            )
            for ticker in common
        }
        moves["spot"] = (
            differences[common[0]]
            if len(common) == 1
            else differences
        )
    return moves


def attribution_run(
    run: PnLRun,
    target: Portfolio | Trade | PnLEndpoints | None = None,
    engine: PortfolioEngine | None = None,
    moves: Mapping[str, Any] | None = None,
    events: Iterable[CashEvent | Mapping[str, Any]] = (),
    *,
    endpoints: PnLEndpoints | None = None,
    settings: AttributionSettings | None = None,
    closing_value: float | None = None,
    opening_nav: float | None = None,
    closing_nav: float | None = None,
    market_base: Portfolio | Trade | None = None,
    closing_target: Portfolio | Trade | None = None,
    closing_engine: PortfolioEngine | None = None,
    desk_opening_value: float | None = None,
    desk_closing_value: float | None = None,
    reference_events: Iterable[CashEvent | Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Reconcile P&L from independent endpoint valuations.

    The endpoint mode never creates a market-data source. Legacy positional
    target/engine usage remains available, including an explicit closing value
    or injected closing target and engine.
    """
    if isinstance(target, PnLEndpoints):
        if endpoints is not None:
            raise TypeError("Supply endpoints only once")
        endpoints, target = target, None
    if endpoints is not None:
        if not isinstance(endpoints, PnLEndpoints):
            raise TypeError("endpoints must be a PnLEndpoints instance")
        if run.opening_snapshot_id != endpoints.opening.snapshot_id:
            raise ValueError("run opening_snapshot_id does not match endpoint")
        if run.closing_snapshot_id != endpoints.closing.snapshot_id:
            raise ValueError("run closing_snapshot_id does not match endpoint")
        if run.opening_timestamp != endpoints.opening.timestamp:
            raise ValueError("run opening_timestamp does not match endpoint")
        if run.closing_timestamp != endpoints.closing.timestamp:
            raise ValueError("run closing_timestamp does not match endpoint")
        target = endpoints.opening.target
        engine = endpoints.opening.engine
        closing_target = endpoints.closing.target
        closing_engine = endpoints.closing.engine
        moves = _infer_endpoint_moves(endpoints, moves or {})
    if target is None or engine is None:
        raise TypeError("attribution_run requires target/engine or endpoints")
    shocks = dict(moves or {})
    config = settings or AttributionSettings(
        method=run.methodology,
        seed=run.seed,
    )
    ledger = event_ledger(events)
    opening = float(engine.value(target))
    greek = greek_attribution(target, engine, shocks, mode=config.greek_mode)
    # Use closing quantities and contract state at opening market levels.
    # Explicit marks carried on the close must not also enter as shocks.
    attribution_target = market_base if market_base is not None else (closing_target or target)
    sequential = sequential_attribution(
        attribution_target, engine, shocks, order=config.factor_order
    )
    shapley = shapley_attribution(
        attribution_target,
        engine,
        shocks,
        config.factor_order,
        budget=config.shapley_budget,
        seed=config.seed,
    )
    if closing_value is not None and (
        closing_target is not None or closing_engine is not None
    ):
        raise ValueError("supply closing_value or closing_target/closing_engine, not both")
    if (closing_target is None) != (closing_engine is None):
        raise ValueError("closing_target and closing_engine must be supplied together")
    endpoint = (
        float(closing_engine.value(closing_target))
        if closing_target is not None and closing_engine is not None
        else (
            sequential["closing_value"]
            if closing_value is None
            else float(closing_value)
        )
    )
    cash_pnl = sum(item.amount for item in ledger if item.is_position_cash_flow)
    economic_pnl = endpoint - opening + cash_pnl
    selected = {
        "greek": greek["estimate"],
        "sequential": sequential["change"],
        "shapley": shapley["estimate"],
    }[config.method]
    lifecycle_pnl = (
        float(engine.value(attribution_target)) - opening
        if closing_target is not None
        else 0.0
    )
    expected_market = sequential["change"]
    explained_pnl = float(selected + lifecycle_pnl + cash_pnl)
    economic_residual = float(economic_pnl - explained_pnl)
    reconstructed_closing_value = float(sequential["closing_value"])
    endpoint_trade_rows = (
        _endpoint_trade_rows(endpoints.opening)
        + _endpoint_trade_rows(endpoints.closing)
        if endpoints is not None
        else None
    )
    manifest = replace(run, settings=asdict(config)).__dict__
    position_target = closing_target if closing_target is not None else target
    result = {
        "run": manifest,
        "opening_value": opening,
        "closing_value": endpoint,
        "cash_flows": cash_pnl,
        "economic_pnl": economic_pnl,
        "desk_pnl": (
            float(desk_closing_value) - float(desk_opening_value) + cash_pnl
            if desk_opening_value is not None and desk_closing_value is not None
            else None
        ),
        "reported_pnl": endpoint - opening,
        "explained_pnl": explained_pnl,
        "market_target": expected_market,
        "economic_unexplained": economic_residual,
        "economic_residual": economic_residual,
        "reconstructed_closing_value": reconstructed_closing_value,
        "endpoint_reconstruction_error": endpoint - reconstructed_closing_value,
        "lifecycle_pnl": lifecycle_pnl,
        "greek_approximation_error": expected_market - greek["estimate"],
        "arithmetic_closure_error": economic_pnl - (endpoint - opening + cash_pnl),
        "greek": greek,
        "sequential": sequential,
        "shapley": shapley,
        "events": [asdict(item) for item in ledger],
        "event_rows": [asdict(item) for item in ledger],
        "trades": endpoint_trade_rows
        or [
            item.to_dict()
            for item in (
                position_target.trades
                if isinstance(position_target, Portfolio)
                else (position_target,)
            )
        ],
        "trade_rows": endpoint_trade_rows
        or [
            item.to_dict()
            for item in (target.trades if isinstance(target, Portfolio) else (target,))
        ],
        "positions": [
            {
                "trade_id": item.trade_id,
                "instrument": item.instrument,
                "ticker": item.ticker,
                "signed_quantity": item.signed_quantity,
                "currency": item.currency,
                "status": item.status,
            }
            for item in (target.trades if isinstance(target, Portfolio) else (target,))
        ],
        "intermediate": {
            "greek": greek,
            "sequential": sequential,
            "shapley": shapley,
        },
        "revaluations": [
            {"method": "greek", "value": opening + greek["estimate"], **greek},
            {"method": "sequential", "value": reconstructed_closing_value, **sequential},
            {
                "method": "shapley",
                "value": opening + lifecycle_pnl + shapley["estimate"],
                **shapley,
            },
        ],
        "exceptions": [],
        "coverage": {
            "trade_count": len(target.trades) if isinstance(target, Portfolio) else 1,
            "missing_exposures": 0,
            "complete": True,
        },
        "methodology": config.method,
    }
    opening_quantities = {
        trade.trade_id: float(trade.signed_quantity)
        for trade in (target.trades if isinstance(target, Portfolio) else (target,))
    }
    closing_quantities = {
        trade.trade_id: float(trade.signed_quantity)
        for trade in (
            position_target.trades
            if isinstance(position_target, Portfolio)
            else (position_target,)
        )
    }
    result["position_reconciliation"] = position_reconciliation(
        opening_quantities, closing_quantities, ledger
    )
    if reference_events is not None:
        result["cashflow_reconciliation"] = contractual_cashflow_check(
            ledger, reference_events
        )
        result["reference_events"] = [asdict(item) for item in event_ledger(reference_events)]
    result["controls"] = independent_controls(
        result, tolerance=config.materiality
    )
    if opening_nav is not None and closing_nav is not None:
        nav_pnl = cash_view_pnl(opening_nav, closing_nav, ledger)
        result["nav"] = {
            "opening": opening_nav,
            "closing": closing_nav,
            "pnl": nav_pnl,
            "position_view": position_view_pnl(opening, endpoint, ledger),
            "reconciliation": nav_pnl - position_view_pnl(opening, endpoint, ledger),
        }
    return result
