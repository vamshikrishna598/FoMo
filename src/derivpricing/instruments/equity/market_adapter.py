"""Shared market-snapshot adapters for equity instruments."""

from math import isfinite
from typing import Mapping

import numpy as np


class CorrelationUnavailableError(ValueError):
    """Raised when no auditable correlation observation is available."""


def _record(market, resolved):
    target = getattr(market, "resolved_market_inputs", None)
    if target is not None:
        target.clear()
        target.update(resolved)
    else:
        market.resolved_market_inputs = dict(resolved)


def resolve_market(market=None, ticker=None):
    if market is not None:
        if ticker is not None and getattr(market, "ticker", ticker).upper() != ticker.upper():
            raise ValueError("The supplied market belongs to a different ticker")
        return market
    if not ticker:
        raise ValueError("Provide ticker or market")

    from derivpricing.marketdata.snapshot import MarketSnapshot

    return MarketSnapshot(ticker)


def single_market_inputs(
    market,
    days,
    strike=None,
    vol_model="svi",
    vol=None,
    option_type=None,
    *,
    spot=None,
    rate=None,
    dividend_yield=None,
):
    market = resolve_market(market)
    resolved_spot = float(market.spot if spot is None else spot)
    if resolved_spot <= 0 or not isfinite(resolved_spot):
        raise ValueError("Spot must be finite and positive")

    if rate is None:
        if hasattr(market, "get_rate_with_source"):
            resolved = market.get_rate_with_source(days)
            if isinstance(resolved, tuple) and len(resolved) == 2:
                resolved_rate, rate_source = resolved
            elif hasattr(market, "get_rate"):
                resolved_rate, rate_source = (
                    float(market.get_rate(days)),
                    "market_derived",
                )
            else:
                raise ValueError("Market rate could not be resolved")
        elif hasattr(market, "get_rate"):
            resolved_rate, rate_source = float(market.get_rate(days)), "market_derived"
        else:
            raise ValueError("MarketSnapshot cannot resolve the rate; pass rate explicitly")
    else:
        resolved_rate, rate_source = float(rate), "manual_override"

    if dividend_yield is None:
        if hasattr(market, "get_dividend_yield_with_source"):
            resolved = market.get_dividend_yield_with_source(days)
            if isinstance(resolved, tuple) and len(resolved) == 2:
                q, q_source = resolved
            elif hasattr(market, "get_dividend_yield"):
                q, q_source = (
                    float(market.get_dividend_yield(days)),
                    "market_derived",
                )
            else:
                raise ValueError("Market dividend yield could not be resolved")
        elif hasattr(market, "get_dividend_yield"):
            q, q_source = float(market.get_dividend_yield(days)), "market_derived"
        else:
            raise ValueError(
                "Dividend yield is unavailable; pass dividend_yield explicitly, "
                "including 0.0 when zero is confirmed."
            )
    else:
        q, q_source = float(dividend_yield), "manual_override"

    if not isfinite(resolved_rate):
        raise ValueError("Rate override must be finite")
    if not isfinite(q):
        raise ValueError("Dividend yield override must be finite")

    if vol is not None:
        volatility = float(vol)
        vol_source = "manual_override"
    elif vol_model == "manual":
        if vol is None:
            raise ValueError("vol_model='manual' requires an explicit vol input")
        volatility = float(vol)
        vol_source = "manual_override"
    elif hasattr(market, "get_iv"):
        lookup_strike = strike if strike is not None else resolved_spot
        volatility = float(
            market.get_iv(
                lookup_strike,
                days,
                model=vol_model,
                option_type=option_type,
            )
        )
        vol_source = vol_model
        params = getattr(getattr(market, "vol_engine", None), "svi_params", None)
        if (
            vol_model == "svi"
            and params is not None
            and not params.empty
            and float(days) > float(params["days"].max())
        ):
            vol_source = "svi:extrapolated"
    else:
        raise TypeError(
            "Market-based volatility requires MarketSnapshot.get_iv; "
            "direct volEngine inputs are no longer accepted."
        )

    if not isfinite(volatility) or volatility < 0:
        raise ValueError("A nonnegative finite volatility is required")
    _record(
        market,
        {
            "spot": {
                "value": resolved_spot,
                "source": (
                    "manual_override"
                    if spot is not None
                    else market.data_sources.get("spot", "market_derived")
                    if hasattr(market, "data_sources")
                    else "market_derived"
                ),
            },
            "rate": {
                "value": resolved_rate,
                "source": rate_source,
            },
            "dividend_yield": {"value": q, "source": q_source},
            "volatility": {"value": volatility, "source": vol_source},
            "days": {"value": days, "source": "contract"},
        },
    )
    return resolved_spot, resolved_rate, volatility, q


def multi_market_inputs(
    markets,
    days,
    vol_model="svi",
    vols=None,
    *,
    spot=None,
    rate=None,
    dividend_yield=None,
):
    if not markets:
        raise ValueError("Provide at least one MarketSnapshot")

    if isinstance(markets, dict):
        markets = list(markets.values())
    elif not isinstance(markets, (list, tuple)):
        raise TypeError("markets must be an ordered list/tuple or ordered mapping")

    snapshots = list(markets)
    tickers = [getattr(snapshot, "ticker", None) for snapshot in snapshots]
    if any(ticker is None for ticker in tickers):
        raise ValueError("Every multi-asset entry must be a MarketSnapshot")
    if len(set(tickers)) != len(tickers):
        raise ValueError("Distinct ticker snapshots are required")

    def override_at(value, index, label):
        if value is None:
            return None
        values = np.atleast_1d(np.asarray(value, dtype=float))
        if values.size == 1:
            return float(values[0])
        if values.size != len(snapshots):
            raise ValueError(
                f"{label} override must be scalar or match the number of markets"
            )
        return float(values[index])

    spots = []
    rates = []
    yields = []
    volatility = []
    for index, market in enumerate(markets):
        snapshot = resolve_market(market)
        override_spot = override_at(spot, index, "spot")
        override_yield = override_at(
            dividend_yield, index, "dividend_yield"
        )
        override_vol = override_at(vols, index, "vols")
        resolved = single_market_inputs(
            snapshot,
            days,
            vol_model=vol_model,
            vol=override_vol,
            spot=override_spot,
            rate=rate,
            dividend_yield=override_yield,
        )
        stock, snapshot_rate, snapshot_vol, snapshot_q = resolved
        spots.append(stock)
        rates.append(snapshot_rate)
        volatility.append(snapshot_vol)
        yields.append(snapshot_q)
    if rate is None:
        reference = rates[0]
        if any(abs(item - reference) > 1e-12 for item in rates[1:]):
            raise ValueError(
                "Markets have different discount rates at this maturity; "
                "provide a common rate override."
            )
        common_rate = reference
    else:
        common_rate = float(rate)

    if not all(isfinite(value) for value in spots + rates + yields + volatility):
        raise ValueError("Multi-asset market inputs must be finite")
    for snapshot in markets:
        details = snapshot.resolved_market_inputs
        details["discount_rate"] = {
            "value": common_rate,
            "source": "common_curve" if rate is None else "manual_override",
        }
        details["contract_initial_fixing"] = {
            "value": "preserved_by_instrument",
            "source": "contract",
        }
    return (
        np.asarray(spots),
        float(common_rate),
        np.asarray(volatility),
        np.asarray(yields),
    )


def resolve_correlation(
    markets,
    correlation=None,
    *,
    source=None,
    metadata=None,
):
    if isinstance(markets, dict):
        snapshots = list(markets.values())
    elif isinstance(markets, (list, tuple)):
        snapshots = list(markets)
    else:
        raise TypeError("markets must be an ordered list/tuple or ordered mapping")
    names = tuple(str(getattr(item, "ticker", "")).strip().upper() for item in snapshots)
    if any(not item for item in names) or len(set(names)) != len(names):
        raise ValueError("Correlation markets must expose distinct ticker names")
    details = dict(metadata or {})
    if correlation is not None:
        if isinstance(correlation, Mapping):
            supplied_tickers = correlation.get("tickers") or correlation.get(
                "ticker_order"
            )
            if supplied_tickers is not None and tuple(
                str(item).strip().upper() for item in supplied_tickers
            ) != names:
                raise ValueError("Correlation ticker order does not match market order")
            details = {**correlation, **details}
            correlation = correlation.get("matrix", correlation.get("value"))
        matrix = validate_correlation(correlation, expected_size=len(snapshots))
        source = str(source or details.get("source") or "manual_override")
    elif len(snapshots) == 1:
        matrix = np.eye(1)
        source = "single_asset"
    else:
        if not hasattr(snapshots[0], "estimate_historical_correlation"):
            raise ValueError(
                "Correlation is required because the supplied markets cannot "
                "estimate historical correlation."
            )
        try:
            matrix = snapshots[0].estimate_historical_correlation(snapshots[1:])
        except ValueError as error:
            raise CorrelationUnavailableError(
                "Multi-asset correlation is unavailable. Supply an explicit "
                "matrix or an auditable historical estimate."
            ) from error
        source = "historical_market"
        details = {
            **getattr(snapshots[0], "resolved_market_inputs", {}).get(
                "correlation", {}
            ),
            **details,
        }
    details = {
        **details,
        "value": matrix,
        "source": source,
        "ticker_order": names,
    }
    for market in snapshots:
        _record(
            market,
            {
                **getattr(market, "resolved_market_inputs", {}),
                "correlation": details,
            },
        )
    return validate_correlation(matrix, expected_size=len(snapshots))


def estimate_historical_correlation(
    tickers,
    lookback=252,
    *,
    as_of=None,
    histories=None,
    return_method="log",
    return_metadata=False,
    min_observations=2,
):
    """Estimate correlation from aligned adjusted closes and log returns.

    Returns a correlation matrix. It does not represent implied correlation.
    """
    if not isinstance(tickers, (list, tuple, dict)) or len(tickers) < 2:
        raise ValueError("Provide at least two ticker symbols")
    if not isinstance(lookback, int) or lookback < 2:
        raise ValueError("lookback must be an integer of at least two observations")
    if not isinstance(min_observations, int) or min_observations < 2:
        raise ValueError("min_observations must be an integer of at least two")

    supplied_names = list(tickers.keys()) if isinstance(tickers, dict) else list(tickers)
    if any(not isinstance(name, str) or not name.strip() for name in supplied_names):
        raise ValueError("Ticker symbols must be non-empty strings")
    names = [name.strip().upper() for name in supplied_names]

    import pandas as pd

    cutoff = pd.Timestamp(as_of).normalize() if as_of is not None else None
    if cutoff is not None and cutoff.tzinfo is None:
        cutoff = cutoff.tz_localize("UTC")
    else:
        cutoff = cutoff.tz_convert("UTC") if cutoff is not None else None
    if histories is None:
        import yfinance as yf

        if cutoff is None:
            frame = yf.download(
                names,
                period=f"{max(lookback * 2 + 10, 30)}d",
                auto_adjust=True,
                progress=False,
                timeout=10,
            )
        else:
            start = (cutoff - pd.Timedelta(days=max(lookback * 3, 30))).date()
            frame = yf.download(
                names,
                start=start.isoformat(),
                end=(cutoff + pd.Timedelta(days=1)).date().isoformat(),
                auto_adjust=True,
                progress=False,
                timeout=10,
            )
        if frame is None or frame.empty:
            raise ValueError("No historical prices were returned")
        if isinstance(frame.columns, pd.MultiIndex):
            closes = frame["Close"].copy()
        else:
            closes = frame[["Close"]].copy()
            closes.columns = [names[0]]
    else:
        frame = pd.DataFrame(histories)
        if isinstance(frame.columns, pd.MultiIndex):
            raises = "Historical inputs must be one price series per ticker"
            raise ValueError(raises)
        closes = frame.copy()

    closes.index = pd.to_datetime(closes.index, errors="coerce", utc=True)
    if closes.index.hasnans or closes.index.has_duplicates:
        raise ValueError("Historical prices require unique parseable timestamps")
    missing = [name for name in names if name not in closes.columns]
    if missing:
        raise ValueError("Missing historical prices for: " + ", ".join(missing))
    closes = closes.reindex(columns=names).sort_index()
    if cutoff is not None:
        cutoff_end = cutoff + pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)
        future = closes.index > cutoff_end
        if future.any():
            closes = closes.loc[~future]
    closes = closes.dropna(how="any")
    if closes.empty or (closes <= 0).any().any():
        raise ValueError("Historical prices must be complete and strictly positive")
    closes = closes.tail(lookback + 1)
    if len(closes) < min_observations + 1:
        raise ValueError("Insufficient aligned historical prices")

    method = str(return_method).strip().lower()
    if method == "log":
        returns = np.log(closes).diff()
    elif method in {"simple", "arithmetic"}:
        returns = closes.pct_change()
        method = "simple"
    else:
        raise ValueError("return_method must be 'log' or 'simple'")
    returns = returns.dropna()
    if len(returns) < min_observations:
        raise ValueError("Insufficient aligned historical returns")
    if not np.isfinite(returns.to_numpy()).all():
        raise ValueError("Historical returns must be finite")
    if (returns.std(ddof=1) == 0.0).any():
        raise ValueError("Historical return variance is unavailable for a ticker")

    matrix = validate_correlation(
        returns.corr().to_numpy(),
        expected_size=len(names),
    )
    details = {
        "source": "historical_market",
        "ticker_order": tuple(names),
        "lookback": int(lookback),
        "observations": int(len(returns)),
        "return_method": method,
        "window_start": str(returns.index.min()),
        "window_end": str(returns.index.max()),
        "as_of": str(cutoff) if cutoff is not None else None,
        "minimum_eigenvalue": float(np.linalg.eigvalsh(matrix).min()),
    }
    return (matrix, details) if return_metadata else matrix


def validate_correlation(
    correlation,
    *,
    expected_size=None,
    reject_near_singular=False,
):
    matrix = np.asarray(correlation, dtype=float)
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]:
        raise ValueError("Correlation must be a square matrix")
    if not np.isfinite(matrix).all():
        raise ValueError("Correlation must contain only finite values")
    if expected_size is not None and matrix.shape != (expected_size, expected_size):
        raise ValueError(
            f"Correlation must be {expected_size}x{expected_size} for ticker order"
        )
    if np.max(np.abs(matrix - matrix.T)) > 1e-12:
        raise ValueError("Correlation must be symmetric")
    if np.max(np.abs(np.diag(matrix) - 1.0)) > 1e-12:
        raise ValueError("Correlation diagonal must be one")
    eigenvalues = np.linalg.eigvalsh(matrix)
    if eigenvalues.min() < -1e-12:
        raise ValueError("Correlation must be positive semidefinite")
    if reject_near_singular and eigenvalues.min() < 1e-10:
        raise ValueError(
            "Correlation is near-singular; supply a well-conditioned explicit "
            "matrix or an unavailable result."
        )
    return matrix
