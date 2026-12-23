import pytest

from derivpricing.pnl.cashflows import CashEvent, event_ledger, position_view_pnl


def _coupon_ledger():
    return (
        CashEvent("coupon", "coupon", "2025-01-02", amount=25.0),
    )


def test_missing_coupon_changes_economic_control_without_changing_marks():
    full = _coupon_ledger()
    missing = ()
    assert position_view_pnl(1000.0, 980.0, full) == pytest.approx(5.0)
    assert position_view_pnl(1000.0, 980.0, missing) == pytest.approx(-20.0)


def test_duplicate_coupon_is_rejected_not_silently_accepted():
    events = _coupon_ledger()
    with pytest.raises(ValueError, match="Duplicate"):
        event_ledger((*events, events[0]))


def test_reversing_event_sign_changes_pnl_directionally():
    events = _coupon_ledger()
    corrected = (
        CashEvent(
            "coupon",
            "coupon",
            "2025-01-02",
            amount=-25.0,
        ),
    )
    assert position_view_pnl(1000.0, 980.0, events) == pytest.approx(5.0)
    assert position_view_pnl(1000.0, 980.0, corrected) == pytest.approx(-45.0)


def test_removing_transaction_and_changing_execution_price_are_detectable():
    opening = 5_000.0
    closing = 3_300.0
    sale = CashEvent(
        "sale",
        "sale",
        "2025-01-02",
        amount=2_160.0,
        quantity=-40.0,
    )
    changed = CashEvent(
        "sale",
        "sale",
        "2025-01-02",
        amount=2_120.0,
        quantity=-40.0,
    )
    assert position_view_pnl(opening, closing, (sale,)) == pytest.approx(460.0)
    assert position_view_pnl(opening, closing, ()) == pytest.approx(-1_700.0)
    assert position_view_pnl(opening, closing, (changed,)) == pytest.approx(420.0)


def test_equal_opposite_breaks_keep_gross_visible():
    breaks = [100.0, -100.0]
    assert sum(breaks) == 0.0
    assert sum(abs(value) for value in breaks) == 200.0
    assert sum(abs(value) > 25.0 for value in breaks) == 2
