import math

import numpy as np
import pandas as pd
import pytest

from derivpricing.marketdata.snapshot import MarketSnapshot  # noqa: E402
from derivpricing.models.black_scholes import BlackScholesModel  # noqa: E402
from fomo_ui.volatility import (  # noqa: E402
    calibration_summary,
    dupire_summary,
    evaluate_playground,
    heston_summary,
    holdout_validation,
    smile_traces,
    surface_grid,
    term_structure_traces,
)


def flat_snapshot():
    spot, rate, dividend, volatility = 100.0, 0.03, 0.01, 0.20
    rows = []
    for days in (30, 90, 180):
        time = days / 365
        forward = spot * math.exp((rate - dividend) * time)
        for moneyness in np.linspace(-0.2, 0.2, 7):
            strike = float(forward * math.exp(moneyness))
            option_type = "put" if strike < forward else "call"
            model = BlackScholesModel(
                spot,
                strike,
                rate,
                volatility,
                time,
                dividend_yield=dividend,
            )
            mid = model.BSM_put() if option_type == "put" else model.BSM_call()
            rows.append(
                {
                    "days": days,
                    "expiry": pd.Timestamp("2027-01-01") + pd.Timedelta(days=days),
                    "strike": strike,
                    "mid": mid,
                    "bid": mid - 0.02,
                    "ask": mid + 0.02,
                    "option_type": option_type,
                }
            )
    return MarketSnapshot(
        "TEST",
        spot=spot,
        option_chain=pd.DataFrame(rows),
        rate_curve={"1M": rate, "1Y": rate},
        dividend_yield=dividend,
        as_of="2026-01-01",
    )


def test_svi_summary_is_lazy_and_does_not_mutate_snapshot(monkeypatch):
    market = flat_snapshot()
    original_quotes = market.vol_engine.vols_df.copy(deep=True)

    def unexpected_heston(self, **kwargs):
        raise AssertionError("SVI summary calibrated Heston")

    monkeypatch.setattr(type(market.vol_engine), "calibrate_heston", unexpected_heston)
    result = calibration_summary(
        market,
        {
            "model": "svi",
            "include_grid": True,
            "days": [90],
            "log_moneyness": [-0.1, 0.0, 0.1],
        },
    )

    assert result["model"] == "svi"
    assert result["snapshot"]["ticker"] == "TEST"
    assert result["metrics"]["iv_rmse_pts"] < 1e-6
    assert len(result["grid"]) == 3
    assert market.vol_engine.svi_params is None
    pd.testing.assert_frame_equal(market.vol_engine.vols_df, original_quotes)


def test_grid_smile_term_and_playground_are_isolated():
    market = flat_snapshot()
    original_quotes = market.vol_engine.vols_df.copy(deep=True)

    grid = surface_grid(
        market,
        "svi",
        days=[90],
        log_moneyness=[-0.1, 0.0, 0.1],
    )
    smiles = smile_traces(market, "svi", days=[90], points=5)
    term = term_structure_traces(market, "svi", days=[30, 90, 180])
    played = evaluate_playground(
        market,
        model="svi",
        parameters={
            "a": 0.20**2 * 90 / 365,
            "b": 0.0,
            "rho": 0.0,
            "m": 0.0,
            "sigma": 0.1,
        },
        days=[90],
        log_moneyness=[-0.1, 0.0, 0.1],
    )

    assert [row["volatility"] for row in grid] == pytest.approx([0.2] * 3, abs=1e-7)
    assert len(smiles) == 2 and smiles[0]["model"] == "observed"
    assert len(term) == 1 and term[0]["x"] == [30.0, 90.0, 180.0]
    assert [row["volatility"] for row in played["rows"]] == pytest.approx(
        [0.2] * 3, abs=1e-12
    )
    assert market.vol_engine.svi_params is None
    pd.testing.assert_frame_equal(market.vol_engine.vols_df, original_quotes)


def test_dupire_summary_and_svi_holdout_are_deterministic():
    market = flat_snapshot()
    local = dupire_summary(
        market,
        days=[90],
        log_moneyness=[-0.1, 0.0, 0.1],
    )
    held = holdout_validation(market, "svi", holdout_days=[90])

    assert local["metrics"]["valid_points"] == 3
    assert local["metrics"]["mean"] == pytest.approx(0.2, abs=1e-7)
    assert held["runs"][0]["status"] == "ok"
    assert held["runs"][0]["metrics"]["count"] == 7
    assert held["runs"][0]["metrics"]["iv_rmse_pts"] < 1e-6
    assert market.vol_engine.svi_params is None


def test_dupire_summary_tolerance_changes_grid_acceptance():
    market = flat_snapshot()

    strict = dupire_summary(
        market,
        tolerance=2.0,
        days=[90],
        log_moneyness=[-0.1, 0.0, 0.1],
    )
    relaxed = dupire_summary(
        market,
        tolerance=0.0,
        days=[90],
        log_moneyness=[-0.1, 0.0, 0.1],
    )

    assert strict["metrics"]["tolerance"] == 2.0
    assert relaxed["metrics"]["tolerance"] == 0.0
    assert strict["metrics"]["failed_points"] > relaxed["metrics"]["failed_points"]


def test_heston_summary_and_holdout_use_cloned_fit(monkeypatch):
    market = flat_snapshot()
    parameters = {
        "v0": 0.04,
        "kappa": 2.0,
        "theta": 0.04,
        "xi": 0.3,
        "rho": -0.5,
    }

    def deterministic_calibration(self, **kwargs):
        fit = self.vols_df.copy()
        fit["model_iv"] = fit["iv_mid"]
        fit["sample"] = np.where(
            fit["days"] == kwargs.get("holdout_day"), "holdout", "fit"
        )
        fit["model_price"] = fit["mid"]
        fit["error_vol_pts"] = 0.0
        fit["inside"] = True
        fit["price_error"] = 0.0
        self.heston_params = dict(parameters)
        self.heston_fit = fit
        self.heston_checks = {
            "converged": True,
            "holdout_iv_rmse_pts": 0.0,
            "holdout_inside_pct": 100.0,
        }
        self.heston_summary = fit.groupby("days").agg(
            sample=("sample", "first"),
            quotes=("strike", "size"),
            iv_rmse_pts=("error_vol_pts", "mean"),
            price_rmse=("price_error", "mean"),
        )
        self._heston_snapshot = self.vols_df
        return dict(parameters)

    monkeypatch.setattr(
        type(market.vol_engine), "calibrate_heston", deterministic_calibration
    )
    summary = heston_summary(market)
    validation = holdout_validation(
        market, "heston", holdout_days=[90], max_spread=0.5
    )

    assert summary["parameters"] == parameters
    assert summary["checks"]["converged"]
    assert summary["metrics"]["iv_rmse_pts"] == 0.0
    assert validation["runs"][0]["metrics"]["count"] == 7
    assert not hasattr(market.vol_engine, "heston_params")
    assert not hasattr(market.vol_engine, "heston_fit")


def test_playground_parameter_validation():
    market = flat_snapshot()
    with pytest.raises(ValueError, match="must contain"):
        evaluate_playground(
            market,
            model="heston",
            parameters={"v0": 0.04},
            days=[90],
        )
