import pytest

from derivpricing.validation.digital_options import validate_quantlib_benchmark
from phase2b_validation.independent_audit import (
    audit_asian_basket,
    audit_autocallable,
    audit_crr,
    audit_digital,
    run,
)


def test_phase2b_extended_audit_has_no_unexplained_failures():
    rows = run()
    assert {row.status for row in rows} <= {"PASS", "REVIEW", "SKIPPED", "UNAVAILABLE"}
    assert any(row.product == "CRR convergence" for row in rows)
    assert any(row.product == "Autocallable" for row in rows)


def test_phase2b_original_crr_failures_and_recovery_are_explicit():
    rows = audit_crr()
    raw = {row.case: row for row in rows if row.case.startswith("raw ")}
    assert raw["raw 100"].absolute_error == pytest.approx(0.0244221555042)
    assert raw["raw 1000"].absolute_error == pytest.approx(0.0024450039834)
    assert raw["raw 100"].status == "REVIEW"
    assert raw["raw 1000"].status == "REVIEW"
    assert next(row for row in rows if row.case.startswith("adjacent 100/")).status == "PASS"
    assert next(row for row in rows if row.case.startswith("adaptive ")).status == "PASS"
    assert next(row for row in rows if row.case == "production default").status == "PASS"


def test_phase2b_paired_statistical_benchmarks_pass():
    assert all(row.status == "PASS" for row in audit_asian_basket())
    assert all(row.status == "PASS" for row in audit_autocallable())


def test_phase2b_digital_quantlib_payoff_fallback_and_near_strike():
    assert all(row.status == "PASS" for row in audit_digital())
    rows = validate_quantlib_benchmark()
    assert len(rows) == 4
    assert all(row.status == "PASS" for row in rows)
    assert any("CashOrNothingPayoff" in row.reference_methodology for row in rows)
