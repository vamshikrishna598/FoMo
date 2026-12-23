"""Application-facing orchestration for the Volatility Lab."""

import csv
import json
from io import StringIO
from math import sqrt
from time import perf_counter

import numpy as np
import pandas as pd

from derivpricing.analytics.volatility_research import (
    forward_volatility_matrix,
    smile_curvature,
    smile_skew,
)
from fomo_ui.european import _snapshot_service
from fomo_ui.state import DATA_DIR

from .archive import SnapshotArchive
from .calibration import calibration_summary, evaluate_playground, holdout_validation
from .density import density_surface
from .diagnostics import diagnostics
from .research import multi_ticker_history, research_summary
from .smile import smile_traces
from .surface import observed_rows, surface_grid
from .term_structure import term_structure_traces

volatility_snapshots = _snapshot_service
archive = SnapshotArchive(
    DATA_DIR / "market_snapshot_archive.sqlite3"
)
volatility_snapshots.archive = archive


def _json_frame(frame):
    return [
        {
            str(key): (
                value.isoformat()
                if hasattr(value, "isoformat")
                else float(value)
                if hasattr(value, "item")
                else value
            )
            for key, value in row.items()
        }
        for row in frame.reset_index().to_dict(orient="records")
    ]


def _selected_snapshot(
    ticker, *, refresh=False, mode="LIVE", archive_snapshot_id=None
):
    if str(mode).upper() == "LIVE":
        return volatility_snapshots.get(ticker, refresh=refresh)
    return volatility_snapshots.resolve_snapshot(
        ticker,
        mode=mode,
        archive_snapshot_id=archive_snapshot_id,
        refresh=refresh,
    )


def overview(
    ticker,
    refresh=False,
    period="1y",
    mode="LIVE",
    archive_snapshot_id=None,
    history_result=None,
):
    started = perf_counter()
    snap = _selected_snapshot(
        ticker,
        refresh=refresh,
        mode=mode,
        archive_snapshot_id=archive_snapshot_id,
    )
    if history_result is not None:
        research = history_result
    elif str(mode).upper() == "LIVE":
        history = volatility_snapshots.historical_prices(ticker, period=period)
        research = research_summary(history, ticker)
    else:
        research = {
            "status": "UNAVAILABLE",
            "reason": (
                "Historical price research was not included in this snapshot; "
                "archived restoration does not fetch a live or look-ahead history."
            ),
        }
    frame = snap.vols_df
    nearest = frame.iloc[(frame.days - 30).abs().argsort()].iloc[:1]
    capabilities = snap.get_volatility_capabilities()
    svi_available = next(
        row for row in capabilities["sources"] if row["source"] == "SVI"
    )["eligible"]
    notices = []

    def atm_at(days):
        if not len(frame) or not svi_available:
            return None
        try:
            return snap.get_iv(snap.get_forward(days), days, model="svi")
        except (ArithmeticError, ValueError, RuntimeError) as exc:
            notices.append(f"{days}d SVI unavailable. {exc}")
            return None

    atm = atm_at(30)
    for horizon in research.get("expected_moves", {}).values():
        implied = atm_at(horizon["days"]) if atm is not None else None
        if implied is not None:
            move = snap.spot * float(implied) * sqrt(horizon["days"] / 365)
            horizon.update(
                {
                    "volatility": float(implied),
                    "dollars": float(move),
                    "percent": float(move / snap.spot),
                    "lower": float(snap.spot - move),
                    "upper": float(snap.spot + move),
                    "method": "risk-neutral BSM-style lognormal expected move",
                }
            )
    return {
        "market": volatility_snapshots.market_summary(snap),
        "history": research,
        "current_atm_iv": atm,
        "svi_notices": notices + ([
            "SVI only · excluded isolated wide wings at " + ", ".join(
                f"{item['days']}d ${item['strike']:g}"
                for item in snap.vol_engine.svi_exclusions
            )
        ] if getattr(snap.vol_engine, "svi_exclusions", []) else []) + [
            f"Excluded {day}d SVI fit. {reason}"
            for day, reason in getattr(snap.vol_engine, "svi_failures", {}).items()
        ],
        "accepted_quotes": int(len(frame)),
        "maturity_range": {
            "min": int(frame.days.min()) if len(frame) else None,
            "max": int(frame.days.max()) if len(frame) else None,
        },
        "available_maturities": sorted(int(value) for value in frame.days.unique()),
        "nearest_30d_observation": _json_frame(nearest)[0] if len(nearest) else None,
        "volatility_capabilities": capabilities,
        "runtime_ms": (perf_counter() - started) * 1000,
    }


def surfaces(ticker, payload, refresh=False):
    snap = volatility_snapshots.get(ticker, refresh=refresh)
    model = payload.get("model", "svi")
    kwargs = {
        key: payload.get(key)
        for key in ("days", "strikes", "log_moneyness", "points_per_smile")
        if payload.get(key) is not None
    }
    if model.lower() == "svi" and not {"days", "strikes", "log_moneyness"} & kwargs.keys():
        # A common intersection can shrink a six-month smile to the 1d quote range.
        from .calibration import _ensure_svi

        params = _ensure_svi(snap.vol_engine)
        count = int(kwargs.get("points_per_smile", 41))
        if not 3 <= count <= 501:
            raise ValueError("points_per_smile must be between 3 and 501.")
        grid = []
        for row in params.sort_values("days").itertuples():
            support = getattr(snap.vol_engine, "svi_quotes", snap.vols_df)
            frame = support.loc[support.days == row.days]
            forward = float(frame.forward.iloc[0])
            k = np.linspace(frame.log_moneyness.min(), frame.log_moneyness.max(), count)
            x = k - row.m
            w = row.a + row.b * (row.rho * x + np.hypot(x, row.sigma))
            for money, variance in zip(k, w):
                valid = variance > 0 and np.isfinite(variance)
                grid.append({
                    "days": int(row.days), "forward": forward,
                    "log_moneyness": float(money), "strike": float(forward * np.exp(money)),
                    "volatility": sqrt(variance * 365 / row.days) if valid else None,
                    "error": None if valid else "Invalid SVI variance",
                })
    else:
        grid = surface_grid(snap, model, **kwargs)
    observed = observed_rows(snap.vol_engine)
    return {
        "model": model,
        "grid": grid,
        "observed": observed,
        "runtime_ms": getattr(snap, "calibration_runtime_ms", 0.0),
    }


def smile(ticker, days, model="svi", points=81, refresh=False):
    snap = volatility_snapshots.get(ticker, refresh=refresh)
    if model.lower() == "svi":
        from .calibration import _ensure_svi

        _ensure_svi(snap.vol_engine)
    traces = smile_traces(snap, model=model, days=days, points=points)
    metrics = []
    for day in days:
        exact = snap.vols_df[snap.vols_df.days == day]
        if exact.empty:
            continue
        k = exact.log_moneyness.to_numpy(float)
        iv = exact.iv_mid.to_numpy(float)
        forward = float(exact.forward.iloc[0])
        atm = float(np.interp(0.0, k, iv))
        metrics.append(
            {
                "days": int(day),
                "atm_iv": atm,
                "fit": getattr(snap.vol_engine, "svi_fit_stats", {}).get(int(day))
                if model.lower() == "svi" else None,
                "forward": forward,
                "atm_skew": float(
                    smile_skew(
                        float(np.interp(-0.1, k, iv)),
                        float(np.interp(0.1, k, iv)),
                    )
                ),
                "atm_curvature": float(
                    smile_curvature(
                        float(np.interp(-0.1, k, iv)),
                        atm,
                        float(np.interp(0.1, k, iv)),
                    )
                ),
            }
        )
    return {"traces": traces, "metrics": metrics}


def term_structure(ticker, log_moneyness=0.0, refresh=False):
    snap = volatility_snapshots.get(ticker, refresh=refresh)
    candidates = sorted(float(value) for value in snap.vols_df.days.unique())
    vols = np.array(
        [
            snap.vol_engine.get_svi_iv(
                day, snap.get_forward(day) * np.exp(log_moneyness)
            )
            for day in candidates
        ], dtype=float
    )
    valid = np.isfinite(vols) & (vols > 0)
    expiries = np.asarray(candidates)[valid].tolist()
    vols = vols[valid]
    if len(expiries) < 2:
        raise ValueError("Forward volatility needs two covered SVI maturities.")
    matrix = forward_volatility_matrix(
        np.asarray(expiries) / 365,
        vols,
    )
    matrix_json = [
        [
            None if not np.isfinite(value) else float(value)
            for value in row
        ]
        for row in matrix
    ]
    return {
        "traces": term_structure_traces(
            snap,
            lambda day, strike: snap.vol_engine.get_svi_iv(day, strike),
            model="svi",
            days=expiries,
            log_moneyness=log_moneyness,
        ),
        "days": expiries,
        "volatilities": vols.tolist(),
        "total_variance": (vols * vols * np.asarray(expiries) / 365).tolist(),
        "forward_volatility_matrix": matrix_json,
    }


def calibration(ticker, payload, refresh=False):
    snap = volatility_snapshots.get(ticker, refresh=refresh)
    return calibration_summary(snap, **payload)


def playground(ticker, payload, refresh=False):
    snap = volatility_snapshots.get(ticker, refresh=refresh)
    return evaluate_playground(snap, **payload)


def diagnostics_report(ticker, refresh=False):
    snap = volatility_snapshots.get(ticker, refresh=refresh)
    return diagnostics(snap)


def export_csv(ticker, refresh=False):
    """Export genuine RFC-4180 CSV with provenance and quote decisions."""
    snapshot = volatility_snapshots.get(ticker, refresh=refresh)
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(
        [
            "snapshot_id",
            "ticker",
            "mode",
            "valuation_timestamp",
            "retrieval_timestamp",
            "source",
            "calibration_status",
            "expiry",
            "days",
            "option_type",
            "strike_usd",
            "forward_usd",
            "bid_usd",
            "ask_usd",
            "mid_usd",
            "spread_percent",
            "iv_decimal",
            "total_variance",
            "wide_spread",
            "locked_market",
            "extrapolation",
        ]
    )
    capabilities = snapshot.get_volatility_capabilities()
    svi = next(
        row for row in capabilities["sources"] if row["source"] == "SVI"
    )
    calibration_status = "ELIGIBLE" if svi["eligible"] else "UNAVAILABLE"
    source = ";".join(
        f"{key}={value}"
        for key, value in sorted(snapshot.data_sources.items())
    )
    for row in snapshot.vols_df.sort_values(["days", "strike"]).itertuples():
        writer.writerow(
            [
                _csv_safe(snapshot.snapshot_id),
                _csv_safe(snapshot.ticker),
                _csv_safe(snapshot.mode),
                _csv_safe(snapshot.valuation_timestamp),
                _csv_safe(snapshot.retrieval_timestamp),
                _csv_safe(source),
                calibration_status,
                str(getattr(row, "expiry", "")),
                int(row.days),
                row.option_type,
                float(row.strike),
                float(row.forward),
                float(getattr(row, "bid", 0.0)),
                float(getattr(row, "ask", 0.0)),
                float(row.mid),
                float(getattr(row, "spread_pct", 0.0)),
                float(row.iv_mid),
                float(row.total_variance),
                bool(getattr(row, "wide_spread", False)),
                bool(getattr(row, "locked_market", False)),
                False,
            ]
        )
    if snapshot.vols_df.empty:
        writer.writerow(
            [
                _csv_safe(snapshot.snapshot_id),
                _csv_safe(snapshot.ticker),
                _csv_safe(snapshot.mode),
                _csv_safe(snapshot.valuation_timestamp),
                _csv_safe(snapshot.retrieval_timestamp),
                _csv_safe(source),
                calibration_status,
            ]
        )
    return output.getvalue()


def export_json(ticker, refresh=False):
    """Preserve the prior structured export as a distinct JSON option."""
    snapshot = volatility_snapshots.get(ticker, refresh=refresh)
    return json.dumps(
        {
            "market": volatility_snapshots.market_summary(snapshot),
            "observed": observed_rows(snapshot.vol_engine),
            "diagnostics": diagnostics(snapshot),
        },
        indent=2,
        default=str,
    )


def _csv_safe(value):
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


def density_report(ticker, days, refresh=False):
    snap = volatility_snapshots.get(ticker, refresh=refresh)
    return density_surface(snap, days)


def research_report(ticker, tickers=None, period="1y", refresh=False):
    volatility_snapshots.get(ticker, refresh=refresh)
    history = volatility_snapshots.historical_prices(
        ticker, period=period
    )
    report = research_summary(history, ticker)
    if tickers:
        frames = {}
        for symbol in tickers:
            close = volatility_snapshots.historical_prices(symbol, period=period)
            values = close["Adj Close"] if "Adj Close" in close else close["Close"]
            returns = np.diff(np.log(values.dropna().to_numpy(float)))
            rolling = pd.Series(returns).rolling(20).std() * sqrt(252)
            frames[symbol] = pd.DataFrame(
                {
                    "close": values,
                    "rv20": rolling.reindex(values.index).to_numpy(),
                }
            )
        report["multi_ticker"] = multi_ticker_history(frames)
    return report


def holdout(ticker, payload, refresh=False):
    snap = volatility_snapshots.get(ticker, refresh=refresh)
    return holdout_validation(snap, **payload)


def save_snapshot(ticker, refresh=False):
    snap = volatility_snapshots.get(ticker, refresh=refresh)
    return {"id": archive.save(snap), "snapshots": archive.list(ticker=ticker)}


def list_snapshots(ticker, limit=100):
    return archive.list(ticker=ticker, limit=limit)


def restore_snapshot(snapshot_id):
    snap = archive.restore_snapshot(snapshot_id)
    return {
        "snapshot": {
            "id": snap.snapshot_id,
            "archive_id": snap.archived_record_id,
            "mode": snap.mode,
            "ticker": snap.ticker,
            "as_of": str(snap.as_of),
            "spot": float(snap.spot),
            "checksum": snap.archive_checksum,
        },
        "diagnostics": snap.get_market_diagnostics(),
    }
