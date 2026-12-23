from derivpricing.validation.american_options import (
    run_validations,
    validate_early_exercise_identities,
    validate_quantlib_benchmark,
)
from derivpricing.validation.option_references import deterministic_american
from derivpricing.validation.schema import ValidationResult


def test_american_early_exercise_identities_and_zero_vol_reference():
    rows = validate_early_exercise_identities()
    assert len(rows) == 4
    assert all(row.status == "PASS" for row in rows)
    zero_vol = [row for row in rows if row.pricing_engine == "crr_zero_vol"]
    assert all(
        row.reference_result
        == deterministic_american(
            100, 100, 0.03, 365, row.metadata["option_type"], 0.01
        )
        for row in zero_vol
    )


def test_american_quantlib_and_tree_engines():
    rows = run_validations()
    available = [row for row in rows if row.status != "UNAVAILABLE"]
    assert available and all(row.status == "PASS" for row in available)
    assert all(isinstance(row, ValidationResult) for row in rows)
    pde = [row for row in rows if row.pricing_engine == "red_black_psor_pde"]
    assert [row.numerical_resolution["space_steps"] for row in pde] == [300, 600, 900]
    assert all(row.absolute_error <= row.absolute_tolerance for row in pde)


def test_american_quantlib_missing_dependency_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        "derivpricing.validation.american_options.quantlib_american",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ImportError()),
    )
    assert validate_quantlib_benchmark().status == "UNAVAILABLE"
