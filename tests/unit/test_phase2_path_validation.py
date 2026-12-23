import pytest

from derivpricing.validation.path_products import (
    run_validations,
    validate_asian,
    validate_barrier,
    validate_basket,
    validate_lookback,
    validate_variance_swap,
)
from derivpricing.validation.schema import ValidationResult


@pytest.mark.parametrize(
    "validator",
    [
        validate_asian,
        validate_barrier,
        validate_lookback,
        validate_basket,
        validate_variance_swap,
    ],
)
def test_phase2_path_validator_has_no_failing_rows(validator):
    rows = validator()
    assert rows
    assert all(isinstance(row, ValidationResult) for row in rows)
    assert {row.status for row in rows} <= {"PASS"}


def test_phase2_registry_entry_point_covers_requested_products():
    rows = run_validations()
    assert {row.instrument for row in rows} == {
        "Asian",
        "Barrier",
        "Lookback",
        "Basket",
        "Variance Swap",
    }
    assert all(row.status == "PASS" for row in rows)


def test_phase2_barrier_covers_every_parity_direction_side():
    rows = validate_barrier()
    cases = {
        (
            row.input_parameters["direction"],
            row.input_parameters["option_type"],
        )
        for row in rows
    }
    assert cases == {
        ("down", "call"),
        ("down", "put"),
        ("up", "call"),
        ("up", "put"),
    }


def test_phase2_variance_rows_cover_units_lifecycle_and_strip():
    rows = validate_variance_swap(paths=8_000)
    categories = {row.test_category for row in rows}
    engines = {row.pricing_engine for row in rows}
    assert {"lifecycle", "price", "convergence"} <= categories
    assert {"payoff", "OTM strip integration", "discrete fair variance"} <= engines
    assert all(row.status == "PASS" for row in rows)


def test_asian_duplicate_implementation_is_removed():
    from derivpricing.instruments.equity import asian

    assert asian.AsianOption.__module__ == "derivpricing.instruments.equity.asian"
    assert len([line for line in asian.__doc__.splitlines() if line]) == 1
