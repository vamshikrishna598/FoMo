"""CSV and JSON import/export helpers for portfolio tickets."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from .models import Book, Portfolio, Trade
from .serialization import json_safe

CSV_FIELDS = (
    "trade_id",
    "portfolio_id",
    "instrument",
    "ticker",
    "tickers",
    "side",
    "quantity",
    "multiplier",
    "currency",
    "entry_price",
    "status",
    "trade_date",
    "terms",
    "pricing",
    "metadata",
)


def _write_destination(destination: Any, content: str) -> None:
    if hasattr(destination, "write"):
        destination.write(content)
        return
    Path(destination).write_text(content, encoding="utf-8")


def _read_source(source: Any) -> str:
    if hasattr(source, "read"):
        return source.read()
    text = str(source)
    if text.lstrip().startswith(("{", "[")) or "\n" in text:
        return text
    return Path(source).read_text(encoding="utf-8")


def _csv_row(trade: Trade) -> dict[str, Any]:
    return {
        "trade_id": trade.trade_id,
        "portfolio_id": trade.portfolio_id or "",
        "instrument": trade.instrument,
        "ticker": trade.ticker or "",
        "tickers": json.dumps(json_safe(trade.tickers), sort_keys=True),
        "side": trade.side,
        "quantity": trade.quantity,
        "multiplier": trade.multiplier,
        "currency": trade.currency,
        "entry_price": "" if trade.entry_price is None else trade.entry_price,
        "status": trade.status,
        "trade_date": "" if trade.trade_date is None else str(trade.trade_date),
        "terms": json.dumps(json_safe(trade.terms), sort_keys=True),
        "pricing": json.dumps(json_safe(trade.pricing), sort_keys=True),
        "metadata": json.dumps(json_safe(trade.metadata), sort_keys=True),
    }


def export_trades_csv(trades: Iterable[Trade] | Portfolio | Book, destination: Any) -> None:
    """Write one portable trade per CSV row, with nested values stored as JSON."""
    if isinstance(trades, Portfolio):
        rows = trades.trades
    elif isinstance(trades, Book):
        rows = trades.trades
    else:
        rows = list(trades)
    import io

    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    for trade in rows:
        if not isinstance(trade, Trade):
            trade = Trade.from_dict(trade)
        writer.writerow(_csv_row(trade))
    _write_destination(destination, buffer.getvalue())


def _optional_number(value: str | None) -> float | None:
    if value is None or not str(value).strip():
        return None
    return float(value)


def _optional_json(value: str | None, default: Any) -> Any:
    if value is None or not str(value).strip():
        return default
    return json.loads(value)


def _csv_value(value: str) -> Any:
    text = str(value).strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _trade_from_csv_row(row: Mapping[str, str]) -> Trade:
    values = {str(key).strip().lower(): value for key, value in row.items() if key}
    tickers = _optional_json(values.get("tickers"), [])
    if isinstance(tickers, str):
        tickers = [item.strip() for item in tickers.split(",") if item.strip()]
    terms = _optional_json(values.get("terms"), {})
    pricing = _optional_json(values.get("pricing"), {})
    pricing_fields = {
        "engine",
        "vol_model",
        "vol",
        "vols",
        "paths",
        "seed",
        "steps",
        "steps_per_day",
        "space_steps",
        "time_steps",
        "bridge",
        "width",
        "spread",
        "correlation",
        "spot",
        "rate",
        "dividend_yield",
    }
    ticket_fields = {
        *CSV_FIELDS,
        "id",
        "product",
        "instrument_type",
        "position",
        "contracts",
    }
    for key, value in values.items():
        if key in ticket_fields or value is None or not str(value).strip():
            continue
        parsed = _csv_value(value)
        target = pricing if key in pricing_fields else terms
        if isinstance(target, dict):
            target[key] = parsed
    metadata = _optional_json(values.get("metadata"), {})
    return Trade.from_dict(
        {
            "trade_id": values.get("trade_id") or values.get("id"),
            "portfolio_id": values.get("portfolio_id") or None,
            "instrument": (
                values.get("instrument")
                or values.get("instrument_type")
                or values.get("product")
            ),
            "ticker": values.get("ticker") or None,
            "tickers": tickers,
            "side": values.get("side") or values.get("position") or "long",
            "quantity": float(
                values.get("quantity") or values.get("contracts") or 1.0
            ),
            "multiplier": _optional_number(values.get("multiplier")),
            "currency": values.get("currency") or "USD",
            "entry_price": _optional_number(values.get("entry_price")),
            "status": values.get("status") or "open",
            "trade_date": values.get("trade_date") or None,
            "terms": terms if isinstance(terms, dict) else {},
            "pricing": pricing if isinstance(pricing, dict) else {},
            "metadata": metadata if isinstance(metadata, dict) else {},
        }
    )


def import_trades_csv(source: Any) -> list[Trade]:
    import io

    reader = csv.DictReader(io.StringIO(_read_source(source)))
    if reader.fieldnames is None:
        raise ValueError("CSV input must contain a header row")
    return [_trade_from_csv_row(row) for row in reader]


def import_portfolio_csv(
    source: Any,
    *,
    portfolio_id: str | None = None,
    name: str | None = None,
) -> Portfolio:
    trades = import_trades_csv(source)
    ids = {
        trade.portfolio_id
        for trade in trades
        if trade.portfolio_id is not None
    }
    inferred = portfolio_id or (next(iter(ids)) if len(ids) == 1 else None)
    return Portfolio(
        portfolio_id=inferred,
        name=name or "",
        trades=trades,
    )


def portfolio_to_json(
    portfolio: Portfolio,
    *,
    indent: int | None = 2,
    sort_keys: bool = True,
) -> str:
    return json.dumps(
        {"kind": "portfolio", **portfolio.to_dict()},
        indent=indent,
        sort_keys=sort_keys,
        allow_nan=False,
    )


def portfolio_from_json(source: Any) -> Portfolio:
    payload = json.loads(_read_source(source))
    if not isinstance(payload, dict):
        raise ValueError("Portfolio JSON must be an object")
    payload.pop("kind", None)
    return Portfolio.from_dict(payload)


def trade_to_json(
    trade: Trade,
    *,
    indent: int | None = 2,
    sort_keys: bool = True,
) -> str:
    return json.dumps(
        {"kind": "trade", **trade.to_dict()},
        indent=indent,
        sort_keys=sort_keys,
        allow_nan=False,
    )


def trade_from_json(source: Any) -> Trade:
    payload = json.loads(_read_source(source))
    if not isinstance(payload, dict):
        raise ValueError("Trade JSON must be an object")
    payload.pop("kind", None)
    return Trade.from_dict(payload)


def trades_to_json(
    trades: Iterable[Trade],
    *,
    indent: int | None = 2,
    sort_keys: bool = True,
) -> str:
    return json.dumps(
        [trade.to_dict() for trade in trades],
        indent=indent,
        sort_keys=sort_keys,
        allow_nan=False,
    )


def trades_from_json(source: Any) -> list[Trade]:
    payload = json.loads(_read_source(source))
    if not isinstance(payload, list):
        raise ValueError("Trades JSON must be an array")
    return [Trade.from_dict(item) for item in payload]


def book_to_json(
    book: Book,
    *,
    indent: int | None = 2,
    sort_keys: bool = True,
) -> str:
    return json.dumps(
        {"kind": "book", **book.to_dict()},
        indent=indent,
        sort_keys=sort_keys,
        allow_nan=False,
    )


def book_from_json(source: Any) -> Book:
    payload = json.loads(_read_source(source))
    if not isinstance(payload, dict):
        raise ValueError("Book JSON must be an object")
    payload.pop("kind", None)
    return Book.from_dict(payload)


def export_json(
    target: Portfolio | Book | Iterable[Trade],
    destination: Any | None = None,
    **kwargs: Any,
) -> str:
    if isinstance(target, Book):
        content = book_to_json(target, **kwargs)
    elif isinstance(target, Portfolio):
        content = portfolio_to_json(target, **kwargs)
    else:
        content = trades_to_json(target, **kwargs)
    if destination is not None:
        _write_destination(destination, content)
    return content


def import_json(source: Any) -> Portfolio | Book | list[Trade]:
    payload = json.loads(_read_source(source))
    if isinstance(payload, list):
        return trades_from_json(source)
    kind = payload.get("kind") if isinstance(payload, dict) else None
    if kind == "portfolio" or (
        isinstance(payload, dict) and "portfolios" not in payload and "trades" in payload
    ):
        return portfolio_from_json(source)
    if kind == "trade":
        return trade_from_json(source)
    if kind == "book" or (
        isinstance(payload, dict) and "portfolios" in payload
    ):
        return book_from_json(source)
    raise ValueError("JSON object is not a portfolio or book")
