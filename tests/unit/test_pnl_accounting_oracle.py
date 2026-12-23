"""Independent hand-calculable P&L fixtures; not production calculation helpers."""

from __future__ import annotations

import pytest

from derivpricing.pnl.cashflows import CashEvent, cash_view_pnl, position_view_pnl


@pytest.mark.parametrize(
    "name,opening,closing,events,expected",
    [
        (
            "long-stock",
            5_000.0,
            5_500.0,
            (),
            500.0,
        ),
        (
            "partial-stock-sale",
            5_000.0,
            3_300.0,
            (CashEvent("sale", "sale", "2025-01-02", amount=2_160.0, quantity=-40),),
            460.0,
        ),
        (
            "new-option-trade",
            0.0,
            1_200.0,
            (
                CashEvent(
                    "buy-option",
                    "purchase",
                    "2025-01-02",
                    amount=-1_000.0,
                    quantity=2.0,
                    metadata={"multiplier": 100.0},
                ),
            ),
            200.0,
        ),
        (
            "expiring-option",
            300.0,
            0.0,
            (
                CashEvent(
                    "option-settlement",
                    "exercise",
                    "2025-01-02",
                    amount=500.0,
                    quantity=-1.0,
                ),
            ),
            200.0,
        ),
        (
            "coupon",
            1_000.0,
            980.0,
            (CashEvent("coupon", "coupon", "2025-01-02", amount=25.0),),
            5.0,
        ),
        (
            "fees",
            1_000.0,
            1_050.0,
            (CashEvent("fee", "fee", "2025-01-02", amount=-7.0),),
            43.0,
        ),
    ],
)
def test_independent_position_view_oracles(name, opening, closing, events, expected):
    assert position_view_pnl(opening, closing, events) == pytest.approx(expected)


def test_short_stock_oracle():
    assert position_view_pnl(-5_000.0, -4_500.0, ()) == pytest.approx(500.0)


def test_cash_external_flow_does_not_count_as_investment_performance():
    event = CashEvent(
        "withdrawal",
        "withdrawal",
        "2025-01-02",
        amount=200.0,
    )
    assert cash_view_pnl(5_000.0, 4_800.0, (event,)) == pytest.approx(0.0)


def test_duplicate_source_event_cannot_change_oracle_silently():
    from derivpricing.pnl.cashflows import event_ledger

    event = CashEvent("dup", "coupon", "2025-01-02", amount=5.0)
    with pytest.raises(ValueError, match="Duplicate"):
        event_ledger((event, event))
