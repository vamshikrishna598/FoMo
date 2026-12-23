from unittest.mock import patch

import pandas as pd
from fastapi.testclient import TestClient

from derivpricing.marketdata.snapshot import MarketSnapshot
from derivpricing.models.black_scholes import BlackScholesModel
from fomo_ui.app import app

client = TestClient(app)


def snapshot():
    rows = []
    for days in (30, 90):
        time = days / 365
        for moneyness in (0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3):
            spot = 100.0
            forward = spot * 1.03**time
            strike = forward * moneyness
            side = "put" if strike < forward else "call"
            model = BlackScholesModel(spot, strike, 0.03, 0.25, time)
            mid = model.BSM_put() if side == "put" else model.BSM_call()
            rows.append(
                {
                    "days": days,
                    "strike": strike,
                    "mid": mid,
                    "bid": max(mid - 0.05, 0.01),
                    "ask": mid + 0.05,
                    "option_type": side,
                    "expiry": pd.Timestamp("2030-01-01"),
                }
            )
    return MarketSnapshot(
        "TEST",
        spot=100,
        option_chain=pd.DataFrame(rows),
        rate_curve={"1M": .03, "1Y": .03},
        dividend_yield=0.0,
    )


def test_volatility_surface_and_diagnostics():
    market = snapshot()
    with patch(
        "fomo_ui.volatility.api.volatility_snapshots.get",
        return_value=market,
    ):
        surface = client.post(
            "/api/volatility/surface?ticker=TEST",
            json={"model": "svi", "points_per_smile": 7},
        )
        diagnostics = client.get(
            "/api/volatility/diagnostics?ticker=TEST"
        )
    assert surface.status_code == 200, surface.text
    assert diagnostics.status_code == 200, diagnostics.text
    assert surface.json()["observed"]
    assert diagnostics.json()["funnel"]


def test_heston_calibration_dispatch():
    market = snapshot()
    with patch(
        "fomo_ui.volatility.api.volatility_snapshots.get",
        return_value=market,
    ), patch(
        "fomo_ui.volatility.calibration.heston_summary",
        return_value={"model": "heston", "parameters": {}},
    ):
        response = client.post(
            "/api/volatility/calibration?ticker=TEST",
            json={"model": "heston", "include_grid": False},
        )
    assert response.status_code == 200, response.text
    assert response.json()["model"] == "heston"


def test_volatility_term_and_density():
    market = snapshot()
    with patch(
        "fomo_ui.volatility.api.volatility_snapshots.get",
        return_value=market,
    ):
        term = client.get("/api/volatility/term?ticker=TEST")
        density = client.get(
            "/api/volatility/density?ticker=TEST&days=30"
        )
    assert term.status_code == 200, term.text
    assert density.status_code == 200, density.text
    assert len(term.json()["forward_volatility_matrix"]) == 2
    assert density.json()["density_nonnegative"]


def test_archive_restore_endpoint_reports_network_free_mode():
    with patch(
        "fomo_ui.volatility.api.restore_snapshot",
        return_value={
            "snapshot": {"mode": "ARCHIVED", "id": "archived"},
            "diagnostics": {"warnings": []},
        },
    ):
        response = client.get("/api/volatility/archive/7")
    assert response.status_code == 200
    assert response.json()["snapshot"]["mode"] == "ARCHIVED"


def test_volatility_csv_export_is_real_csv_with_provenance():
    market = snapshot()
    with patch(
        "fomo_ui.volatility.api.volatility_snapshots.get",
        return_value=market,
    ):
        response = client.get(
            "/api/volatility/export?ticker=TEST&format=csv"
        )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "volatility.csv" in response.headers["content-disposition"]
    first = response.text.splitlines()[0]
    assert first.startswith("snapshot_id,ticker,mode")
    assert "strike_usd" in first
    assert "calibration_status" in first
    assert not response.text.lstrip().startswith(("{", "["))
