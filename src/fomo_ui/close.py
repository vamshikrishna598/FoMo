"""Reconcile signed USD position values and supplied attribution from a daily export."""
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
from io import StringIO

COLUMNS = ("date", "trade_id", "ticker", "opening", "closing", "cash")
FACTORS = ("spot", "vol", "time", "rates", "dividends", "other")


def daily_close(text: str) -> dict:
    if len(text) > 4_000_000:
        raise ValueError("CSV exceeds 4 MB.")
    reader = csv.DictReader(StringIO(text.lstrip("\ufeff")), strict=True)
    fields = reader.fieldnames or []
    if not set(COLUMNS) <= set(fields) or set(fields) - set(COLUMNS + FACTORS):
        raise ValueError("Use the template headers and remove unknown columns.")
    if len(fields) != len(set(fields)):
        raise ValueError("Duplicate column.")
    factors = [k for k in FACTORS if k in fields]
    seen = set()
    rows = []
    day = None
    totals = dict.fromkeys(["opening", "closing", "cash", *factors], Decimal(0))
    gross = Decimal(0)
    for i, row in enumerate(reader, 2):
        if i > 10001:
            raise ValueError("Maximum 10,000 positions.")
        if None in row or any(not (v or "").strip() for v in row.values()):
            raise ValueError(f"Row {i} has missing or extra fields. Enter explicit zeros.")
        key = row["trade_id"].strip()
        if key in seen:
            raise ValueError(f"Duplicate trade ID on row {i}.")
        seen.add(key)
        stamp = date.fromisoformat(row["date"]).isoformat()
        if day and day != stamp:
            raise ValueError("Use a single closing date per file.")
        day = stamp
        values = {}
        for field in totals:
            try:
                v = Decimal(row[field])
            except InvalidOperation:
                raise ValueError(f"Invalid {field} on row {i}.") from None
            if not v.is_finite() or abs(v) > 10**14 or v.as_tuple().exponent < -8:
                raise ValueError(f"Invalid amount for {field} on row {i}.")
            values[field] = v
            totals[field] += v
        pnl = values["closing"] - values["opening"] + values["cash"]
        gap = pnl - values["cash"] - sum(values[k] for k in factors)
        gross += abs(gap)
        rows.append(dict(trade_id=key, ticker=row["ticker"].strip(), **values,
                         pnl=pnl, residual=gap if factors else None))
    if not rows:
        raise ValueError("The CSV has no positions.")
    economic = totals["closing"] - totals["opening"] + totals["cash"]
    explained = totals["cash"] + sum(totals[k] for k in factors)
    return dict(day=day, rows=rows, factors={k: totals[k] for k in factors},
                opening_value=totals["opening"], closing_value=totals["closing"],
                cash_flows=totals["cash"], economic_pnl=economic,
                explained_pnl=explained if factors else None,
                economic_residual=economic-explained if factors else None,
                gross=gross if factors else None)
