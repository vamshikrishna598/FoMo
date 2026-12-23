"""Lazy snapshots, quote-quality reporting, and historical market prices."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from math import isfinite
from threading import Event, RLock
from time import monotonic, perf_counter
from typing import Callable

import numpy as np
import pandas as pd

from derivpricing.marketdata.resolution import (
    MarketDataResolutionPolicy,
    resolve_market_snapshot,
)
from derivpricing.marketdata.snapshot import MarketSnapshot


def _ticker(value) -> str:
    ticker = str(value).strip().upper()
    if not ticker:
        raise ValueError("ticker must be a non-empty string")
    return ticker


def _timestamp(value):
    if value is None:
        return None
    if isinstance(value, pd.Timestamp):
        if pd.isna(value):
            return None
        return value.isoformat()
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _frame_quality(frame: pd.DataFrame) -> dict:
    rows = int(len(frame))
    quality = {
        "rows": rows,
        "columns": [str(column) for column in frame.columns],
        "duplicate_rows": int(frame.duplicated().sum()),
    }
    for column in ("bid", "ask", "strike"):
        if column in frame:
            series = pd.to_numeric(frame[column], errors="coerce")
            quality[f"{column}_missing_or_nonfinite"] = int(
                (series.isna() | ~np.isfinite(series)).sum()
            )

    if {"bid", "ask"} <= set(frame.columns):
        bid = pd.to_numeric(frame["bid"], errors="coerce")
        ask = pd.to_numeric(frame["ask"], errors="coerce")
        valid = bid.notna() & ask.notna() & np.isfinite(bid) & np.isfinite(ask)
        ordered = valid & (bid > 0) & (ask > bid)
        locked = valid & (bid > 0) & (ask == bid)
        financially_valid = ordered | locked
        quality["positive_well_ordered_quotes"] = int(ordered.sum())
        quality["locked_quotes"] = int(locked.sum())
        quality["financially_valid_quotes"] = int(financially_valid.sum())
        quality["crossed_quotes"] = int((valid & (ask < bid)).sum())
        quality["crossed_or_locked_quotes"] = int((valid & (ask <= bid)).sum())
        spread = ((ask - bid) / ((bid + ask) / 2)) * 100
        positive = valid & (bid > 0) & (ask > 0)
        quality["wide_spread_quotes"] = int((positive & (spread > 20)).sum())
        quality["median_spread_pct"] = (
            float(spread[financially_valid].median())
            if financially_valid.any()
            else None
        )

    if "option_type" in frame:
        quality["side_counts"] = {
            str(side): int(count)
            for side, count in (
                frame["option_type"].astype(str).str.lower().value_counts().sort_index().items()
            )
        }
    if "expiry" in frame:
        expiries = pd.to_datetime(frame["expiry"], errors="coerce")
        expiries = expiries[expiries.notna()]
        if not expiries.empty:
            quality["expiry_min"] = _timestamp(expiries.min())
            quality["expiry_max"] = _timestamp(expiries.max())
    for column in ("volume", "openInterest", "open_interest"):
        if column in frame:
            values = pd.to_numeric(frame[column], errors="coerce")
            quality[f"{column}_zero_or_missing"] = int(
                (values.isna() | (values <= 0)).sum()
            )
    return quality


def quote_quality_stats(original, clean=None) -> dict:
    """Describe raw and cleaned quote frames without fabricating missing data."""
    if not isinstance(original, pd.DataFrame) and hasattr(original, "option_chain"):
        snapshot = original
        raw = getattr(snapshot, "raw_option_chain", None)
        chain = getattr(snapshot, "option_chain", None)
        if raw is None and isinstance(chain, pd.DataFrame):
            raw = chain.attrs.get("raw_option_chain")
        clean = getattr(snapshot, "clean_option_chain", None)
        if clean is None:
            clean = chain
        original = raw

    if original is not None and not isinstance(original, pd.DataFrame):
        raise TypeError("original quote data must be a pandas DataFrame or None")
    if clean is not None and not isinstance(clean, pd.DataFrame):
        raise TypeError("clean quote data must be a pandas DataFrame or None")

    result = {
        "original": (
            _frame_quality(original) if isinstance(original, pd.DataFrame) else None
        ),
        "clean": _frame_quality(clean) if isinstance(clean, pd.DataFrame) else None,
    }
    if isinstance(original, pd.DataFrame) and isinstance(clean, pd.DataFrame):
        original_rows = int(len(original))
        clean_rows = int(len(clean))
        result["removed_rows"] = max(original_rows - clean_rows, 0)
        result["retained_rows"] = min(original_rows, clean_rows)
        result["retention_ratio"] = (
            float(clean_rows / original_rows) if original_rows else None
        )
    return result


class LazySnapshotService:
    """Thread-safe, bounded TTL cache which does no market I/O at construction."""

    def __init__(
        self,
        snapshot_factory: Callable[[str], MarketSnapshot] = MarketSnapshot,
        *,
        ttl_seconds: float = 300,
        max_entries: int = 5,
        clock: Callable[[], float] = monotonic,
        utcnow: Callable[[], datetime] | None = None,
        history_loader: Callable | None = None,
        cache: dict | None = None,
        archive=None,
        max_workers: int = 4,
    ):
        if not isfinite(float(ttl_seconds)) or float(ttl_seconds) < 0:
            raise ValueError("ttl_seconds must be finite and nonnegative")
        if int(max_entries) < 1:
            raise ValueError("max_entries must be positive")
        self.snapshot_factory = snapshot_factory
        self.ttl_seconds = float(ttl_seconds)
        self.max_entries = int(max_entries)
        self.clock = clock
        self.utcnow = utcnow or (lambda: datetime.now(timezone.utc))
        self.history_loader = history_loader
        self.archive = archive
        if int(max_workers) < 1:
            raise ValueError("max_workers must be positive")
        self.max_workers = int(max_workers)
        self.cache = {} if cache is None else cache
        self.failed_refresh_diagnostics = {}
        self.cache_diagnostics = {
            "hits": 0,
            "misses": 0,
            "refreshes": 0,
            "single_flight_waits": 0,
            "provider_requests": 0,
            "provider_failures": 0,
        }
        self._lock = RLock()
        self._inflight: dict[str, _SnapshotFlight] = {}

    def _load(self, ticker, refresh):
        symbol = _ticker(ticker)
        with self._lock:
            cached = self.cache.get(symbol)
            now = float(self.clock())
            expired = (
                cached is None
                or bool(refresh)
                or now - float(cached[0]) >= self.ttl_seconds
            )
            cache_hit = not expired
            if cache_hit:
                self.cache_diagnostics["hits"] += 1
                snapshot, loaded_at = cached[1:]
                self.cache[symbol] = self.cache.pop(symbol)
                return snapshot, loaded_at, True
            self.cache_diagnostics["refreshes" if refresh else "misses"] += 1
            flight = self._inflight.get(symbol)
            leader = flight is None
            if leader:
                flight = _SnapshotFlight()
                self._inflight[symbol] = flight
            else:
                self.cache_diagnostics["single_flight_waits"] += 1
        if not leader:
            flight.completed.wait()
            if flight.error is not None:
                raise flight.error
            return flight.snapshot, flight.loaded_at, True
        started = perf_counter()
        try:
            self.cache_diagnostics["provider_requests"] += 1
            snapshot = self.snapshot_factory(symbol)
            snapshot.retrieval_runtime_ms = (perf_counter() - started) * 1000
            if not hasattr(snapshot, "calibration_runtime_ms"):
                snapshot.calibration_runtime_ms = 0.0
            loaded_at = self.utcnow().isoformat(timespec="seconds")
            with self._lock:
                while len(self.cache) >= self.max_entries and symbol not in self.cache:
                    del self.cache[next(iter(self.cache))]
                self.cache[symbol] = (float(self.clock()), snapshot, loaded_at)
                self.failed_refresh_diagnostics.pop(symbol, None)
            flight.snapshot = snapshot
            flight.loaded_at = loaded_at
            return snapshot, loaded_at, False
        except Exception as exc:
            self.cache_diagnostics["provider_failures"] += 1
            with self._lock:
                self.failed_refresh_diagnostics[symbol] = {
                    "failed_at": self.utcnow().isoformat(timespec="seconds"),
                    "mode": "LIVE",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            flight.error = exc
            raise
        finally:
            flight.completed.set()
            with self._lock:
                self._inflight.pop(symbol, None)

    def load(self, ticker, refresh=False):
        """Return ``(snapshot, loaded_at)`` for the UI cache's existing API."""
        snapshot, loaded_at, _ = self._load(ticker, refresh)
        return snapshot, loaded_at

    def get(self, ticker, refresh=False):
        """Return only the snapshot, loading it when this cache misses."""
        return self._load(ticker, refresh)[0]

    def get_snapshot(self, ticker, refresh=False):
        return self.get(ticker, refresh=refresh)

    def load_many(self, tickers, refresh=False) -> dict[str, MarketSnapshot]:
        """Load independent ticker snapshots with a bounded provider-safe pool."""
        symbols = tuple(dict.fromkeys(_ticker(value) for value in tickers))
        if not symbols:
            return {}
        workers = min(self.max_workers, len(symbols))
        with ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="fomo-market"
        ) as pool:
            futures = {
                symbol: pool.submit(self.get, symbol, refresh)
                for symbol in symbols
            }
            return {symbol: future.result() for symbol, future in futures.items()}

    def resolve_snapshot(
        self,
        ticker,
        *,
        mode="LIVE",
        archive_snapshot_id=None,
        manual_inputs=None,
        demo_factory=None,
        max_stale_days=None,
        refresh=False,
    ):
        """Resolve an explicit mode; a failed request is never silently substituted."""
        selected = str(mode).strip().upper()
        if selected == "LIVE":
            return self.get(ticker, refresh=refresh)
        policy = MarketDataResolutionPolicy(
            mode=selected,
            archive_snapshot_id=archive_snapshot_id,
            max_stale_days=max_stale_days,
        )
        return resolve_market_snapshot(
            ticker,
            policy,
            live_factory=self.snapshot_factory,
            archive=self.archive,
            manual_inputs=manual_inputs,
            demo_factory=demo_factory,
        )

    def snapshot(self, ticker, refresh=False):
        return self.load(ticker, refresh=refresh)

    def __call__(self, ticker, refresh=False):
        return self.load(ticker, refresh=refresh)

    def clear(self):
        with self._lock:
            self.cache.clear()

    def evict(self, ticker):
        with self._lock:
            return self.cache.pop(_ticker(ticker), None)

    def market_summary(self, ticker_or_snapshot, refresh=False) -> dict:
        """Return only observed provenance and measured timing for a snapshot."""
        if isinstance(ticker_or_snapshot, str):
            snapshot, loaded_at, cache_hit = self._load(
                ticker_or_snapshot, refresh
            )
        else:
            snapshot = ticker_or_snapshot
            loaded_at = None
            cache_hit = None
            for cached in self.cache.values():
                if cached[1] is snapshot:
                    loaded_at = cached[2]
                    cache_hit = True
                    break

        ticker = str(snapshot.ticker).upper()
        cached = self.cache.get(ticker)
        age = (
            max(float(self.clock()) - float(cached[0]), 0.0)
            if cached is not None and cached[1] is snapshot
            else None
        )
        summary = {
            "ticker": ticker,
            "spot": float(snapshot.spot) if snapshot.spot is not None else None,
            "as_of": _timestamp(getattr(snapshot, "as_of", None)),
            "loaded_at": loaded_at,
            "cache_hit": cache_hit,
            "cache_age_seconds": age,
            "retrieval_runtime_ms": getattr(snapshot, "retrieval_runtime_ms", None),
            "calibration_runtime_ms": getattr(snapshot, "calibration_runtime_ms", None),
            "data_sources": dict(getattr(snapshot, "data_sources", {}) or {}),
            "quote_timestamps": {
                str(key): _timestamp(value)
                for key, value in (
                    getattr(snapshot, "quote_timestamps", {}) or {}
                ).items()
            },
            "quote_quality": quote_quality_stats(snapshot),
        }
        params = getattr(getattr(snapshot, "vol_engine", None), "svi_params", None)
        if isinstance(params, pd.DataFrame):
            summary["svi_parameter_rows"] = int(len(params))
        getter = getattr(snapshot, "get_curve_diagnostics", None)
        if callable(getter):
            summary["discount_curve"] = getter()
            residuals = list(
                getattr(snapshot.discount_curve, "repricing_residuals", {}).values()
            )
            summary["max_curve_repric_error"] = (
                max(abs(float(value)) for value in residuals) if residuals else None
            )
        dividend = getattr(snapshot, "dividend_curve", None)
        if dividend is not None:
            summary["dividend_curve"] = dividend.diagnostics(
                getattr(snapshot, "spot", None)
            )
            rows = []
            for days in (1, 7, 30, 90, 180, 365):
                try:
                    rows.append({
                        "days": days,
                        "pv_dividends": dividend.pv_dividends(
                            days, getattr(snapshot, "discount_curve", None)
                        ),
                        "equivalent_yield": snapshot.get_dividend_yield(days),
                        "forward": snapshot.get_forward(days),
                    })
                except (TypeError, ValueError) as exc:
                    rows.append({
                        "days": days,
                        "unavailable": True,
                        "error": str(exc),
                    })
            summary["dividend_forward"] = rows
        summary["snapshot_id"] = getattr(snapshot, "snapshot_id", None)
        summary["snapshot_mode"] = getattr(snapshot, "mode", None)
        summary["failed_refresh_diagnostics"] = dict(
            self.failed_refresh_diagnostics.get(ticker, {})
        )
        summary["cache_diagnostics"] = dict(self.cache_diagnostics)
        getter = getattr(snapshot, "get_volatility_capabilities", None)
        if callable(getter):
            summary["volatility_capabilities"] = getter()
        diagnostics = getattr(snapshot, "get_market_diagnostics", None)
        if callable(diagnostics):
            market = diagnostics()
            summary["valuation_timestamp"] = market.get("valuation_timestamp")
            summary["age_days"] = market.get("age_days")
            summary["stale"] = market.get("stale")
        return summary

    def historical_prices(
        self,
        ticker,
        *,
        period: str | None = "1y",
        interval: str = "1d",
        start=None,
        end=None,
        **kwargs,
    ) -> pd.DataFrame:
        """Load history from yfinance without filling or fabricating values."""
        symbol = _ticker(ticker)
        arguments = dict(kwargs)
        arguments["interval"] = interval
        if start is not None or end is not None:
            arguments["start"] = start
            arguments["end"] = end
        elif period is not None:
            arguments["period"] = period
        if self.history_loader is not None:
            result = self.history_loader(symbol, **arguments)
        else:
            import yfinance as yf

            result = yf.Ticker(symbol).history(**arguments)
        if not isinstance(result, pd.DataFrame):
            raise TypeError("yfinance historical price loader must return a DataFrame")
        return result.copy(deep=True)

    def get_historical_prices(self, ticker, **kwargs) -> pd.DataFrame:
        return self.historical_prices(ticker, **kwargs)


SnapshotService = LazySnapshotService


class _SnapshotFlight:
    def __init__(self) -> None:
        self.completed = Event()
        self.snapshot = None
        self.loaded_at = None
        self.error: Exception | None = None
