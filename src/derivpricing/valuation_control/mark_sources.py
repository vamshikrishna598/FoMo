"""Validated, side-effect-free desk, broker and vendor mark ingestion."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from derivpricing.portfolio import Trade

from .exceptions import MarkImportError
from .models import Mark

MARK_COLUMNS = (
    "source_id",
    "source_type",
    "trade_id",
    "observation_timestamp",
    "valuation_timestamp",
    "currency",
    "quote_convention",
    "bid",
    "ask",
    "mid",
    "price",
    "price_units",
    "multiplier",
    "instrument_id",
    "source_quality",
    "independence",
    "calibration_lineage",
)


def _timestamp(value: Any, name: str) -> str:
    text = str(value or "").strip()
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MarkImportError(f"{name} must be an ISO timestamp: {text!r}") from exc
    return text


def parse_marks(
    records: Iterable[Mapping[str, Any]],
    *,
    trades: Iterable[Trade] = (),
    source_type: str | None = None,
) -> tuple[Mark, ...]:
    by_trade = {trade.trade_id: trade for trade in trades}
    result: list[Mark] = []
    seen: set[tuple[str, str]] = set()
    for row_number, raw in enumerate(records, 2):
        row = dict(raw)
        missing = [name for name in ("source_id", "trade_id") if not row.get(name)]
        if missing:
            raise MarkImportError(f"row {row_number}: missing {', '.join(missing)}")
        if source_type:
            row["source_type"] = source_type
        trade = by_trade.get(str(row["trade_id"]))
        if by_trade and trade is None:
            raise MarkImportError(f"row {row_number}: unknown trade_id {row['trade_id']!r}")
        numbers: dict[str, float | None] = {}
        for key in ("bid", "ask", "mid", "price"):
            value = row.get(key, "")
            if value in ("", None):
                numbers[key] = None
                continue
            try:
                numbers[key] = float(value)
            except (TypeError, ValueError) as exc:
                raise MarkImportError(f"row {row_number}: {key} must be numeric") from exc
        try:
            multiplier = float(row.get("multiplier") or 1.0)
        except (TypeError, ValueError) as exc:
            raise MarkImportError(f"row {row_number}: multiplier must be numeric") from exc
        if trade is not None and abs(multiplier - trade.multiplier) > 1e-12:
            raise MarkImportError(
                f"row {row_number}: multiplier {multiplier} does not match trade "
                f"{trade.multiplier}"
            )
        if (
            trade is not None
            and row.get("currency")
            and str(row["currency"]).upper() != trade.currency
        ):
            raise MarkImportError(f"row {row_number}: currency does not match trade")
        key = (str(row["source_id"]), str(row["trade_id"]))
        if key in seen:
            raise MarkImportError(
                f"row {row_number}: duplicate source_id/trade_id {key[0]}/{key[1]}"
            )
        seen.add(key)
        observation = _timestamp(row.get("observation_timestamp"), "observation_timestamp")
        valuation = _timestamp(row.get("valuation_timestamp"), "valuation_timestamp")
        if observation > valuation:
            raise MarkImportError("observation_timestamp cannot be later than valuation_timestamp")
        lineage = row.get("calibration_lineage") or ()
        if isinstance(lineage, str):
            lineage = tuple(item.strip() for item in lineage.split("|") if item.strip())
        try:
            result.append(
                Mark(
                    source_id=row["source_id"],
                    source_type=row.get("source_type") or "MANUAL",
                    trade_id=row["trade_id"],
                    observation_timestamp=observation,
                    valuation_timestamp=valuation,
                    currency=row.get("currency") or (trade.currency if trade else "USD"),
                    quote_convention=row.get("quote_convention") or "PER_UNIT",
                    **numbers,
                    price_units=row.get("price_units") or "per unit",
                    multiplier=multiplier,
                    instrument_id=row.get("instrument_id")
                    or (trade.instrument if trade else None),
                    source_quality=float(row.get("source_quality") or 1.0),
                    independence=row.get("independence") or "UNAVAILABLE",
                    calibration_lineage=tuple(lineage),
                    metadata={"row": row_number},
                )
            )
        except (TypeError, ValueError) as exc:
            raise MarkImportError(f"row {row_number}: {exc}") from exc
    return tuple(result)


def import_csv(source: str | bytes, *, trades: Iterable[Trade] = ()) -> tuple[Mark, ...]:
    try:
        text = source.decode("utf-8-sig") if isinstance(source, bytes) else str(source)
        reader = csv.DictReader(io.StringIO(text))
        required = {"source_id", "source_type", "trade_id", "valuation_timestamp"}
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise MarkImportError(f"missing columns: {', '.join(sorted(missing))}")
        return parse_marks(reader, trades=trades)
    except csv.Error as exc:
        raise MarkImportError(f"invalid CSV: {exc}") from exc


def import_json(source: str | bytes, *, trades: Iterable[Trade] = ()) -> tuple[Mark, ...]:
    try:
        payload = json.loads(source.decode("utf-8") if isinstance(source, bytes) else source)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MarkImportError(f"invalid JSON: {exc}") from exc
    records = payload.get("marks") if isinstance(payload, Mapping) else payload
    if not isinstance(records, list):
        raise MarkImportError("JSON must be a list or an object containing a 'marks' list")
    return parse_marks(records, trades=trades)


def import_file(path: str | Path, *, trades: Iterable[Trade] = ()) -> tuple[Mark, ...]:
    target = Path(path)
    if target.suffix.lower() == ".csv":
        return import_csv(target.read_bytes(), trades=trades)
    if target.suffix.lower() == ".json":
        return import_json(target.read_bytes(), trades=trades)
    raise MarkImportError("supported mark imports are CSV and JSON")


def csv_template(source_type: str = "BROKER") -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(MARK_COLUMNS)
    writer.writerow(
        (
            "example-source",
            source_type,
            "TRADE-001",
            "2026-01-02T16:00:00+00:00",
            "2026-01-02T16:00:00+00:00",
            "USD",
            "PER_UNIT",
            "4.90",
            "5.10",
            "5.00",
            "",
            "per unit",
            "100",
            "european",
            "0.8",
            "EXTERNAL_INDEPENDENT_OBSERVATION",
            "lineage-a|lineage-b",
        )
    )
    return output.getvalue()


def json_template(source_type: str = "BROKER") -> str:
    return json.dumps(
        {"marks": [{
            "source_id": "example-source",
            "source_type": source_type,
            "trade_id": "TRADE-001",
            "observation_timestamp": "2026-01-02T16:00:00+00:00",
            "valuation_timestamp": "2026-01-02T16:00:00+00:00",
            "currency": "USD",
            "quote_convention": "PER_UNIT",
            "bid": 4.9,
            "ask": 5.1,
            "mid": 5.0,
            "multiplier": 100.0,
            "instrument_id": "european",
            "source_quality": 0.8,
            "independence": "EXTERNAL_INDEPENDENT_OBSERVATION",
        }]},
        indent=2,
    )
