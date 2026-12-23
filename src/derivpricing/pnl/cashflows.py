"""Deduplicated signed event and cash-ledger accounting."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from math import isfinite
from typing import Any, Iterable

_POSITION_CASH_TYPES = {
    "purchase",
    "sale",
    "premium",
    "coupon",
    "dividend",
    "exercise",
    "assignment",
    "expiry",
    "fee",
    "financing",
    "borrow",
    "principal",
}


@dataclass(frozen=True)
class CashEvent:
    """One dated, signed source event.

    Amount is positive for cash received and negative for cash paid. Quantity
    changes use the sign convention of the resulting position.
    """

    event_id: str
    event_type: str
    event_time: datetime | date | str
    amount: float = 0.0
    quantity: float = 0.0
    trade_id: str | None = None
    lot_id: str | None = None
    currency: str = "USD"
    settlement_time: datetime | date | str | None = None
    source: str = "submitted"
    description: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    reversal_of: str | None = None

    def __post_init__(self) -> None:
        if not self.event_id:
            raise ValueError("event_id is required")
        if not self.event_type:
            raise ValueError("event_type is required")
        if not isfinite(float(self.amount)) or not isfinite(float(self.quantity)):
            raise ValueError("event amount and quantity must be finite")
        if str(self.currency).upper() != "USD":
            raise ValueError("Only USD aggregation is currently supported")
        object.__setattr__(self, "currency", str(self.currency).upper())
        object.__setattr__(self, "metadata", dict(self.metadata or {}))

    @property
    def is_external(self) -> bool:
        return self.event_type in {"external_contribution", "deposit", "withdrawal"}

    @property
    def is_position_cash_flow(self) -> bool:
        return self.event_type in _POSITION_CASH_TYPES

    @property
    def economic_cash_flow(self) -> float:
        if self.event_type == "withdrawal":
            return -abs(float(self.amount))
        if self.event_type in {"deposit", "external_contribution"}:
            return float(self.amount)
        return 0.0


def event_ledger(events: Iterable[CashEvent | dict[str, Any]]) -> tuple[CashEvent, ...]:
    """Validate IDs, apply reversals and return events in deterministic order."""
    converted = tuple(
        item if isinstance(item, CashEvent) else CashEvent(**dict(item))
        for item in events
    )
    identifiers = [item.event_id for item in converted]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("Duplicate source event_id in P&L ledger")
    available = {item.event_id: item for item in converted}
    for item in converted:
        if item.reversal_of and item.reversal_of not in available:
            raise ValueError(f"Reversal {item.event_id} references an unknown event")
        if item.reversal_of:
            original = available[item.reversal_of]
            if item.trade_id != original.trade_id or item.currency != original.currency:
                raise ValueError(f"Reversal {item.event_id} does not match its source event")
            if (
                abs(item.amount + original.amount) > 1e-10
                or abs(item.quantity + original.quantity) > 1e-10
            ):
                raise ValueError(f"Reversal {item.event_id} must exactly offset its source")
    return tuple(sorted(converted, key=lambda item: (str(item.event_time), item.event_id)))


def position_reconciliation(
    opening_quantities: dict[str, float],
    closing_quantities: dict[str, float],
    events: Iterable[CashEvent],
    *,
    tolerance: float = 1e-10,
) -> dict[str, Any]:
    """Reconcile signed opening lots plus event quantities to closing lots."""
    changes: dict[str, float] = {}
    for event in events:
        if event.trade_id and event.event_type in {
            "purchase",
            "sale",
            "exercise",
            "assignment",
            "expiry",
        }:
            changes[event.trade_id] = changes.get(event.trade_id, 0.0) + event.quantity
    rows = []
    for trade_id in sorted(set(opening_quantities) | set(closing_quantities) | set(changes)):
        opening = float(opening_quantities.get(trade_id, 0.0))
        change = float(changes.get(trade_id, 0.0))
        closing = float(closing_quantities.get(trade_id, 0.0))
        residual = closing - opening - change
        rows.append(
            {
                "trade_id": trade_id,
                "opening_quantity": opening,
                "event_quantity": change,
                "closing_quantity": closing,
                "residual": residual,
                "status": "PASS" if abs(residual) <= tolerance else "REVIEW",
            }
        )
    breaches = [row for row in rows if row["status"] != "PASS"]
    return {
        "rows": rows,
        "breaches": breaches,
        "status": "FAIL" if breaches else "PASS",
        "net_residual": sum(row["residual"] for row in rows),
        "gross_residual": sum(abs(row["residual"]) for row in rows),
    }


def contractual_cashflow_check(
    submitted: Iterable[CashEvent | dict[str, Any]],
    contractual: Iterable[CashEvent | dict[str, Any]],
    *,
    tolerance: float = 0.01,
    clock: Any = None,
) -> dict[str, Any]:
    """Compare source cashflows with an independent contractual schedule.

    ``clock`` is intentionally accepted as an injectable dependency for
    callers that need deterministic audit timestamps or fault injection.
    """
    if not isfinite(float(tolerance)) or float(tolerance) < 0:
        raise ValueError("tolerance must be finite and nonnegative")
    actual = {item.event_id: item for item in event_ledger(submitted)}
    expected = {item.event_id: item for item in event_ledger(contractual)}
    rows: list[dict[str, Any]] = []
    for event_id in sorted(set(actual) | set(expected)):
        source, contract = actual.get(event_id), expected.get(event_id)
        actual_amount = float(source.amount) if source is not None else 0.0
        expected_amount = float(contract.amount) if contract is not None else 0.0
        residual = actual_amount - expected_amount
        if source is None:
            status = "MISSING"
        elif contract is None:
            status = "UNEXPECTED"
        else:
            status = "PASS" if abs(residual) <= tolerance else "AMOUNT_MISMATCH"
        rows.append(
            {
                "event_id": event_id,
                "actual_amount": actual_amount,
                "contractual_amount": expected_amount,
                "residual": residual,
                "net_residual": residual,
                "gross_residual": abs(residual),
                "status": status,
            }
        )
    result = {
        "rows": rows,
        "breaches": [row for row in rows if row["status"] != "PASS"],
        "net_residual": sum(row["residual"] for row in rows),
        "gross_residual": sum(abs(row["residual"]) for row in rows),
        "tolerance": float(tolerance),
        "status": "PASS" if all(row["status"] == "PASS" for row in rows) else "FAIL",
    }
    if clock is not None:
        result["checked_at"] = clock() if callable(clock) else clock
    return result


def cash_view_pnl(
    opening_nav: float,
    closing_nav: float,
    events: Iterable[CashEvent],
) -> float:
    contributions = sum(item.economic_cash_flow for item in events)
    return float(closing_nav - opening_nav - contributions)


def position_view_pnl(
    opening_position_value: float,
    closing_position_value: float,
    events: Iterable[CashEvent],
) -> float:
    flows = sum(item.amount for item in events if item.is_position_cash_flow)
    return float(closing_position_value - opening_position_value + flows)
