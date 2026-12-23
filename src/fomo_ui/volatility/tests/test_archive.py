from copy import deepcopy

import pandas as pd
import pytest

from derivpricing.marketdata import quotes as quote_module

from ..archive import SnapshotArchive
from .test_service import frozen_snapshot


def restorable_snapshot(*, spot=100.0, rate=0.04, dividend=0.01):
    from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
    from derivpricing.marketdata.snapshot import MarketSnapshot

    vol = 0.25
    rows = []
    for side, strike in (("call", 105.0), ("put", 95.0)):
        mid = EuropeanOption(strike, 30, side).price_bsm(
            spot, rate, vol, dividend
        )
        rows.append(
            {
                "days": 30,
                "strike": strike,
                "mid": mid,
                "bid": mid * 0.99,
                "ask": mid * 1.01,
                "option_type": side,
                "expiry": pd.Timestamp("2026-01-30"),
                "contract_symbol": f"TEST-{side}",
                "volume": 1,
                "openInterest": 1,
                "lastTradeDate": pd.Timestamp("2025-12-31T15:00:00Z"),
            }
        )
    return MarketSnapshot(
        "TEST",
        spot=spot,
        option_chain=pd.DataFrame(rows),
        rate_curve={"1M": rate, "1Y": rate},
        dividend_yield=dividend,
        as_of="2025-12-31",
    )


def test_archive_deduplicates_and_restores_complete_frames(tmp_path):
    snapshot = frozen_snapshot()
    archive = SnapshotArchive(tmp_path / "market.sqlite")

    first = archive.archive_snapshot(snapshot)
    second_snapshot = deepcopy(snapshot)
    second_snapshot.retrieval_runtime_ms = 9999.0
    second_snapshot.calibration_runtime_ms = 8888.0
    second = archive.save(second_snapshot)

    assert first == second
    assert archive.count() == 1
    assert archive.contains(snapshot)
    record = archive.get(first)
    pd.testing.assert_frame_equal(record["raw_option_chain"], snapshot.raw_option_chain)
    pd.testing.assert_frame_equal(
        record["clean_option_chain"], snapshot.clean_option_chain
    )
    pd.testing.assert_frame_equal(record["vols_frame"], snapshot.vols_df)
    pd.testing.assert_frame_equal(
        record["svi_params"], snapshot.vol_engine.svi_params
    )
    pd.testing.assert_frame_equal(record["rates_frame"], snapshot.rates_df)
    assert record["metadata"]["quote_quality"]["original"]["rows"] == 3
    assert archive.list(ticker="test") == [
        {
            "id": first,
            "fingerprint": record["fingerprint"],
            "ticker": "TEST",
            "as_of": "2025-12-31T00:00:00",
            "archived_at": record["archived_at"],
            "spot": 101.25,
            "dividend_yield": 0.01,
        }
    ]


def test_changed_svi_params_are_a_distinct_snapshot(tmp_path):
    snapshot = frozen_snapshot()
    archive = SnapshotArchive(tmp_path / "market.sqlite")
    first = archive.save(snapshot)

    snapshot.vol_engine.svi_params = snapshot.vol_engine.svi_params.assign(rho=0.1)
    second = archive.save(snapshot)

    assert second != first
    assert archive.count() == 2


def test_restore_snapshot_is_network_independent_and_is_archived(tmp_path, monkeypatch):
    snapshot = restorable_snapshot()
    archive = SnapshotArchive(tmp_path / "market.sqlite")
    archived = archive.save(snapshot)

    monkeypatch.setattr(
        quote_module.YahooFinanceQuotes,
        "get_stock_observation",
        staticmethod(lambda ticker: (_ for _ in ()).throw(AssertionError("network used"))),
    )
    monkeypatch.setattr(
        quote_module.YahooFinanceQuotes,
        "get_full_options_chain",
        staticmethod(lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network used"))),
    )
    monkeypatch.setattr(
        quote_module.YahooFinanceQuotes,
        "get_dividend_market_data",
        staticmethod(lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network used"))),
    )
    monkeypatch.setattr(
        "derivpricing.marketdata.rates.fetch_treasury_yield_curve",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("network used")
        ),
    )
    monkeypatch.setattr(
        "derivpricing.marketdata.rates.fetch_sofr_overnight_anchor",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("network used")
        ),
    )
    monkeypatch.setattr(
        "derivpricing.instruments.equity.market_adapter.estimate_historical_correlation",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("network used")
        ),
    )

    restored = archive.restore_snapshot(archived)
    assert restored.mode == "ARCHIVED"
    assert restored.ticker == snapshot.ticker
    assert restored.spot == snapshot.spot
    assert restored.get_rate(30) == snapshot.get_rate(30)
    assert restored.get_dividend_yield(30) == snapshot.get_dividend_yield(30)
    assert restored.get_forward(30) == snapshot.get_forward(30)
    assert restored.get_iv(105, 30, model="linear") > 0
    pd.testing.assert_frame_equal(
        restored.option_chain, snapshot.clean_option_chain, check_dtype=False
    )


def test_archived_snapshot_is_reproducible_after_new_market_state(tmp_path):
    from ..service import LazySnapshotService

    archive = SnapshotArchive(tmp_path / "market.sqlite")
    original = restorable_snapshot(spot=100.0, rate=0.04, dividend=0.01)
    archived_id = archive.save(original)
    first = archive.restore_snapshot(archived_id)
    original_fingerprint = archive.get(archived_id)["fingerprint"]
    original_frame = first.clean_option_chain.copy()

    refreshed = restorable_snapshot(spot=123.0, rate=0.06, dividend=0.02)
    sequence = iter((original, refreshed))
    service = LazySnapshotService(lambda ticker: next(sequence))
    assert service.get("TEST") is original
    assert service.get("TEST", refresh=True) is refreshed
    refreshed_id = archive.save(refreshed)

    second = archive.restore_snapshot(archived_id)
    assert refreshed_id != archived_id
    assert second.spot == 100.0
    assert second.get_rate(30) == pytest.approx(first.get_rate(30))
    assert second.get_dividend_yield(30) == pytest.approx(0.01)
    pd.testing.assert_frame_equal(second.clean_option_chain, original_frame)
    assert archive.get(archived_id)["fingerprint"] == original_fingerprint
    with pytest.raises(ValueError, match="immutable"):
        second.refresh()


def test_archive_rows_cannot_be_updated_or_deleted(tmp_path):
    import sqlite3

    archive = SnapshotArchive(tmp_path / "market.sqlite")
    archived = archive.save(restorable_snapshot())
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with archive._connect() as connection:
            connection.execute(
                "UPDATE snapshots SET spot=999 WHERE id=?", (archived,)
            )
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with archive._connect() as connection:
            connection.execute("DELETE FROM snapshots WHERE id=?", (archived,))
    assert archive.restore_snapshot(archived).spot == 100.0


def test_corrupted_archive_payload_fails_content_hash_validation(tmp_path):
    archive = SnapshotArchive(tmp_path / "market.sqlite")
    archived = archive.save(restorable_snapshot())
    with archive._connect() as connection:
        connection.executescript(
            """
            DROP TRIGGER snapshots_immutable_update;
            DROP TRIGGER snapshots_immutable_delete;
            """
        )
        connection.execute(
            "UPDATE snapshots SET metadata_json=? WHERE id=?",
            ('{"schema_version": 1, "ticker": "TAMPERED"}', archived),
        )
    with pytest.raises(ValueError, match="integrity check failed"):
        archive.get(archived)


def test_legacy_pickle_payload_is_refused_without_deserializing(tmp_path):
    import pickle

    from ..archive import _pack, _unpack

    packed = _pack({"safe": 1})
    assert _unpack(packed) == {"safe": 1}
    with pytest.raises(ValueError, match="Legacy or unsupported"):
        _unpack(pickle.dumps({"unsafe": 1}, protocol=pickle.HIGHEST_PROTOCOL))


def test_malformed_and_unsupported_archive_payloads_are_rejected():
    import json

    from ..archive import ARCHIVE_MAGIC, _unpack

    with pytest.raises((ValueError, json.JSONDecodeError)):
        _unpack(ARCHIVE_MAGIC + b"{broken")
    unsupported = ARCHIVE_MAGIC + json.dumps(
        {"version": 999, "value": {"kind": "none"}}
    ).encode()
    with pytest.raises(ValueError, match="Unsupported snapshot archive version"):
        _unpack(unsupported)


def test_incomplete_archive_is_not_restored_as_current_data(tmp_path):
    archive = SnapshotArchive(tmp_path / "market.sqlite")
    archived = archive.save(frozen_snapshot())
    with pytest.raises(ValueError, match="incomplete"):
        archive.restore_snapshot(archived)
