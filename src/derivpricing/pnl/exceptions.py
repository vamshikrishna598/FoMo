"""Exception workflow states and validation."""

from __future__ import annotations

from typing import Any

EXCEPTION_STATES = (
    "OPEN",
    "ASSIGNED",
    "UNDER_REVIEW",
    "ESCALATED",
    "RESOLVED",
    "ACCEPTED_WITH_EXPLANATION",
    "ACCEPTED_WITH_JUSTIFICATION",
    "REOPENED",
)

_TRANSITIONS = {
    "OPEN": set(EXCEPTION_STATES),
    "ASSIGNED": {
        "ASSIGNED", "UNDER_REVIEW", "ESCALATED", "RESOLVED",
        "ACCEPTED_WITH_EXPLANATION", "ACCEPTED_WITH_JUSTIFICATION",
    },
    "UNDER_REVIEW": {
        "UNDER_REVIEW", "ESCALATED", "RESOLVED",
        "ACCEPTED_WITH_EXPLANATION", "ACCEPTED_WITH_JUSTIFICATION",
    },
    "ESCALATED": {
        "ESCALATED", "UNDER_REVIEW", "RESOLVED",
        "ACCEPTED_WITH_EXPLANATION", "ACCEPTED_WITH_JUSTIFICATION",
    },
    "RESOLVED": {"RESOLVED", "UNDER_REVIEW", "REOPENED"},
    "ACCEPTED_WITH_EXPLANATION": {
        "ACCEPTED_WITH_EXPLANATION", "UNDER_REVIEW", "REOPENED",
    },
    "ACCEPTED_WITH_JUSTIFICATION": {
        "ACCEPTED_WITH_JUSTIFICATION", "UNDER_REVIEW", "REOPENED",
    },
    "REOPENED": set(EXCEPTION_STATES),
}


def validate_exception(
    status: str,
    justification: str = "",
    *,
    previous_status: str | None = None,
) -> dict[str, Any]:
    """Validate a state and, where relevant, a legal auditable transition."""
    status = str(status).upper()
    if status not in EXCEPTION_STATES:
        raise ValueError(f"status must be one of {EXCEPTION_STATES}")
    if previous_status is not None:
        previous = str(previous_status).upper()
        if previous not in EXCEPTION_STATES or status not in _TRANSITIONS[previous]:
            raise ValueError(f"invalid exception transition {previous} -> {status}")
    if not str(justification).strip() and (
        status in {
            "RESOLVED",
            "ACCEPTED_WITH_EXPLANATION",
            "ACCEPTED_WITH_JUSTIFICATION",
        }
    ):
        raise ValueError(f"justification is required for {status}")
    return {"status": status, "justification": str(justification)}
