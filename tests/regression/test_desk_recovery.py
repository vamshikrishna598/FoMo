from types import SimpleNamespace

import pandas as pd
import pytest

from derivpricing.analytics import implied_vol
from derivpricing.marketdata.resolution import create_demo_snapshot


def test_empty_and_malformed_chains():
    def build(frame):
        return implied_vol.volEngine("X", spot=100, option_chain=frame, dividend_yield=0)

    empty = build(pd.DataFrame())
    assert empty.vols_df.empty
    assert empty.quote_funnel["volatility"]["retained_iv_observations"] == 0
    with pytest.raises(ValueError, match="missing required columns"):
        build(pd.DataFrame([{"strike": 100}]))


@pytest.mark.parametrize("failures", [1, 2, 100])
def test_svi_expiry_retry_and_isolation(monkeypatch, failures):
    engine = create_demo_snapshot("DEMO").vol_engine
    original = implied_vol.least_squares
    calls = []

    def solve(*args, **kwargs):
        calls.append(1)
        if len(calls) <= failures:
            return SimpleNamespace(success=False, message="evaluation limit")
        return original(*args, **kwargs)

    monkeypatch.setattr(implied_vol, "least_squares", solve)
    if failures == 1:
        assert engine.calibrate_svi().days.tolist() == [30, 90, 180]
        assert not engine.svi_failures
    elif failures == 2:
        with pytest.warns(RuntimeWarning, match="excluded 30 days"):
            assert engine.calibrate_svi().days.tolist() == [90, 180]
        assert engine.svi_failures == {30: "evaluation limit"}
        assert engine.get_svi_iv(100, engine.spot) > 0
    else:
        with pytest.warns(RuntimeWarning), pytest.raises(ValueError, match="SVI unavailable"):
            engine.calibrate_svi()
        assert engine.svi_params is None


def test_smile_query_and_surface(monkeypatch):
    from fastapi.testclient import TestClient

    from fomo_ui.app import app
    from fomo_ui.volatility import api

    market = create_demo_snapshot("DEMO")
    monkeypatch.setattr(api.volatility_snapshots, "get", lambda *args, **kwargs: market)
    client = TestClient(app)
    for model in ("linear", "svi"):
        response = client.get(f"/api/volatility/smile?ticker=DEMO&days=30&model={model}")
        assert response.status_code == 200, response.text
        assert any(v for v in response.json()["traces"][1]["y"])
    surface = client.post("/api/volatility/surface?ticker=DEMO", json={"model": "svi"})
    assert surface.status_code == 200, surface.text
    assert any(x["volatility"] for x in surface.json()["grid"])


def test_joint_demo_vol_shock_is_market_risk():
    from derivpricing.pnl.demo import run_demo_case

    case = run_demo_case(3)
    assert case["lifecycle_pnl"] == 0
    factors = case["shapley"]["factors"]
    assert factors["vol"] > 0 > factors["spot"]
    assert sum(factors.values()) == pytest.approx(case["economic_pnl"])


def test_single_expiry_smile_uses_own_support():
    from fomo_ui.volatility.surface import coordinates

    engine = create_demo_snapshot("DEMO").vol_engine
    frame = engine.vols_df
    engine.vols_df = frame[(frame.days == 30) | (frame.log_moneyness.abs() < 0.12)]
    grid = coordinates(engine, days=[30], points_per_smile=21)
    k = frame.loc[frame.days == 30, "log_moneyness"]
    assert grid[0][2] == pytest.approx(k.min())
    assert grid[-1][2] == pytest.approx(k.max())


def test_svi_surface_has_expiry_specific_wings_and_fit_stats(monkeypatch):
    import numpy as np

    from fomo_ui.volatility import api

    market = create_demo_snapshot("DEMO")
    frame = market.vols_df
    frame = frame.drop(frame[frame.days == 30].index[0])
    market.vol_engine.vols_df = market.vols_df = frame
    monkeypatch.setattr(api.volatility_snapshots, "get", lambda *a, **kw: market)
    grid = api.surfaces("DEMO", {"model": "svi", "points_per_smile": 7})["grid"]
    assert len(grid) == 21
    for day, quotes in frame.groupby("days"):
        row = [v for v in grid if v["days"] == day]
        assert row[0]["log_moneyness"] == pytest.approx(quotes.log_moneyness.min())
        for point in row:
            assert point["volatility"] == pytest.approx(
                market.vol_engine.get_svi_iv(day, point["strike"])
            )
        fit = api.smile("DEMO", [day])["metrics"][0]["fit"]
        residuals = [market.vol_engine.get_svi_iv(day, q.strike) - q.iv_mid
                     for q in quotes.itertuples()]
        assert fit["surface_rmse"] == pytest.approx(100 * np.sqrt(np.mean(np.square(residuals))))


def test_autocall_carry_uses_final_observation():
    from math import exp

    from fomo_ui.autocallable import analyse

    ticket = dict(tickers=["DEMO"], observation_days=[90, 180, 270, 365],
                  coupon=0.02, vols=[0.3], include_greeks=False)
    inputs = analyse(ticket, markets={"DEMO": create_demo_snapshot("DEMO")})["inputs"]
    assert inputs["discount_factor"] == pytest.approx(exp(-inputs["rate"]))
    assert inputs["forwards"][0] == pytest.approx(100 * exp(inputs["rate"]))


def test_svi_calendar_conflict_diagnostic():
    engine = create_demo_snapshot("DEMO").vol_engine
    frame = engine.vols_df
    frame.loc[frame.days == 30, "iv_mid"] = 0.50
    frame.loc[frame.days == 90, "iv_mid"] = 0.20
    engine.calibrate_svi()
    stats = engine.svi_fit_stats[90]
    conflict = stats["largest_pre_refit_conflict"]
    assert stats["calendar_refit"]
    assert conflict["prior_days"] == 30
    assert conflict["variance_gap"] == pytest.approx((30 * .5**2 - 90 * .2**2) / 365, abs=1e-6)
    assert stats["surface_rmse"] > stats["standalone_rmse"]


def test_svi_isolated_wing_needs_both_flags_and_preserves_chain():
    import numpy as np

    engine = create_demo_snapshot("DEMO").vol_engine
    wing = engine.vols_df.iloc[[0]].copy()
    wing["log_moneyness"] = -1.5
    wing["strike"] = wing.forward * np.exp(-1.5)
    wing["bid"] = .01
    wing["ask"] = 1.
    engine.vols_df = pd.concat([wing, engine.vols_df], ignore_index=True)
    original = engine.vols_df.copy()
    with pytest.warns(RuntimeWarning, match="isolated wide"):
        engine.calibrate_svi()
    assert len(engine.svi_exclusions) == 1
    assert engine.svi_fit_stats[30]["quotes"] == len(original[original.days == 30]) - 1
    assert engine.get_svi_iv(30, wing.strike.iloc[0]) is None
    pd.testing.assert_frame_equal(engine.vols_df, original)
    engine.calibrate_svi(screen_wings=False)
    assert engine.svi_exclusions == []
    engine.vols_df.loc[0, "bid"] = .95
    assert not engine._isolated_wings()
