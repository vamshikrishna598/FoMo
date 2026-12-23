"""Shared, short-lived public quotes. Never substitute synthetic data on failure."""

import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from math import exp, isfinite, log
from threading import Lock
from time import monotonic, sleep
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from derivpricing.analytics.implied_vol import volEngine
from derivpricing.analytics.interpol_r import interpolate_rate_curve
from derivpricing.marketdata.rates import fetch_treasury_yield_curve

from . import session
from .yahoo_trace import watch

router = APIRouter()
NY = ZoneInfo("America/New_York")
workers = ThreadPoolExecutor(max_workers=1, initializer=session.initialize)
guard = Lock()
jobs = {}
curve_lock = Lock()
curve = None
logbook = logging.getLogger(__name__)


def treasury():
    global curve
    with curve_lock:
        if curve is None or monotonic() - curve[0] > 3600:
            table = fetch_treasury_yield_curve(10)
            curve = (monotonic(), table)
        return curve[1]


def select_expiries(dates, today):
    choices = {(date.fromisoformat(x) - today).days: x for x in dates}
    valid = [d for d in choices if 7 <= d <= 730]
    if not valid:
        return {}
    days = {min(valid, key=lambda d: abs(d - t)) for t in (30, 60, 90, 180, 365)}
    return {d: choices[d] for d in sorted(days)}


def extract(chain, days, expiry, spot, rate, q, now, counts=None):
    if counts is None:
        counts = Counter()
    f = spot * exp((rate - q) * days / 365)
    rows = []
    for side, frame in [("put", chain.puts), ("call", chain.calls)]:
        if frame is None:
            continue
        for x in frame.itertuples():
            counts["contracts"] += 1

            def numeric(key):
                try:
                    value = float(getattr(x, key, None))
                    return value if isfinite(value) else float("nan")
                except (ValueError, TypeError):
                    return float("nan")

            k = numeric("strike")
            if not 0.75 * spot <= k <= 1.25 * spot or (k < f) != (side == "put"):
                continue
            counts["eligible"] += 1
            bid, ask, last = map(numeric, ("bid", "ask", "lastPrice"))
            stamp = pd.to_datetime(getattr(x, "lastTradeDate", pd.NaT), utc=True, errors="coerce")
            stamp = None if pd.isna(stamp) else stamp.to_pydatetime().astimezone(timezone.utc)
            if 0 < bid <= ask and ask <= 1.6 * bid:
                premium = (bid + ask) / 2
                basis = "Mid"
            elif (
                not (bid > 0 and ask > 0)
                and stamp
                and 0 <= (now - stamp).total_seconds() <= 4 * 86400
                and isfinite(last)
                and last > 0
            ):
                premium = last
                basis = "Last trade"
            else:
                continue
            counts["priced"] += 1
            try:
                iv = volEngine.implied_volatility(spot, k, days / 365, side, premium, rate, q)
            except (ValueError, ArithmeticError):
                counts["solver_errors"] += 1
                continue
            if iv is None or not 0.02 <= iv <= 2:
                continue
            counts["ivs"] += 1
            rows.append(
                dict(
                    days=days,
                    expiry=expiry,
                    strike=k,
                    option_type=side,
                    forward=f,
                    log_moneyness=log(k / f),
                    iv_mid=float(iv),
                    rate=rate,
                    total_variance=iv**2 * days / 365,
                    basis=basis,
                    premium=premium,
                    trade_time=stamp.isoformat() if stamp else None,
                    fit=None,
                )
            )
    return sorted(rows, key=lambda x: x["strike"])


def calibrate(rows):
    if len(rows) < 5:
        return
    engine = volEngine.__new__(volEngine)
    engine.vols_df = pd.DataFrame(rows)
    try:
        engine.calibrate_svi()
        for x in rows:
            if x["days"] in engine.svi_failures:
                continue
            v = engine.get_svi_iv(x["days"], x["strike"])
            if v is not None and isfinite(v) and 0.02 <= v <= 2:
                x["fit"] = float(v)
    except Exception:
        logbook.warning("Incomplete SVI fit. Observations remain available.", exc_info=True)


def surface_ready(rows):
    """Match the minimum overlap and point count required by the hosted plot."""
    by_day = {}
    for row in rows:
        if row["fit"] is not None:
            by_day.setdefault(row["days"], []).append(row["log_moneyness"])
    slices = [points for points in by_day.values() if len(points) >= 5]
    return len(slices) >= 2 and max(map(min, slices)) < min(map(max, slices))


def load(symbol, diagnostics=None):
    diag = {} if diagnostics is None else diagnostics
    diag["session_mode"] = "serialized-v1"
    try:
        result = snapshot(symbol, diag)
    except Exception:
        if not session.rejected(diag):
            raise
        result = None
    reason = session.rejected(diag)
    if reason and not diag.get("accepted"):
        action = session.renew()
        diag["recovery"] = {"initial": reason, "action": action}
        if action == "renewed":
            retry = {}
            try:
                refreshed = snapshot(symbol, retry)
            except Exception:
                diag["recovery"]["outcome"] = "snapshot_failed"
                if result is None:
                    raise
            else:
                diag.clear()
                diag.update(
                    retry,
                    session_mode="serialized-v1",
                    recovery={
                        "initial": reason,
                        "action": action,
                        "outcome": "recovered" if refreshed["rows"] else "no_ivs",
                    },
                )
                refreshed["diagnostics"] = diag
                result = refreshed
    if result is None:
        raise ValueError("Market unavailable")
    if session.rejected(diag) and not result["rows"]:
        result["warnings"].insert(0, "Yahoo session rejected. Option prices and IVs unavailable.")
    return result


def snapshot(symbol, diag):
    stock = yf.Ticker(symbol)
    today = datetime.now(NY).date()
    warnings = []
    chains = {}
    meta = {}
    diag.update(version=yf.__version__, listing=[], expiries=0, chains={})
    counts = Counter()
    dates = ()
    try:
        with watch(stock, diag["listing"]):
            dates = stock.options
            if (
                not dates
                and diag["listing"]
                and diag["listing"][-1]["result"] in ("ok", "empty_result")
            ):
                sleep(1)
                dates = stock.options
        diag["expiries"] = len(dates)
        selected = select_expiries(dates, today)
        if not selected:
            warnings.append(
                "No eligible Yahoo expiries." if dates else "No Yahoo expiries received."
            )
        for d, dt in selected.items():
            event = {"requests": []}
            diag["chains"][dt] = event
            try:
                with watch(stock, event["requests"]):
                    c = stock.option_chain(dt)
                quote = c.underlying or {}
                if quote.get("symbol", symbol).upper() != symbol:
                    event["status"] = "symbol_mismatch"
                    continue
                if (
                    not meta
                    and quote.get("regularMarketPrice")
                    and quote.get("regularMarketTime")
                    and quote.get("symbol")
                    and quote.get("currency")
                ):
                    meta = quote
                event["calls"] = 0 if c.calls is None else len(c.calls)
                event["puts"] = 0 if c.puts is None else len(c.puts)
                if event["calls"] + event["puts"]:
                    chains[d] = (dt, c)
                    event["status"] = "received"
                else:
                    event["status"] = "empty"
            except Exception:
                event["status"] = "chain_error"
                warnings.append("Chain unavailable for " + dt)
            if event["requests"] and event["requests"][-1]["result"] in (
                "rate_limit",
                "unauthorized",
                "forbidden",
            ):
                break
    except Exception:
        diag["listing_error"] = True
        warnings.append("Option listing unavailable.")
    diag["spot_source"] = "chain" if meta else "stock_history"
    logbook.info("Yahoo options %s %s", symbol, diag)
    if not meta:
        stock.history(period="5d", auto_adjust=False, timeout=7)
        meta = stock.history_metadata
    if meta.get("currency") != "USD" or meta.get("symbol", "").upper() != symbol:
        raise ValueError("No matching USD quote")
    spot = float(meta["regularMarketPrice"])
    stamp = meta["regularMarketTime"]
    if isinstance(stamp, (float, int)):
        stamp = datetime.fromtimestamp(stamp, timezone.utc)
    stamp = stamp.astimezone(timezone.utc)
    now = datetime.now(timezone.utc)
    if not 0.01 <= spot <= 100000 or not -900 <= (now - stamp).total_seconds() <= 5 * 86400:
        raise ValueError("No recent spot")
    q = meta.get("trailingAnnualDividendYield")
    if q is None or not 0 <= float(q) <= 0.5:
        warnings.append("Dividend yield unavailable. Assuming zero.")
        q = 0
    q = float(q)
    rates = {}
    curve_date = None
    rows = []
    try:
        table = treasury()
        curve_date = str(table.index[-1].date())
        for d in sorted({30, 90, 365, *chains}):
            rates[d] = float(interpolate_rate_curve(table, d)[0])
    except Exception:
        warnings.append("Treasury curve unavailable. Enter an explicit rate and volatility.")
    for d, (dt, c) in chains.items():
        if d in rates:
            try:
                accepted = extract(c, d, dt, spot, rates[d], q, now, counts)
                rows.extend(accepted)
                diag["chains"][dt]["ivs"] = len(accepted)
            except Exception:
                diag["chains"][dt]["status"] = "processing_error"
                warnings.append("Invalid chain for " + dt)
    if any(x["basis"] == "Last trade" for x in rows):
        warnings.append(
            "Includes last trades up to four days old where two-sided quotes are missing."
        )
    if not rows:
        warnings.append("No usable option IVs. Volatility must be entered manually.")
    calibrate(rows)
    diag["filters"] = dict(counts)
    diag["fitted"] = sum(x["fit"] is not None for x in rows)
    diag["accepted"] = len(rows)
    diag["surface_ready"] = surface_ready(rows)
    if not rows:
        logbook.warning("Yahoo options %s %s", symbol, diag)
    return dict(
        diagnostics=diag,
        symbol=symbol,
        spot=spot,
        asof=stamp.isoformat(),
        retrieved=now.isoformat(),
        dividend=q,
        rates=rates,
        curve_date=curve_date,
        rows=rows,
        warnings=warnings,
    )


@router.get("/market/{symbol}")
def market(symbol: str, refresh: bool = False, diagnostic: bool = False):
    import re

    symbol = symbol.upper()
    if not re.fullmatch(r"[A-Z]{1,6}(-[A-Z])?", symbol):
        raise HTTPException(422, "Use a US stock symbol such as NVDA.")
    with guard:
        now = monotonic()
        for key, (started, job, _) in list(jobs.items()):
            if job.done() and now - started > 300:
                del jobs[key]
        if symbol in jobs:
            started, job, _ = jobs[symbol]
            if job.done() and now - started >= 60 and (refresh or job.exception()):
                del jobs[symbol]
        if symbol not in jobs:
            if sum(not job.done() for _, job, _ in jobs.values()) >= 4:
                raise HTTPException(429, "Market feed busy. Please retry shortly.")
            if len(jobs) >= 32:
                del jobs[next(k for k, (_, j, _) in jobs.items() if j.done())]
            trace = {}
            jobs[symbol] = (now, workers.submit(load, symbol, trace), trace)
        _, job, trace = jobs[symbol]
    if not job.done():
        return JSONResponse(
            {"pending": True}, status_code=202, headers={"Cache-Control": "no-store"}
        )
    if diagnostic:
        return JSONResponse(
            {"symbol": symbol, "snapshot_ready": not job.exception(), "diagnostics": trace},
            headers={"Cache-Control": "no-store"},
        )
    if job.exception():
        raise HTTPException(
            503, "No recent USD quote from Yahoo Finance. Check the ticker or retry."
        )
    return JSONResponse(job.result(), headers={"Cache-Control": "no-store"})
