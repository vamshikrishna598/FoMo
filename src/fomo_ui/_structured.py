"""Shared serialization and market-loading helpers for structured products."""

from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from fractions import Fraction
from math import isfinite
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict


class FiniteModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


def finite(value: Any, label: str = "value") -> float:
    result = float(value)
    if not isfinite(result):
        raise ValueError(f"Backend returned a non-finite {label}.")
    return result


def json_value(value: Any, label: str = "value") -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, (date, datetime)):
        return str(value)
    if isinstance(value, Fraction):
        return finite(value, label)
    if isinstance(value, (float, np.floating)):
        return finite(value, label)
    if isinstance(value, np.integer):
        return int(value)
    if is_dataclass(value):
        return json_value(asdict(value), label)
    if isinstance(value, np.ndarray):
        return json_value(value.tolist(), label)
    if isinstance(value, dict):
        return {
            str(key): json_value(item, f"{label}.{key}")
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [json_value(item, label) for item in value]
    raise TypeError(f"{label} is not JSON serializable: {type(value).__name__}")


def result_payload(result: Any) -> dict[str, Any]:
    if is_dataclass(result):
        payload = asdict(result)
        if hasattr(result, "ci95"):
            payload["ci95"] = result.ci95
    elif isinstance(result, dict):
        payload = dict(result)
    else:
        raise TypeError("Structured product result must be a dataclass or mapping")
    return json_value(payload, "result")


def load_markets(tickers: list[str] | tuple[str, ...], supplied: Any = None):
    names = [str(ticker).strip().upper() for ticker in tickers]
    if not names or any(not name for name in names):
        raise ValueError("At least one ticker is required.")
    if len(set(names)) != len(names):
        raise ValueError("Distinct ticker symbols are required.")

    if supplied is None:
        from derivpricing.marketdata.snapshot import MarketSnapshot

        markets = [MarketSnapshot(name) for name in names]
    elif isinstance(supplied, dict):
        unknown = set(supplied).difference(names)
        if unknown:
            raise ValueError(f"Unexpected market keys: {', '.join(sorted(unknown))}")
        try:
            markets = [supplied[name] for name in names]
        except KeyError as exc:
            raise ValueError(f"Missing supplied market for {exc.args[0]}") from exc
    elif isinstance(supplied, (list, tuple)):
        markets = list(supplied)
    else:
        raise TypeError("markets must be an ordered list/tuple or ticker mapping")

    if len(markets) != len(names):
        raise ValueError("The number of markets must match the ticker count.")
    for expected, market in zip(names, markets):
        ticker = str(getattr(market, "ticker", "")).upper()
        if not ticker:
            raise ValueError("Every supplied market must expose a ticker.")
        if ticker != expected:
            raise ValueError(
                f"Market order mismatch: expected {expected}, received {ticker}."
            )
    return markets


def market_sources(markets):
    sources = {}
    for market in markets:
        getter = getattr(market, "get_resolved_market_inputs", None)
        values = getter() if getter is not None else getattr(
            market, "resolved_market_inputs", {}
        )
        sources[str(market.ticker).upper()] = json_value(values, "sources")
    return sources


def correlation_details(markets, correlation=None):
    from derivpricing.instruments.equity.market_adapter import (
        resolve_correlation,
        validate_correlation,
    )

    matrix = validate_correlation(resolve_correlation(markets, correlation))
    expected = len(markets)
    if matrix.shape != (expected, expected):
        raise ValueError(
            f"Correlation matrix must be {expected}x{expected} for the supplied markets."
        )
    first = market_sources(markets)[str(markets[0].ticker).upper()]
    detail = first.get("correlation", {})
    return matrix, {
        "value": json_value(matrix, "correlation"),
        "source": detail.get("source", "manual_override" if correlation is not None else "market"),
    }


def market_metadata(markets):
    return {
        str(market.ticker).upper(): {
            "as_of": str(getattr(market, "as_of", "") or "") or None,
            "quote_timestamps": json_value(
                getattr(market, "quote_timestamps", {}), "quote_timestamps"
            ),
        }
        for market in markets
    }


def nested_vector(value):
    if value is None:
        return None
    if isinstance(value, (int, float, np.integer, np.floating)):
        return float(value)
    return [finite(item, "override") for item in value]
