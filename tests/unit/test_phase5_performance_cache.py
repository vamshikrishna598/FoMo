from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from time import sleep
from types import SimpleNamespace

import numpy as np

from derivpricing.analytics.implied_vol import volEngine
from derivpricing.validation.volatility.implied_volatility import independent_bsm_price


def test_snapshot_cache_single_flights_identical_concurrent_requests():
    from fomo_ui.volatility.service import LazySnapshotService

    calls = 0
    lock = Lock()
    barrier = Barrier(8)

    def factory(ticker):
        nonlocal calls
        with lock:
            calls += 1
        sleep(0.05)
        return SimpleNamespace(ticker=ticker)

    service = LazySnapshotService(
        snapshot_factory=factory, ttl_seconds=60, max_entries=3
    )
    def load():
        barrier.wait()
        return service.get("ALPHA")

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(load) for _ in range(8)]
        snapshots = [item.result(timeout=5) for item in futures]

    assert calls == 1
    assert len({id(item) for item in snapshots}) == 1
    assert service.cache_diagnostics["single_flight_waits"] == 7


def test_snapshot_cache_allows_different_tickers_to_load_concurrently():
    from fomo_ui.volatility.service import LazySnapshotService

    barrier = Barrier(2)

    def factory(ticker):
        barrier.wait(timeout=2)
        return SimpleNamespace(ticker=ticker)

    service = LazySnapshotService(snapshot_factory=factory)
    with ThreadPoolExecutor(max_workers=2) as pool:
        values = list(
            pool.map(service.get, ("ALPHA", "BETA"), timeout=5)
        )

    assert {item.ticker for item in values} == {"ALPHA", "BETA"}
    assert service.cache_diagnostics["provider_requests"] == 2
    assert service.load_many(("ALPHA", "BETA")) == {
        "ALPHA": values[0],
        "BETA": values[1],
    }


def test_batch_iv_inversion_preserves_scalar_prices_and_residuals():
    spot, rate, dividend, vol = 100.0, 0.03, 0.01, 0.24
    strikes = np.linspace(80.0, 120.0, 100)
    kinds = np.where(strikes < 100.0, "put", "call")
    expiry = np.full(len(strikes), 90.0 / 365.0)
    rates = np.full(len(strikes), rate)
    yields = np.full(len(strikes), dividend)
    prices = np.array(
        [
            independent_bsm_price(
                spot, strike, 90.0 / 365.0, vol, rate, dividend, kind
            )
            for strike, kind in zip(strikes, kinds)
        ]
    )

    batch = volEngine.implied_volatilities(
        spot,
        strikes,
        expiry,
        kinds,
        prices,
        rates=rates,
        dividend_yields=yields,
    )
    scalar = np.array(
        [
            volEngine.implied_volatility(
                spot, strike, 90.0 / 365.0, kind, price, rate, dividend
            )
            for strike, kind, price in zip(strikes, kinds, prices)
        ]
    )

    np.testing.assert_allclose(batch, scalar, atol=2e-10, rtol=0.0)
    np.testing.assert_allclose(batch, vol, atol=2e-10, rtol=0.0)
