"""Backfill EOD books only. Uses official Treasury rates and the existing DoltHub filters."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import exchange_calendars as xc

from hosted.eod import CREDIT, SYMBOLS, build_one, contracts, fetch_treasury_yield_curve, sql


def backfill(end, sessions, output):
    calendar = xc.get_calendar("XNYS")
    dates = calendar.sessions_in_range(end.replace(month=1, day=1).isoformat(), end.isoformat())
    if not 1 <= sessions <= min(20, len(dates)):
        raise ValueError("Expected 1–20 sessions in the same year")
    dates = [x.date() for x in dates[-sessions:]]
    curve = fetch_treasury_yield_curve(45, valuation_date=end)
    names = ",".join(f"'{s}'" for s in SYMBOLS)
    output.mkdir(exist_ok=True)

    def collect(symbol):
        try:
            return build_one(symbol, day, closes[str(day), symbol], contracts(symbol, day), rates)
        except (ValueError, ArithmeticError, KeyError, OSError) as exc:
            print(day, symbol, type(exc).__name__, str(exc)[:130], flush=True)
            return None

    completed = 0
    for day in reversed(dates):
        try:
            rows = sql(
                "stocks",
                "SELECT date,act_symbol,close FROM ohlcv "
                f"WHERE date='{day}' AND act_symbol IN ({names})",
            )
            closes = {(r["date"], r["act_symbol"]): float(r["close"]) for r in rows}
            if len(closes) != len(rows) or not closes:
                raise ValueError("Missing or duplicate close")
        except (ValueError, OSError) as exc:
            print(day, "Close failed", str(exc)[:160], flush=True)
            continue
        rates = curve.loc[: str(day)]
        if rates.empty or (day - rates.index[-1].date()).days > 7:
            raise ValueError("Missing rate")
        with ThreadPoolExecutor(3) as pool:
            books = dict(
                zip(
                    ("SPY", "AMZN", "AAPL"), pool.map(collect, ("SPY", "AMZN", "AAPL")), strict=True
                )
            )
        books = {s: b for s, b in books.items() if b}
        completed += int(len(books) == 3)
        data = dict(date=str(day), credit=CREDIT, books=books)
        (output / f"{day}.json").write_text(json.dumps(data, allow_nan=False))
        print(day, len(books), "books", flush=True)
        for s, b in books.items():
            # Compact, auditable market input rows for the run log.
            fields = ["days", "strike", "option_type", "bid", "ask", "rate"]
            print(
                "EOD",
                day,
                s,
                b["spot"],
                json.dumps([[x[k] for k in fields] for x in b["rows"]], separators=(",", ":")),
                flush=True,
            )

    if completed < sessions:
        raise RuntimeError("Incomplete history")


if __name__ == "__main__":
    print(CREDIT)
    backfill(date.fromisoformat(sys.argv[1]), int(sys.argv[2]), Path("history"))
