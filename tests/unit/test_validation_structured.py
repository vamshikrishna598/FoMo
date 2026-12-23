import pandas as pd
import pytest

from derivpricing.instruments.equity.autocallable import Autocallable
from derivpricing.instruments.equity.convertible_bond import ConvertibleBond
from derivpricing.validation.autocallable import (
    independent_autocall_paths,
    validate_autocallable_paths,
)
from derivpricing.validation.autocallable import (
    run_validations as run_autocallable_validations,
)
from derivpricing.validation.convertible import (
    independent_bond_floor,
    independent_straight_bond,
    validate_convertible_debt,
    validate_convertible_greeks,
    validate_convertible_limits,
    validate_convertible_quantlib,
)
from derivpricing.validation.convertible import (
    run_validations as run_convertible_validations,
)


@pytest.fixture
def memory_autocall():
    return Autocallable(
        (100.0,),
        (91, 182, 273, 365),
        0.02,
        coupon_barrier=0.80,
        call_barrier=(1.00, 1.00, 1.00),
        knock_in=0.60,
        memory=True,
        notional=1000.0,
        monitoring="observation",
    )


def test_autocall_independent_paths_cover_memory_call_and_barrier_equality(
    memory_autocall,
):
    paths = (
        (0.79, 1.00, 1.20, 1.20),
        (0.60, 0.80, 0.99, 0.99),
        (1.00, 1.20, 1.20, 1.20),
        (0.79, 0.79, 0.79, 0.50),
    )
    reference = independent_autocall_paths(memory_autocall, paths, 0.03)

    first, second, third, fourth = reference
    assert first.cashflows == (
        (91.0, 0.0, 0.0),
        (182.0, 40.0, 1000.0),
    )
    assert first.call_date == 182
    assert second.cashflows[1] == (182.0, 40.0, 0.0)
    assert second.terminal_loss is True
    assert third.call_date == 91
    assert fourth.cashflows[-1] == (365.0, 0.0, 500.0)
    assert fourth.terminal_loss is True

    validations = validate_autocallable_paths(memory_autocall, paths, 0.03)
    assert all(item.status == "PASS" for item in validations)
    assert {item.reference_methodology.rsplit(": ", 1)[-1] for item in validations} == {
        "price",
        "coupon_pv",
        "principal_pv",
        "maturity_probability",
        "loss_probability",
        "expected_life_years",
        "call_probability[0]",
        "call_probability[1]",
        "call_probability[2]",
        "standard_error",
        "fair_coupon",
    }


def test_autocall_repeated_cashflow_rows_equal_independent_path(memory_autocall):
    path = ((0.70, 0.85, 0.90, 1.10),)
    expected = independent_autocall_paths(memory_autocall, path, 0.0)[0]
    actual = memory_autocall.cashflows(
        [[70.0], [85.0], [90.0], [110.0]]
    )

    assert isinstance(actual, pd.DataFrame)
    assert [
        (row["day"], row["coupon"], row["principal"])
        for _, row in actual.iterrows()
    ] == list(expected.cashflows)
    assert actual["coupon"].sum() == pytest.approx(0.0 + 40.0 + 20.0 + 20.0)


def test_autocall_fast_fixture_returns_machine_readable_results():
    rows = run_autocallable_validations()
    assert rows
    assert all(row.status == "PASS" and row.implementation_version == "phase2" for row in rows)


def test_convertible_debt_cashflows_and_explicit_option_dates():
    bond = ConvertibleBond(
        100.0,
        365,
        0.0,
        1.0,
        coupons=((100, 2.0), (365, 2.0)),
        calls=((300, 99.0),),
        puts=((200, 90.0),),
    )
    rate, spread = 0.03, 0.02
    assert bond.straight_bond(rate, spread) == pytest.approx(
        independent_straight_bond(bond, rate, spread), abs=1e-12
    )
    assert bond.bond_floor(rate, spread) == pytest.approx(
        independent_bond_floor(bond, rate, spread), abs=1e-12
    )
    assert all(item.status == "PASS" for item in validate_convertible_debt(bond, rate, spread))


def test_convertible_components_limits_delta_and_cs01():
    rows = [
        *validate_convertible_limits(steps=64),
        *validate_convertible_greeks(steps=64),
    ]
    assert [row.status for row in rows] == ["PASS"] * len(rows)
    assert {"component_sum", "zero_conversion_ratio"}.issubset(
        {row.reference_methodology.split(":", 1)[0] for row in rows}
    )
    assert {"delta", "cs01"} == {
        row.reference_methodology.split(":", 1)[0]
        for row in rows
        if row.test_category == "greeks"
    }


def test_convertible_quantlib_or_explicit_unavailability():
    row = validate_convertible_quantlib(steps=128)
    assert row.status in {"PASS", "UNAVAILABLE"}
    if row.status == "PASS":
        assert row.reference_result > 0.0
        assert row.absolute_error <= row.absolute_tolerance


def test_convertible_fast_fixture_is_registerable():
    rows = run_convertible_validations()
    assert rows and all(row.status in {"PASS", "UNAVAILABLE"} for row in rows)
