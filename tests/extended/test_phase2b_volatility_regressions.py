from types import SimpleNamespace

import pytest

from derivpricing.instruments.equity.EuropeanOption import EuropeanOption


def _heston_market(*, dividend_yield: float):
    parameters = {
        "v0": 0.04,
        "kappa": 2.0,
        "theta": 0.04,
        "xi": 0.0001,
        "rho": -0.5,
    }
    return SimpleNamespace(
        ticker="PHASE2B",
        spot=100.0,
        heston_params=parameters,
        get_rate=lambda _days: 0.03,
        get_dividend_yield=lambda _days: dividend_yield,
        get_forward=lambda _days: None,
        get_heston_params=lambda: parameters,
        calibrate_heston=lambda: parameters,
    )


def test_dynamic_heston_mc_uses_risk_free_discounting_with_dividends():
    market = _heston_market(dividend_yield=0.05)
    option = EuropeanOption(105.0, 365, "call")

    analytical = option.price(
        market=market,
        vol_model="heston",
        engine="fourier",
    )
    simulated = option.price(
        market=market,
        vol_model="heston",
        engine="mc",
        paths=500_000,
        steps_per_day=1,
        seed=7,
        return_result=True,
    )

    assert simulated.price == pytest.approx(analytical, abs=4 * simulated.standard_error)
