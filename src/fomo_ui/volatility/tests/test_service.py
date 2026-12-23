from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from derivpricing.marketdata.quotes import YahooFinanceQuotes

from ..service import LazySnapshotService, quote_quality_stats


def frozen_snapshot(symbol="TEST"):
    raw = pd.DataFrame(
        [
            {
                "contractSymbol": "TEST260130C00100000",
                "option_type": "call",
                "strike": 100.0,
                "bid": 4.0,
                "ask": 4.2,
                "expiry": "2026-01-30",
                "volume": 8,
                "openInterest": 12,
            },
            {
                "contractSymbol": "TEST260130C00105000",
                "option_type": "call",
                "strike": 105.0,
                "bid": 0.0,
                "ask": 0.0,
                "expiry": "2026-01-30",
                "volume": 0,
                "openInterest": 0,
            },
            {
                "contractSymbol": "BAD",
                "option_type": "put",
                "strike": 95.0,
                "bid": 5.0,
                "ask": 5.0,
                "expiry": "2026-01-30",
                "volume": 1,
                "openInterest": 2,
            },
        ]
    )
    clean = raw.iloc[[0]].copy()
    clean["mid"] = 4.1
    return SimpleNamespace(
        ticker=symbol,
        spot=101.25,
        as_of=pd.Timestamp("2025-12-31"),
        raw_option_chain=raw,
        clean_option_chain=clean,
        option_chain=clean,
        vols_df=clean.assign(
            days=30,
            forward=101.5,
            iv_mid=0.25,
            log_moneyness=-0.005,
        ),
        rates_df=pd.DataFrame([{"1M": 0.04, "1Y": 0.04}]),
        dividend_yield=0.01,
        data_sources={
            "spot": "Yahoo Finance",
            "option_chain": "Yahoo Finance",
            "rates": "U.S. Treasury",
        },
        quote_timestamps={
            "spot": datetime(2025, 12, 31, 15, 0, tzinfo=timezone.utc),
            "option_chain": datetime(2025, 12, 31, 15, 0, tzinfo=timezone.utc),
        },
        vol_engine=SimpleNamespace(
            svi_params=pd.DataFrame(
                [{"days": 30, "a": 0.04, "b": 0.01, "rho": -0.2, "m": 0.0, "sigma": 0.3}]
            )
        ),
    )


def test_service_is_lazy_and_reuses_ttl_cache_then_refreshes():
    created = []
    now = [10.0]
    loaded_at = datetime(2025, 12, 31, 15, 1, tzinfo=timezone.utc)

    def build(symbol):
        created.append(symbol)
        return frozen_snapshot(symbol)

    service = LazySnapshotService(
        build,
        ttl_seconds=5,
        clock=lambda: now[0],
        utcnow=lambda: loaded_at,
    )
    assert created == []

    first, timestamp = service.load("test")
    second = service.get_snapshot("TEST")
    assert first is second
    assert timestamp == loaded_at.isoformat(timespec="seconds")
    assert created == ["TEST"]

    now[0] = 16.0
    refreshed = service.get("test")
    assert refreshed is not first
    assert created == ["TEST", "TEST"]


def test_failed_refresh_diagnostics_preserve_last_successful_cache_entry():
    calls = [0]
    successful = frozen_snapshot()

    def build(symbol):
        calls[0] += 1
        if calls[0] == 2:
            raise ValueError("vendor outage")
        return successful

    service = LazySnapshotService(build)
    first = service.get("TEST")
    with pytest.raises(ValueError, match="vendor outage"):
        service.get("TEST", refresh=True)

    assert service.cache["TEST"][1] is first
    assert service.failed_refresh_diagnostics["TEST"]["mode"] == "LIVE"


def test_quote_quality_and_summary_report_actual_frames_and_provenance():
    snapshot = frozen_snapshot()
    service = LazySnapshotService(lambda symbol: snapshot, clock=lambda: 20.0)
    summary = service.market_summary("TEST")

    assert summary["ticker"] == "TEST"
    assert summary["cache_hit"] is False
    assert summary["loaded_at"] is not None
    assert summary["data_sources"]["option_chain"] == "Yahoo Finance"
    assert summary["quote_timestamps"]["spot"] == "2025-12-31T15:00:00+00:00"
    assert summary["svi_parameter_rows"] == 1
    quality = summary["quote_quality"]
    assert quality["original"]["rows"] == 3
    assert quality["clean"]["rows"] == 1
    assert quality["original"]["positive_well_ordered_quotes"] == 1
    assert quality["original"]["crossed_or_locked_quotes"] == 2
    assert quality["removed_rows"] == 2
    assert quality["retention_ratio"] == pytest.approx(1 / 3)

    no_raw = frozen_snapshot()
    no_raw.raw_option_chain = None
    no_raw.option_chain.attrs = {}
    assert quote_quality_stats(no_raw)["original"] is None


def test_historical_prices_delegates_exactly_and_does_not_fill_missing_data():
    calls = []
    history = pd.DataFrame(
        {"Close": [101.0, float("nan")], "Volume": [5, 0]},
        index=pd.date_range("2025-01-01", periods=2, freq="D", tz="UTC"),
    )

    def loader(symbol, **kwargs):
        calls.append((symbol, kwargs))
        return history

    service = LazySnapshotService(lambda symbol: frozen_snapshot(symbol), history_loader=loader)
    result = service.historical_prices(
        "test", start="2025-01-01", end="2025-02-01", interval="1h"
    )

    assert result.equals(history)
    assert result is not history
    assert pd.isna(result.iloc[1].Close)
    assert calls == [
        (
            "TEST",
            {
                "interval": "1h",
                "start": "2025-01-01",
                "end": "2025-02-01",
            },
        )
    ]


def test_yahoo_quotes_retain_full_raw_and_clean_frames(monkeypatch):
    def option_row(strike, bid, ask, symbol, traded):
        return {
            "contractSymbol": symbol,
            "strike": strike,
            "lastPrice": (bid + ask) / 2,
            "bid": bid,
            "ask": ask,
            "contractSize": "REGULAR",
            "currency": "USD",
            "inTheMoney": False,
            "volume": 4,
            "openInterest": 10,
            "lastTradeDate": pd.Timestamp(traded),
        }

    calls = pd.DataFrame(
        [option_row(100, 3.0, 3.2, "TEST260130C00100000", "2025-12-31")]
    )
    puts = pd.DataFrame(
        [option_row(95, 0.0, 0.0, "TEST260130P00095000", "2025-12-30")]
    )

    class Vendor:
        options = ["2026-01-30"]

        def option_chain(self, expiry):
            assert expiry == "2026-01-30"
            return SimpleNamespace(calls=calls, puts=puts)

    monkeypatch.setattr("derivpricing.marketdata.quotes.yf.Ticker", lambda symbol: Vendor())
    monkeypatch.setattr("derivpricing.marketdata.quotes.time.sleep", lambda value: None)
    chain = YahooFinanceQuotes.get_full_options_chain("test", as_of="2025-12-31")

    assert len(chain) == 1
    assert len(chain.attrs["raw_option_chain"]) == 2
    assert len(chain.attrs["clean_option_chain"]) == 1
    assert set(chain.attrs["raw_option_chain"]["underlyingSymbol"]) == {"TEST"}
