from derivpricing.validation.digital_options import (
    run_validations,
    validate_bsm_references,
    validate_cash_and_asset_identities,
    validate_quantlib_benchmark,
)
from derivpricing.validation.option_references import digital_bsm


def test_digital_cash_asset_references_and_parity():
    rows = validate_bsm_references()
    assert len(rows) == 4
    assert all(row.status == "PASS" for row in rows)
    identities = validate_cash_and_asset_identities()
    assert len(identities) == 4
    assert all(row.status == "PASS" for row in identities)


def test_digital_spread_mc_and_zero_vol():
    rows = run_validations()
    spread = [
        row for row in rows
        if row.pricing_engine in {"centered_vanilla_spread", "digital_spread_convergence_policy"}
    ]
    assert len(spread) == 6 and all(row.status == "PASS" for row in spread)
    zero_vol = [
        row for row in rows
        if row.pricing_engine == "analytic_digital"
        and "audit_findings" in row.metadata
    ]
    assert len(zero_vol) == 4 and all(row.status == "PASS" for row in zero_vol)
    mc = [row for row in rows if row.pricing_engine == "monte_carlo_exact_terminal"]
    assert len(mc) == 1 and mc[0].confidence_interval is not None


def test_quantlib_digital_engine_absence_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        "derivpricing.validation.digital_options.quantlib_digital",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AttributeError()),
    )
    rows = validate_quantlib_benchmark()
    assert len(rows) == 4 and all(row.status == "UNAVAILABLE" for row in rows)


def test_independent_digital_reference_is_formula_only():
    assert digital_bsm(100, 100, 0.03, 0.25, 90, "call", "cash", 1, 0.01) > 0
