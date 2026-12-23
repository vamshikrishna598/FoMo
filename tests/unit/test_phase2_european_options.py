import inspect
from math import exp

import pytest

from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from derivpricing.validation.european_options import (
    CRR_STEPS,
    run_validations,
    validate_bsm_reference,
    validate_crr_convergence,
    validate_implied_volatility,
    validate_monte_carlo_statistics,
)
from derivpricing.validation.option_references import european_bsm
from derivpricing.validation.schema import ValidationResult


def test_independent_bsm_reference_does_not_call_production(monkeypatch):
    monkeypatch.setattr(
        EuropeanOption,
        "price_bsm",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError()),
    )
    assert european_bsm(100, 100, 0.03, 0.25, 365, "call", 0.01) > 0
    source = inspect.getsource(european_bsm)
    assert "price_bsm" not in source and "derivpricing" not in source


def test_european_analytic_iv_and_parity_are_strong_references():
    results = run_validations()
    strong = [
        row
        for row in results
        if row.pricing_engine in {"analytic_bsm", "implied_volatility"}
        and row.status != "UNAVAILABLE"
    ]
    assert strong and all(row.status == "PASS" for row in strong)
    assert all(isinstance(row, ValidationResult) for row in results)
    assert not any(
        row.status == "REVIEW"
        for row in results
        if "A-012" in row.metadata.get("audit_findings", [])
        or "A-013" in row.metadata.get("audit_findings", [])
    )
    assert any(row.pricing_engine == "implied_volatility_price_residual" for row in results)


def test_crr_reports_every_raw_resolution_and_obeys_policy():
    rows = validate_crr_convergence()
    raw = [row for row in rows if row.pricing_engine == "crr_binomial"]
    assert [row.numerical_resolution["steps"] for row in raw] == list(CRR_STEPS)
    assert all(row.metadata["raw_absolute_error"] == row.absolute_error for row in raw)
    assert all(row.status == "PASS" for row in raw)
    assert raw[-1].absolute_error < raw[-2].absolute_error
    assert rows[-1].status == "PASS"


def test_pde_and_mc_convergence_statistics():
    rows = run_validations()
    pde = [
        row for row in rows
        if row.pricing_engine == "crank_nicolson_pde"
    ]
    assert len(pde) == 4 and all(row.status == "PASS" for row in pde)
    mc = [row for row in rows if "monte_carlo" in row.pricing_engine]
    assert all(row.standard_error is not None for row in mc[:3])
    assert all(row.confidence_interval is not None for row in mc[:3])
    assert all(row.status == "PASS" for row in mc)
    assert mc[4].production_result < 1.0


def test_public_validators_do_not_require_market_data():
    assert validate_bsm_reference()
    assert validate_implied_volatility()
    assert validate_monte_carlo_statistics()


@pytest.mark.parametrize("vol", [0.0, 0.01, 1.5])
def test_independent_reference_zero_and_extreme_vol(vol):
    value = european_bsm(100, 100, 0.03, vol, 365, "put", 0.01)
    assert value >= 0
    assert value <= 100 * exp(-0.03)
