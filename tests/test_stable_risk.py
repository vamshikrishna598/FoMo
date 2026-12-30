"""External reference cases and seed independence for two-name sensitivities."""

import pytest

from derivpricing.instruments.equity import Autocallable, BasketOption

CORR = [[1, 0.4], [0.4, 1]]
Q = [0.01, 0.02]


@pytest.mark.parametrize(
    "vol,expected",
    [
        (0.2, (-0.049365, -0.115029)),
        (0.3, (-0.13049, -0.105034)),
    ],
)
def test_note_common_shock_reference(vol, expected):
    # Independently integrated first-period common shock + scrambled Sobol.
    note = Autocallable((100.0, 100.0), (90, 180, 270, 365), 0.02)
    args = ([100.0, 100.0], 0.04, [vol, 0.25], CORR, Q)
    a = note.greeks(*args, seed=42)
    b = note.greeks(*args, seed=98)
    assert a == b
    assert a["gamma"] == pytest.approx(expected, rel=0.05)
    if vol == 0.2:
        assert a["delta"] == pytest.approx([0.123143, 1.019368], rel=0.01)
        assert a["vega"] == pytest.approx([-1.00909, -2.408793], rel=0.01)


def test_arithmetic_basket_gamma_and_parity():
    # Conditional integration on the second asset, 96 Gauss-Hermite nodes.
    args = ([100.0, 100.0], 0.04, [0.30, 0.25], CORR, Q)
    put = BasketOption(105.0, 180, "put", (0.5, 0.5))
    call = BasketOption(105.0, 180, "call", (0.5, 0.5))
    result = put.greeks(*args)
    assert result["gamma"][0] == pytest.approx(0.006156, rel=0.01)
    assert put.greeks(*args, seed=3) == result
    assert call.greeks(*args)["gamma"] == pytest.approx(result["gamma"], abs=1e-9)


def test_grid_rejects_invalid_market():
    note = Autocallable((100.0, 100.0), (90, 180, 270, 365), 0.02)
    with pytest.raises(ValueError):
        note.greeks([100.0, 100.0], 0.04, [0.2, 0.25], [[1, 2], [2, 1]])
