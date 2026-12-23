"""Same-time, factor-by-factor repricing through PortfolioEngine."""

from __future__ import annotations

from dataclasses import replace
from itertools import permutations
from typing import Any, Iterable, Mapping

from derivpricing.portfolio import PortfolioEngine, Trade


def _apply_changes(trade: Trade, changes: Mapping[str, Any]) -> Trade:
    pricing = dict(trade.pricing)
    terms = dict(trade.terms)
    ticket: dict[str, Any] = {}
    for key, value in changes.items():
        if key in {"quantity", "multiplier", "side", "currency"}:
            ticket[key] = value
        elif key in {"engine", "vol_model", "vol", "vols", "paths", "seed",
                     "steps", "space_steps", "time_steps", "correlation", "spot",
                     "rate", "dividend_yield"}:
            pricing[key] = value
        else:
            terms[key] = value
    return replace(trade, terms=terms, pricing=pricing, **ticket)


def reconcile_trade(
    desk_trade: Trade,
    independent_trade: Trade,
    engine: PortfolioEngine,
    transitions: Iterable[Mapping[str, Any]],
    *,
    desk_mark: float | None = None,
    independent_mark: float | None = None,
    reverse: bool = False,
) -> dict[str, Any]:
    ordered = list(reversed(tuple(transitions))) if reverse else list(transitions)
    current = desk_trade
    current_value = engine.value(desk_trade)
    steps: list[dict[str, Any]] = []
    for transition in ordered:
        name = str(transition.get("factor", transition.get("name", "unlabelled")))
        changes = transition.get("changes", transition)
        changes = {key: value for key, value in changes.items() if key not in {"factor", "name"}}
        next_trade = _apply_changes(current, changes)
        next_value = engine.value(next_trade)
        steps.append(
            {
                "factor": name,
                "previous_valuation": current_value,
                "updated_valuation": next_value,
                "contribution": next_value - current_value,
                "provenance": transition.get("provenance", "caller supplied"),
                "changes": changes,
                "trade": next_trade.to_dict(),
            }
        )
        current, current_value = next_trade, next_value
    independently_recreated = engine.value(independent_trade)
    explained = sum(float(step["contribution"]) for step in steps)
    observed_difference = (
        None if desk_mark is None or independent_mark is None
        else (independent_mark - desk_mark) * desk_trade.signed_quantity * desk_trade.multiplier
    )
    return {
        "trade_id": desk_trade.trade_id,
        "order": "reverse" if reverse else "sequential",
        "desk_model_recreation": engine.value(desk_trade),
        "desk_mark": None if desk_mark is None else desk_mark,
        "model_recreated_endpoint": current_value,
        "independent_model_recreation": independently_recreated,
        "external_independent_mark": independent_mark,
        "explained": explained,
        "remaining_unexplained": (
            None if observed_difference is None else observed_difference - explained
        ),
        "steps": steps,
    }


def compare_factor_orders(
    desk_trade: Trade,
    engine: PortfolioEngine,
    transitions: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    items = tuple(transitions)
    results = []
    for order in permutations(items):
        current = desk_trade
        value = engine.value(current)
        contributions = []
        for transition in order:
            next_trade = _apply_changes(current, transition.get("changes", transition))
            next_value = engine.value(next_trade)
            contributions.append(next_value - value)
            current, value = next_trade, next_value
        results.append(
            {
                "factors": [item.get("factor", item.get("name", "")) for item in order],
                "contributions": contributions,
                "endpoint": value,
            }
        )
    return {"orders": results, "permutation_count": len(results)}


def shapley_allocation(
    desk_trade: Trade,
    engine: PortfolioEngine,
    transitions: Iterable[Mapping[str, Any]],
) -> dict[str, float]:
    """Exact small-group Shapley allocation of compatible sequential factors."""
    items = tuple(transitions)
    comparison = compare_factor_orders(desk_trade, engine, items)
    if len(items) == 0:
        return {}
    allocations = {str(item.get("factor", index)): 0.0 for index, item in enumerate(items)}
    for order in comparison["orders"]:
        for name, contribution in zip(order["factors"], order["contributions"]):
            allocations[name] += contribution / len(comparison["orders"])
    return allocations
