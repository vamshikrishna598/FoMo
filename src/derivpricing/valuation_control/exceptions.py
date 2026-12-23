"""Valuation-control exceptions with an auditable, explicit workflow."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


class ControlError(ValueError):
    """Base error for valuation-control input and workflow failures."""


class MarkImportError(ControlError):
    """A mark file is malformed or contains inconsistent records."""


EXCEPTION_STATES = (
    "OPEN",
    "ASSIGNED",
    "UNDER_REVIEW",
    "ESCALATED",
    "RESOLVED",
    "ACCEPTED_WITH_JUSTIFICATION",
    "REOPENED",
)


@dataclass(frozen=True)
class ExceptionEvent:
    event_id: str
    status: str
    reviewer: str
    justification: str
    created_at: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ControlException:
    exception_id: str = field(default_factory=lambda: uuid4().hex)
    run_id: str = ""
    trade_id: str | None = None
    portfolio_id: str | None = None
    source_module: str = "valuation_control"
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    severity: str = "MEDIUM"
    monetary_impact: float | None = None
    description: str = ""
    supporting_evidence: dict[str, Any] = field(default_factory=dict)
    assigned_reviewer: str | None = None
    investigation_notes: tuple[str, ...] = ()
    proposed_resolution: str | None = None
    status: str = "OPEN"
    resolution_history: tuple[ExceptionEvent, ...] = ()

    def transition(self, status: str, justification: str, reviewer: str) -> "ControlException":
        state = str(status).upper()
        if state not in EXCEPTION_STATES:
            raise ControlError(f"status must be one of {EXCEPTION_STATES}")
        if state in {"RESOLVED", "ACCEPTED_WITH_JUSTIFICATION"} and not justification.strip():
            raise ControlError(f"justification is required for {state}")
        event = ExceptionEvent(
            event_id=uuid4().hex,
            status=state,
            reviewer=reviewer,
            justification=justification,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        return type(self)(
            **{
                **self.__dict__,
                "status": state,
                "assigned_reviewer": reviewer,
                "resolution_history": (*self.resolution_history, event),
            }
        )


def deduplicate_exceptions(
    existing: list[ControlException], candidates: list[ControlException]
) -> tuple[ControlException, ...]:
    """Suppress identical open breaks while retaining their first financial result."""
    seen = {
        (item.run_id, item.trade_id, item.description, item.monetary_impact)
        for item in existing
    }
    result = list(existing)
    for item in candidates:
        key = (item.run_id, item.trade_id, item.description, item.monetary_impact)
        if key not in seen:
            result.append(item)
            seen.add(key)
    return tuple(result)
