from derivpricing.validation.greeks import run_validations
from derivpricing.validation.schema import ValidationResult


def test_centralized_greek_validation_covers_ten_instruments():
    rows = run_validations()
    assert all(isinstance(row, ValidationResult) for row in rows)
    assert {row.instrument for row in rows} == {
        "european",
        "american",
        "digital",
        "asian",
        "barrier",
        "lookback",
        "basket",
        "variance_swap",
        "autocallable",
        "convertible_bond",
    }
    assert all(row.status == "PASS" for row in rows)
    assert all(row.test_category == "greeks" for row in rows)
