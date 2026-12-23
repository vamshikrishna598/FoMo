from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from derivpricing.validation.volatility.local_vol_pde import (
    benchmark_european_option,
    european_local_vol_pde,
    validate_boundary_stability,
)
from derivpricing.validation.volatility.svi import (
    adaptive_butterfly_minimum,
    adaptive_calendar_minimum,
    validate_svi_butterfly,
)


def _heston_market():
    parameters = {
        "v0": 0.04,
        "kappa": 2.0,
        "theta": 0.04,
        "xi": 0.60,
        "rho": -0.75,
    }
    return SimpleNamespace(
        ticker="PHASE5A",
        spot=100.0,
        heston_params=parameters,
        get_rate=lambda _days: 0.03,
        get_dividend_yield=lambda _days: 0.01,
        get_forward=lambda _days: None,
        get_heston_params=lambda: parameters,
        calibrate_heston=lambda: parameters,
    )


def test_heston_diagnostics_report_martingale_and_negative_proposals():
    option = EuropeanOption(105.0, 90, "call")
    with pytest.warns(RuntimeWarning, match="Coarse Heston"):
        result = option.price(
            market=_heston_market(),
            vol_model="heston",
            engine="mc",
            paths=5_000,
            steps_per_day=1,
            seed=123,
            return_result=True,
            heston_min_steps_per_year=1000,
            mc_diagnostics=True,
        )
    diagnostics = result.diagnostics
    assert diagnostics is not None
    assert diagnostics["scheme"].startswith("full_truncation")
    assert diagnostics["actual_steps"] == 90
    assert diagnostics["negative_variance_proposals"] > 0
    assert 0.0 < diagnostics["negative_variance_proposal_frequency"] < 1.0
    assert abs(diagnostics["terminal_stock_martingale"] - 1.0) <= (
        6.0 * diagnostics["martingale_standard_error"]
    )


def test_heston_qe_is_not_silently_substituted_for_investigated_scheme():
    with pytest.raises(ValueError, match="QE is not justified"):
        EuropeanOption(105.0, 90, "call").price(
            market=_heston_market(),
            vol_model="heston",
            engine="mc",
            paths=100,
            steps_per_day=1,
            heston_scheme="qe",
            return_result=True,
        )


def test_crr_raw_adjacent_and_adaptive_results_remain_distinct():
    option = EuropeanOption(100.0, 365, "call")
    reference = option.price_bsm(100.0, 0.03, 0.25, 0.01)
    raw = option.price_binomial(100.0, 0.03, 0.25, 100, 0.01)
    adjacent = option.price_crr_adjacent(100.0, 0.03, 0.25, 100, 0.01)
    adaptive = option.price_crr_adaptive(
        100.0, 0.03, 0.25, 1e-3, 0.01, initial_steps=100
    )

    assert raw == pytest.approx(10.7379724708330)
    assert abs(raw - reference) == pytest.approx(0.0244221555042)
    assert adjacent.raw_prices[100] == raw
    assert adjacent.price == pytest.approx(10.7620253319974)
    assert adaptive.method == "adaptive_richardson"
    assert adaptive.estimated_error <= 1e-3
    assert abs(adaptive.price - reference) < 1e-4


def test_local_vol_pde_constant_vol_matches_bsm_and_nested_domains():
    option = EuropeanOption(100.0, 365, "call")
    reference = option.price_bsm(100.0, 0.03, 0.20, 0.01)
    pde = european_local_vol_pde(
        100.0,
        100.0,
        1.0,
        "call",
        0.03,
        0.01,
        lambda _time, _spot: 0.20,
        space_steps=801,
        time_steps=400,
    )
    stability = validate_boundary_stability(
        100.0,
        100.0,
        1.0,
        "call",
        0.03,
        0.01,
        lambda _time, _spot: 0.20,
        space_steps=401,
        time_steps=200,
        tolerance=5e-3,
    )

    assert pde.price == pytest.approx(reference, abs=3e-3)
    assert pde.diagnostics["scheme"] == "rannacher"
    assert pde.diagnostics["spot_inside_domain"]
    assert stability["stable"]
    diagnostic = benchmark_european_option(
        option,
        100.0,
        0.03,
        0.01,
        lambda _time, _spot: 0.20,
        space_steps=201,
        time_steps=100,
    )
    assert diagnostic.price == pytest.approx(reference, abs=0.05)


def test_local_vol_pde_deterministic_time_dependent_rates_and_variance():
    def rate(time):
        return 0.02 + 0.01 * time

    def dividend(time):
        return 0.005 + 0.004 * time

    def volatility(time, spot):
        return (
            0.18
            + 0.02 * np.sqrt(max(time, 0.0))
            + 0.0002 * np.log(spot / 100.0) ** 2
        )
    cn = european_local_vol_pde(
        100.0, 105.0, 0.75, "put", rate, dividend, volatility,
        space_steps=401, time_steps=200, scheme="cn",
    )
    rannacher = european_local_vol_pde(
        100.0, 105.0, 0.75, "put", rate, dividend, volatility,
        space_steps=401, time_steps=200, scheme="rannacher",
    )
    assert cn.price > 0
    assert rannacher.price > 0
    assert abs(cn.price - rannacher.price) < 2e-3


def test_local_vol_pde_never_clips_nonpositive_local_volatility():
    with pytest.raises(ValueError, match="never clipped"):
        european_local_vol_pde(
            100.0,
            100.0,
            1.0,
            "call",
            0.03,
            0.01,
            lambda _time, _spot: -0.01,
            space_steps=51,
            time_steps=20,
        )


def test_svi_adaptive_search_finds_narrow_adversarial_butterfly_minimum():
    parameters = (
        0.0058712811170433905,
        0.7080852031321656,
        0.6972503547129965,
        -0.04121591895313337,
        0.0002806965000591129,
    )
    coarse_grid = np.linspace(-1.0, 1.0, 1001)
    a, b, rho, m, sigma = parameters
    x = coarse_grid - m
    root = np.hypot(x, sigma)
    w = a + b * (rho * x + root)
    dw = b * (rho + x / root)
    ddw = b * sigma**2 / root**3
    coarse_minimum = np.min(
        (1.0 - coarse_grid * dw / (2.0 * w)) ** 2
        - 0.25 * dw**2 * (1.0 / w + 0.25)
        + 0.5 * ddw
    )
    diagnostic = adaptive_butterfly_minimum(parameters, -1.0, 1.0)
    result = validate_svi_butterfly(parameters, -1.0, 1.0)

    assert diagnostic["minimum_g"] < coarse_minimum - 0.5
    assert diagnostic["location"] == pytest.approx(-0.0387614, abs=3e-5)
    assert result.status == "FAIL"


def test_svi_calendar_adaptive_search_includes_boundary_violation():
    earlier = (0.02, 0.0, 0.0, 0.0, 0.1)
    later = (0.019, 0.0, 0.0, 0.0, 0.1)
    diagnostic = adaptive_calendar_minimum(earlier, later, -0.5, 0.5)
    assert diagnostic["minimum_increment"] == pytest.approx(-0.001)
