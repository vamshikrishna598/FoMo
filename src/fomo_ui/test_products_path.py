"""Path-product adapter tests."""

from unittest.mock import patch

from pytest import approx

from derivpricing.instruments.equity.barrier import BarrierOption
from derivpricing.instruments.equity.lookback import LookbackOption

from . import barrier, lookback

MANUAL = {
    "spot": 100.0,
    "rate": 0.04,
    "dividend_yield": 0.01,
    "vol": 0.25,
}
NUMERICAL = {
    "paths": 200,
    "analytics_paths": 100,
    "steps": 4,
    "seed": 7,
}


def barrier_ticket(**changes):
    values = {
        "ticker": "TEST",
        "strike": 100,
        "days": 30,
        "option_type": "call",
        "barrier": 90,
        "barrier_type": "down_out",
        "already_hit": False,
        "manual": MANUAL,
        "numerical": NUMERICAL,
    }
    values.update(changes)
    return barrier.Ticket(**values)


def lookback_ticket(**changes):
    values = {
        "ticker": "TEST",
        "strike": 100,
        "days": 30,
        "option_type": "call",
        "historical_extreme": 105,
        "manual": MANUAL,
        "numerical": NUMERICAL,
    }
    values.update(changes)
    return lookback.Ticket(**values)


def test_barrier_uses_source_price_greeks_chart_and_bridge_analytics():
    ticket = barrier_ticket()
    result = barrier.analyse(ticket)
    trade = BarrierOption(100, 30, "call", 90, "down_out", False)

    assert result["price"] == approx(
        trade.price_analytic(100, 0.04, 0.25, 0.01)
    )
    assert result["greeks"] == approx(
        trade.greeks(100, 0.04, 0.25, 0.01)
    )
    assert result["history"]["status"] == "known"
    assert result["engine"] == "analytic"
    assert result["monitoring"] == "continuous"
    assert set(result["bridge_analytics"]) >= {
        "analytic_continuous",
        "brownian_bridge",
        "discrete_observation",
    }
    assert len(result["curve"]["0.0"]) == 121
    assert result["validation"]["pricing_available"]


def test_barrier_missing_touch_history_is_explicitly_unknown():
    result = barrier.analyse(barrier_ticket(already_hit=None))

    assert result["price"] is None
    assert result["greeks"] is None
    assert result["pricing_status"] == "unknown_history"
    assert result["history"] == {
        "status": "unknown",
        "available": False,
        "source": "absent",
        "already_hit": None,
        "current_observation_hits": False,
        "state": None,
    }
    assert result["scenarios"].keys() == {"not_touched", "touched"}
    assert result["validation"]["history_status"] == "unknown"


def test_barrier_current_trigger_resolves_state_without_claiming_history():
    result = barrier.analyse(
        barrier_ticket(
            manual={**MANUAL, "spot": 89},
            already_hit=None,
        )
    )

    assert result["pricing_status"] == "ok"
    assert result["price"] == 0
    assert result["history"]["status"] == "known_from_current_observation"
    assert result["history"]["already_hit"] is None
    assert result["history"]["state"] is True


def test_barrier_mc_discrete_selection_uses_discrete_price():
    ticket = barrier_ticket(
        engine="mc",
        monitoring="discrete",
        numerical=NUMERICAL,
    )
    result = barrier.analyse(ticket)
    expected = BarrierOption(
        100, 30, "call", 90, "down_out", False
    ).price_mc(
        100,
        0.04,
        0.25,
        200,
        7,
        4,
        0.01,
        False,
    )

    assert result["price"] == approx(expected.price)
    assert result["standard_error"] == approx(expected.standard_error)
    assert result["monitoring"] == "discrete"
    assert result["bridge_analytics"]["selected_monitoring"] == "discrete"


class FakeMarket:
    ticker = "TEST"
    spot = 98.0
    as_of = "2026-12-21"
    quote_timestamps = {"spot": "fixture"}
    data_sources = {
        "spot": "fixture",
        "rate": "fixture",
        "dividend_yield": "fixture",
    }

    def __init__(self):
        self.resolved_market_inputs = {}

    def get_rate(self, days):
        return 0.03

    def get_dividend_yield(self, days):
        return 0.02

    def get_iv(self, strike, days, model, option_type):
        return 0.22


def test_barrier_market_overrides_are_resolved_and_reported():
    market = FakeMarket()
    ticket = barrier.Ticket(
        ticker="TEST",
        strike=100,
        days=30,
        option_type="call",
        barrier=90,
        already_hit=False,
        vol_model="svi",
        overrides={
            "spot": 101,
            "rate": 0.045,
            "dividend_yield": 0.0,
            "vol": 0.3,
        },
        numerical=NUMERICAL,
    )
    with patch("fomo_ui.barrier.snapshot", return_value=(market, "fixture")):
        result = barrier.analyse(ticket)

    assert result["inputs"] == {
        "spot": 101,
        "rate": 0.045,
        "dividend_yield": 0.0,
        "vol": 0.3,
    }
    assert result["sources"]["spot"]["source"] == "manual_override"
    assert result["sources"]["rate"]["source"] == "manual_override"
    assert result["sources"]["dividend_yield"]["source"] == "manual_override"
    assert result["sources"]["volatility"]["source"] == "manual_override"


def test_lookback_uses_actual_price_greeks_and_historical_extreme():
    ticket = lookback_ticket()
    result = lookback.analyse(ticket)
    trade = LookbackOption(100, 30, "call", 105)

    assert result["price"] == approx(
        trade.price_analytic(100, 0.04, 0.25, 0.01)
    )
    assert result["greeks"] == approx(
        trade.greeks(100, 0.04, 0.25, 0.01)
    )
    assert result["history"] == {
        "status": "known",
        "available": True,
        "source": "user",
        "historical_extreme": 105,
        "extreme_kind": "high",
    }
    assert result["strike_style"] == "fixed"
    assert result["chart"]["status"] == "ok"
    assert len(result["curve"]["1.0"]) == 121
    assert all(
        row["historical_extreme"] >= 105
        for row in result["curve"]["0.0"]
    )


def test_lookback_missing_history_does_not_assume_todays_extreme():
    result = lookback.analyse(
        lookback_ticket(historical_extreme=None)
    )

    assert result["price"] is None
    assert result["greeks"] is None
    assert result["bridge_analytics"] is None
    assert result["curve"] == {}
    assert result["history"]["status"] == "unknown"
    assert result["history"]["historical_extreme"] is None
    assert result["chart"]["status"] == "unavailable"
    assert "Historical path extreme" in result["chart"]["reason"]


def test_floating_lookback_keeps_low_extreme_and_discrete_mc():
    ticket = lookback_ticket(
        strike=None,
        historical_extreme=95,
        engine="mc",
        monitoring="discrete",
    )
    result = lookback.analyse(ticket)
    expected = LookbackOption(None, 30, "call", 95).price_mc(
        100,
        0.04,
        0.25,
        200,
        7,
        4,
        0.01,
        False,
    )

    assert result["price"] == approx(expected.price)
    assert result["strike_style"] == "floating"
    assert result["history"]["extreme_kind"] == "low"
    assert result["monitoring"] == "discrete"


def test_lookback_market_overrides_are_resolved_and_reported():
    market = FakeMarket()
    ticket = lookback.Ticket(
        ticker="TEST",
        strike=None,
        days=30,
        option_type="call",
        historical_extreme=95,
        overrides={
            "spot": 101,
            "rate": 0.045,
            "dividend_yield": 0.0,
            "vol": 0.3,
        },
        numerical=NUMERICAL,
    )
    with patch("fomo_ui.lookback.snapshot", return_value=(market, "fixture")):
        result = lookback.analyse(ticket)

    assert result["inputs"]["spot"] == 101
    assert result["sources"]["spot"]["source"] == "manual_override"
    assert result["sources"]["volatility"]["source"] == "manual_override"
