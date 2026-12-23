"""Educational observability (not formal accounting classification)."""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from derivpricing.portfolio import Trade

from .models import Mark


def assess_hierarchy(
    trade: Trade,
    marks: Iterable[Mark],
    evidence: Mapping[str, bool],
) -> dict[str, Any]:
    references = tuple(marks)
    identical_quote = any(
        mark.instrument_id == trade.instrument
        and mark.independence.value == "EXTERNAL_INDEPENDENT_OBSERVATION"
        for mark in references
    )
    observable = dict(evidence)
    significant_unobservable = sorted(
        key for key, value in observable.items() if value is False
    )
    if identical_quote and bool(observable.get("active_market", True)):
        classification = "LEVEL_1"
    elif any(
        [
            observable.get("spot", False),
            observable.get("volatility", False),
            observable.get("rates", False),
        ]
    ) and len(significant_unobservable) == 0:
        classification = "LEVEL_2"
    elif significant_unobservable or trade.instrument in {
        "autocallable", "convertible", "basket", "barrier"
    }:
        classification = "LEVEL_3"
    else:
        classification = "UNCLASSIFIED"
    return {
        "trade_id": trade.trade_id,
        "suggested_classification": classification,
        "evidence": {
            **observable,
            "identical_quoted_instrument": identical_quote,
        },
        "significant_unobservable_inputs": significant_unobservable,
        "sensitivity_analysis": None,
        "reviewer_override": None,
        "override_justification": None,
        "classification_history": (),
        "limitation": (
            "Educational observability assessment; not a certified accounting "
            "determination or replacement for formal policy."
        ),
    }


def override_classification(
    assessment: Mapping[str, Any], classification: str, justification: str, reviewer: str
) -> dict[str, Any]:
    allowed = {"LEVEL_1", "LEVEL_2", "LEVEL_3", "UNCLASSIFIED"}
    value = classification.upper()
    if value not in allowed:
        raise ValueError(f"classification must be one of {sorted(allowed)}")
    if not justification.strip():
        raise ValueError("override justification is required")
    result = dict(assessment)
    history = tuple(result.get("classification_history") or ())
    event = {
        "classification": value,
        "justification": justification,
        "reviewer": reviewer,
    }
    result.update(
        reviewer_override=value,
        override_justification=justification,
        classification_history=(*history, event),
    )
    return result
