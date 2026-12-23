from math import isclose

import pytest

from derivpricing.engines.analytic.black_scholes import BlackScholesEngine
from derivpricing.instruments.equity.vanilla import EuropeanCall, EuropeanPut
from derivpricing.models.black_scholes import BlackScholesModel


@pytest.fixture
def model() -> BlackScholesModel:
    return BlackScholesModel(spot=100.0, rate=0.05, volatility=0.20)


def test_black_scholes_benchmark_prices(model: BlackScholesModel) -> None:
    engine = BlackScholesEngine()

    assert isclose(engine.price(EuropeanCall(100.0, 1.0), model), 10.4505835722, abs_tol=1e-9)
    assert isclose(engine.price(EuropeanPut(100.0, 1.0), model), 5.5735260223, abs_tol=1e-9)


def test_expiry_payoff(model: BlackScholesModel) -> None:
    engine = BlackScholesEngine()

    assert engine.price(EuropeanCall(100.0, 0.0), model) == 0.0
    assert engine.price(EuropeanPut(90.0, 0.0), model) == 0.0


def test_zero_volatility_is_discounted_intrinsic_forward_value() -> None:
    model = BlackScholesModel(spot=100.0, rate=0.05, volatility=0.0)
    option = EuropeanCall(strike=100.0, expiry=1.0)

    assert isclose(BlackScholesEngine().price(option, model), 4.8770575499, abs_tol=1e-9)


def test_inputs_are_validated() -> None:
    with pytest.raises(ValueError, match="strike"):
        EuropeanCall(strike=0.0, expiry=1.0)
    with pytest.raises(ValueError, match="volatility"):
        BlackScholesModel(spot=100.0, rate=0.05, volatility=-0.1)
