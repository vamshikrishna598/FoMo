"""Educational valuation adjustments backed by actual revaluation."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from derivpricing.portfolio import PortfolioEngine, Trade


def bid_offer_adjustment(
    trade: Trade,
    bid: float | None,
    ask: float | None,
    *,
    reference_price: float | None = None,
) -> dict[str, Any]:
    if bid is None or ask is None:
        return _unavailable("BID_OFFER", trade, "bid and ask are required")
    reference = reference_price if reference_price is not None else (bid + ask) / 2
    adverse_price = bid if trade.signed_quantity > 0 else ask
    amount = (adverse_price - reference) * trade.signed_quantity * trade.multiplier
    return {
        "category": "BID_OFFER",
        "rationale": "Liquidation at the adverse executable side of the spread.",
        "input_source": "reference mark bid/ask",
        "methodology": "adverse_price - reference_mid, then signed quantity and multiplier",
        "underlying_exposure": trade.signed_quantity * trade.multiplier,
        "calculation": {
            "bid": bid,
            "ask": ask,
            "reference": reference,
            "adverse": adverse_price,
        },
        "monetary_amount": amount,
        "confidence": "executable only when quotes are contemporaneous and valid",
        "limitations": ("The midpoint and a realized exit price need not coincide.",),
        "review_status": "INDICATIVE",
    }


def scenario_adjustment(
    trade: Trade,
    engine: PortfolioEngine,
    category: str,
    pricing_changes: Mapping[str, Any],
    *,
    rationale: str,
) -> dict[str, Any]:
    base = engine.value(trade)
    modified = replace(trade, pricing={**trade.pricing, **dict(pricing_changes)})
    scenario = engine.value(modified)
    return {
        "category": category,
        "rationale": rationale,
        "input_source": "actual backend repricing",
        "methodology": "base valuation versus explicitly changed model or market input",
        "underlying_exposure": trade.signed_quantity * trade.multiplier,
        "calculation": {
            "base": base,
            "scenario": scenario,
            "changes": dict(pricing_changes),
        },
        "monetary_amount": scenario - base,
        "confidence": "scenario-dependent; no probability is inferred",
        "limitations": (
            "Indicative sensitivity only; it is not an approved reserve and is not "
            "automatically additive with overlapping scenarios.",
        ),
        "review_status": "INDICATIVE",
    }


def combine_adjustments(
    items: list[dict[str, Any]], approved_categories: set[str] | None = None
) -> dict[str, Any]:
    approved = set(approved_categories or ())
    proposed = [item for item in items if item.get("monetary_amount") is not None]
    approved_items = [item for item in proposed if item["category"] in approved]
    overlaps = [
        (left["category"], right["category"])
        for index, left in enumerate(proposed)
        for right in proposed[index + 1 :]
        if set(left.get("calculation", {}).get("changes", {}))
        & set(right.get("calculation", {}).get("changes", {}))
    ]
    return {
        "measured": [item for item in items if item.get("review_status") == "MEASURED"],
        "indicative_adjustments": proposed,
        "proposed_amount": sum(item["monetary_amount"] for item in proposed),
        "approved_amount": sum(item["monetary_amount"] for item in approved_items),
        "overlap_warnings": overlaps,
        "note": "Proposed scenarios are not automatically summed into a reserve.",
    }


def _unavailable(category: str, trade: Trade, reason: str) -> dict[str, Any]:
    return {
        "category": category,
        "trade_id": trade.trade_id,
        "monetary_amount": None,
        "review_status": "UNAVAILABLE",
        "limitations": (reason,),
    }
