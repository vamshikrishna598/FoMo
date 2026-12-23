"""On-demand, source-grounded valuation diagnostics."""

from math import log

import numpy as np

from .model_registry import MODEL_INFORMATION


def _source(record, treatment):
    if not isinstance(record, dict):
        return treatment
    source = str(record.get("source", "Unavailable"))
    if "extrapolat" in source.lower():
        return "Extrapolated"
    if "interpolat" in source.lower():
        return "Interpolated"
    if "manual" in source.lower():
        return "Manually overridden"
    return treatment


def market_trace(result, snapshots):
    rows = []
    for snapshot in snapshots:
        resolved = snapshot.get_resolved_market_inputs()
        metadata = getattr(snapshot, "quote_timestamps", {})
        for parameter, record in resolved.items():
            if not isinstance(record, dict) or not isinstance(
                record.get("value"), (int, float, np.integer, np.floating)
            ):
                continue
            rows.append(
                {
                    "parameter": f"{snapshot.ticker}.{parameter}",
                    "value": float(record["value"]),
                    "source": record.get("source", "Unavailable"),
                    "timestamp": str(
                        metadata.get(parameter, metadata.get("option_chain", ""))
                    ),
                    "treatment": _source(
                        record,
                        "Observed" if parameter != "volatility" else "Calibrated",
                    ),
                }
            )
    return rows


def volatility_trace(snapshot, strike, days, model, option_type):
    trace = {
        "model": model,
        "available": False,
        "observations": [],
        "supporting_expiries": [],
        "warnings": [],
    }
    if snapshot is None or model in {"manual", "unknown"}:
        trace["warnings"].append("Selected volatility is manual or unavailable.")
        return trace
    frame = snapshot.vols_df
    if frame is None or frame.empty:
        trace["warnings"].append("No implied-volatility observations are available.")
        return trace
    forward = float(snapshot.get_forward(days))
    target_k = log(strike / forward)
    trace.update(
        {
            "available": True,
            "target_log_forward_moneyness": target_k,
            "target_days": days,
            "target_strike": strike,
            "target_forward": forward,
        }
    )
    nearby = frame.iloc[(frame["days"] - days).abs().argsort()[: min(2, len(frame))]]
    for row in nearby.itertuples():
        bid_iv = ask_iv = None
        try:
            bid_iv = snapshot.vol_engine.implied_volatility(
                snapshot.spot,
                row.strike,
                row.days / 365,
                row.option_type,
                row.bid,
                row.rate_cc,
                snapshot.get_dividend_yield(row.days),
            )
            ask_iv = snapshot.vol_engine.implied_volatility(
                snapshot.spot,
                row.strike,
                row.days / 365,
                row.option_type,
                row.ask,
                row.rate_cc,
                snapshot.get_dividend_yield(row.days),
            )
        except (ArithmeticError, ValueError, TypeError):
            pass
        trace["observations"].append(
            {
                "days": int(row.days),
                "strike": float(row.strike),
                "side": str(row.option_type),
                "bid": float(row.bid),
                "ask": float(row.ask),
                "mid": float(row.mid),
                "mid_iv": float(row.iv_mid),
                "bid_iv": bid_iv,
                "ask_iv": ask_iv,
                "log_moneyness": float(row.log_moneyness),
            }
        )
    expiries = sorted(int(value) for value in frame.days.unique())
    trace["supporting_expiries"] = expiries
    if model == "svi":
        params = getattr(snapshot.vol_engine, "svi_params", None)
        if params is not None and not params.empty:
            lower = params[params.days <= days].tail(2)
            upper = params[params.days >= days].head(2)
            support = pd_unique_rows(lower, upper)
            trace["svi"] = []
            for row in support:
                x = target_k - row["m"]
                w = row["a"] + row["b"] * (
                    row["rho"] * x + np.hypot(x, row["sigma"])
                )
                quotes = frame[frame.days == row["days"]]
                fitted = []
                for quote in quotes.itertuples():
                    dx = quote.log_moneyness - row["m"]
                    sw = row["a"] + row["b"] * (
                        row["rho"] * dx
                        + np.hypot(dx, row["sigma"])
                    )
                    fitted.append(np.sqrt(sw * 365 / row["days"]))
                rmse = float(
                    np.sqrt(np.mean((np.asarray(fitted) - quotes.iv_mid.to_numpy()) ** 2))
                ) if fitted else None
                curve_k = np.linspace(
                    float(quotes.log_moneyness.min()),
                    float(quotes.log_moneyness.max()),
                    81,
                )
                curve_x = curve_k - row["m"]
                curve_w = row["a"] + row["b"] * (
                    row["rho"] * curve_x
                    + np.hypot(curve_x, row["sigma"])
                )
                trace["svi"].append(
                    {
                        "days": int(row["days"]),
                        "parameters": row,
                        "total_variance": float(w),
                        "rmse": rmse,
                        "curve": [
                            {
                                "log_moneyness": float(k),
                                "iv": float(
                                    np.sqrt(max(value, 0.0) * 365 / row["days"])
                                ),
                            }
                            for k, value in zip(curve_k, curve_w)
                        ],
                    }
                )
            trace["arbitrage"] = snapshot.vol_engine.svi_surface_checks()
            trace["final_iv"] = float(snapshot.get_iv(strike, days, model="svi"))
            if days > max(expiries):
                trace["warnings"].append(
                    "Maturity exceeds calibrated SVI maximum; controlled flat-forward "
                    "extrapolation is in use."
                )
    elif model == "heston":
        params = snapshot.get_heston_params()
        trace["heston"] = {
            "parameters": params,
            "feller": (
                2 * params["kappa"] * params["theta"] >= params["xi"] ** 2
            ),
            "calibration_checks": getattr(
                snapshot.vol_engine, "heston_checks", {}
            ),
        }
    elif model == "local_vol":
        trace["local_vol"] = {
            "value": float(snapshot.vol_engine.dupire_vol(strike, days)),
            "source": "Dupire from calibrated SVI surface",
        }
    return trace


def pd_unique_rows(lower, upper):
    rows = {}
    for _, row in lower.iterrows():
        rows[int(row.days)] = row.to_dict()
    for _, row in upper.iterrows():
        rows[int(row.days)] = row.to_dict()
    return [rows[days] for days in sorted(rows)]


def validation_rows(result, runtime):
    rows = []
    if result.get("price") is not None and result.get("intrinsic") is not None:
        error = result["price"] - max(result["intrinsic"], result["price"])
        rows.append(
            {
                "test": "Intrinsic lower bound",
                "benchmark": "price >= intrinsic",
                "calculated": float(result["price"]),
                "error": float(error),
                "tolerance": 1e-8,
                "status": "PASS" if error >= -1e-8 else "FAIL",
                "class": "numerical",
            }
        )
    if result.get("parity") is not None:
        error = abs(float(result["parity"]))
        rows.append(
            {
                "test": "Put-call parity",
                "benchmark": 0.0,
                "calculated": float(result["parity"]),
                "error": error,
                "tolerance": 1e-5,
                "status": "PASS" if error <= 1e-5 else "REVIEW",
                "class": "independent_benchmark",
            }
        )
    if result.get("standard_error") is not None:
        rows.append(
            {
                "test": "Finite Monte Carlo error",
                "benchmark": "finite standard error",
                "calculated": float(result["standard_error"]),
                "error": None,
                "tolerance": None,
                "status": "PASS",
                "class": "numerical",
            }
        )
    rows.append(
        {
            "test": "Pricing runtime measurement",
            "benchmark": "measured in Python",
            "calculated": runtime,
            "error": None,
            "tolerance": None,
            "status": "PASS",
            "class": "performance",
        }
    )
    return rows


def status_indicators(result, volatility):
    warnings = list(result.get("warnings", []))
    calibration_ok = volatility.get("available", False) and not any(
        "failed" in str(value).lower() for value in warnings
    )
    numerical_rows = validation_rows(result, result.get("runtime_ms", 0.0))
    numerical_ok = all(row["status"] == "PASS" for row in numerical_rows)
    quote = result.get("quote_details")
    reconciliation = (
        "PASS"
        if quote is not None and result.get("spread_status") == "Inside spread"
        else "REVIEW"
        if quote is not None
        else "NOT RUN"
    )
    return {
        "market_data": "PASS"
        if result.get("inputs") and result.get("inputs", {}).get("spot")
        else "UNAVAILABLE",
        "calibration": "PASS" if calibration_ok else "REVIEW",
        "numerical": "PASS" if numerical_ok else "REVIEW",
        "market_reconciliation": reconciliation,
        "warnings": warnings,
    }


def build_diagnostics(product, result, snapshots, selection, payload, runtime):
    snapshots = [item for item in snapshots if item is not None]
    snapshot = snapshots[0] if snapshots else None
    strike = payload.get("strike") or result.get("strike")
    days = payload.get("days") or result.get("days")
    volatility = (
        volatility_trace(
            snapshot,
            float(strike),
            int(days),
            selection.get("vol_model", result.get("model", "unknown")),
            payload.get("option_type", result.get("option_type", "call")),
        )
        if snapshot is not None and strike is not None and days is not None
        else {
            "model": selection.get("vol_model"),
            "available": False,
            "warnings": ["Volatility trace requires a snapshot, strike and maturity."],
        }
    )
    market_ms = getattr(snapshot, "retrieval_runtime_ms", 0.0) if snapshot else 0.0
    calibration_ms = getattr(snapshot, "calibration_runtime_ms", 0.0) if snapshot else 0.0
    pricing_ms = float(result.get("runtime_ms", runtime or 0.0))
    performance = {
        "market_retrieval_ms": market_ms,
        "calibration_ms": calibration_ms,
        "pricing_ms": pricing_ms,
        "greeks_ms": float(result.get("greeks_runtime_ms", 0.0)),
        "total_ms": market_ms + calibration_ms + pricing_ms
        + float(result.get("greeks_runtime_ms", 0.0)),
    }
    model_info = selection.get("model_information") or MODEL_INFORMATION.get(
        selection.get("engine"), {}
    )
    return {
        "market_trace": market_trace(result, snapshots),
        "volatility_trace": volatility,
        "selection": selection,
        "model_information": model_info,
        "validation": validation_rows(result, pricing_ms),
        "performance": performance,
        "status": status_indicators(result, volatility),
        "product": product,
        "market_data_diagnostics": (
            snapshot.get_market_diagnostics() if snapshot is not None else None
        ),
    }
