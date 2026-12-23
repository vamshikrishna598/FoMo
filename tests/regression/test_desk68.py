from pathlib import Path

import numpy as np
import pytest

from derivpricing.analytics.local_check import forward_call
from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from fomo_ui.european import check_reference
from fomo_ui.volatility.diagnostics import rejection_detail
from start_fomo import DESK_VERSION


def test_launcher_matches_checkout():
    root = Path(__file__).resolve().parents[2]
    index = (root / "src/fomo_ui/static/index.html").read_text(encoding="utf-8")
    assert f">{DESK_VERSION}<" in index


@pytest.mark.parametrize("price,se,reference,status", [
    (9.8699, .046825, 9.9006, "ok"),
    (10.3672, .042401, 10.3048, "ok"),
    (10.3127, .046073, 9.9006, "review"),
    (9.91, .001, 9.9006, "review"),
    (9.91, None, 9.9006, "ok"),
    (9.91, None, None, "review"),
])
def test_sampling_and_deterministic_limits(price, se, reference, status):
    row = dict(price=price, standard_error=se, vol_model="svi", status="ok")
    check_reference(row, reference, .02)
    assert row["status"] == status


def test_model_gap_is_not_hidden_by_mc_noise():
    detail = dict(local_pde=10.30, mesh_change=.001)
    row = dict(price=10.31, standard_error=.5, vol_model="local_vol",
               diagnostics=detail, status="ok")
    check_reference(row, 9.90, .02)
    assert row["status"] == "review"
    assert detail["simulation_minus_pde"] == pytest.approx(.01)
    assert detail["pde_minus_ticket_bsm"] == pytest.approx(.4)


def test_rejection_reason_preserves_codes():
    row = {"rejection_reasons": ["ZERO_BID", "CROSSED_MARKET"], "bid": 0}
    shown = rejection_detail(row)
    assert shown["reason"] == "zero bid, crossed market"
    assert shown["bid"] == 0 and "reason" not in row
    assert rejection_detail({})["reason"] == "Reason unavailable"


@pytest.mark.parametrize("strike", [90, 100, 110])
def test_local_forward_pde_flat_limit(strike):
    grids = [(np.linspace(-1, 1, 513), np.full(513, .25))]*124
    disc = np.exp(-.03*31/365)
    price = forward_call(grids, 31/365, 100/disc, strike, disc)
    expected = EuropeanOption(strike, 31, "call").price_bsm(100, .03, .25)
    assert price == pytest.approx(expected, abs=.0003)


def test_local_simulation_control_and_parity(monkeypatch):
    def flat(self, market, steps):
        for _ in range(steps):
            yield np.linspace(-1, 1, 513), np.full(513, .25)

    monkeypatch.setattr(EuropeanOption, "_local_grids", flat)
    prices = []
    for side in ("call", "put"):
        trade = EuropeanOption(99, 10, side)
        mc = trade._dynamic_mc(None, 100, None, 20000, 7, 1, rate=.03,
                               include_diagnostics=True)
        assert mc.diagnostics["actual_steps"] == 40
        assert mc.diagnostics["wing_path_fraction"] == 0
        assert abs(mc.price - mc.diagnostics["local_pde"]) < 4*mc.standard_error
        prices.append(mc.price)
    assert prices[0] - prices[1] == pytest.approx(np.exp(-.03*10/365))
