"""Financial quote-quality and volatility-source eligibility diagnostics."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

import numpy as np
import pandas as pd

OCC_SYMBOL = re.compile(
    r"^(?P<root>.+?)(?P<expiry>\d{6})(?P<side>[CP])(?P<strike>\d{8})$"
)


def parse_contract_symbol(value: Any) -> dict[str, Any] | None:
    """Parse an OCC-style Yahoo option symbol without guessing malformed values."""
    match = OCC_SYMBOL.fullmatch(str(value or "").strip().upper())
    if match is None:
        return None
    try:
        expiry = pd.to_datetime(match.group("expiry"), format="%y%m%d")
    except ValueError:
        return None
    return {
        "root": match.group("root"),
        "expiry": expiry.normalize(),
        "option_type": "call" if match.group("side") == "C" else "put",
        "strike": float(match.group("strike")) / 1000.0,
    }


def _side(value: Any, parsed: dict[str, Any] | None) -> str:
    if parsed is not None:
        return parsed["option_type"]
    text = str(value or "").strip().lower()
    return text if text in {"call", "put"} else ""


def _reason_counts(rejections: list[dict[str, Any]]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for row in rejections:
        counts.update(row.get("rejection_reasons", ()))
    return dict(sorted(counts.items()))


def clean_option_chain_with_funnel(
    frame: pd.DataFrame, as_of: Any
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Return financially valid quotes and a reconciled, non-lossy quality funnel."""
    raw = frame.copy(deep=True)
    as_of_stamp = pd.Timestamp(as_of)
    if as_of_stamp.tzinfo is not None:
        as_of_stamp = as_of_stamp.tz_localize(None)
    as_of_stamp = as_of_stamp.normalize()

    records: list[dict[str, Any]] = []
    retained: list[int] = []
    duplicate_mask = (
        raw["contractSymbol"].astype(str).duplicated(keep=False)
        if "contractSymbol" in raw
        else pd.Series(False, index=raw.index)
    )
    accepted_symbols: set[str] = set()

    for position, (index, row) in enumerate(raw.iterrows()):
        symbol_value = row.get("contractSymbol", row.get("contract_symbol", ""))
        symbol = str(symbol_value or "")
        parsed = parse_contract_symbol(symbol)
        bid_value = pd.to_numeric(pd.Series([row.get("bid")]), errors="coerce").iloc[0]
        ask_value = pd.to_numeric(pd.Series([row.get("ask")]), errors="coerce").iloc[0]
        strike_value = (
            pd.to_numeric(pd.Series([row.get("strike")]), errors="coerce").iloc[0]
        )
        reasons: list[str] = []
        first_stage = None

        def reject(code: str, stage: str) -> None:
            nonlocal first_stage
            if code not in reasons:
                reasons.append(code)
            if first_stage is None:
                first_stage = stage

        supplied_side = row.get(
            "option_type", row.get("optionType", row.get("type", ""))
        )
        if parsed is None:
            reject("INVALID_SYMBOL", "contract")
        else:
            if supplied_side and _side(supplied_side, None) not in {
                "",
                parsed["option_type"],
            }:
                reject("OPTION_TYPE_MISMATCH", "contract")
            if pd.notna(strike_value) and not np.isclose(
                float(strike_value), parsed["strike"], rtol=0.0, atol=5e-7
            ):
                reject("SYMBOL_STRIKE_MISMATCH", "contract")

        contract_size = str(row.get("contractSize", "REGULAR") or "").upper()
        if contract_size != "REGULAR":
            reject("UNSUPPORTED_CONTRACT_TYPE", "contract")
        if str(row.get("currency", "USD") or "").upper() != "USD":
            reject("NON_USD", "contract")
        if not is_number(strike_value) or float(strike_value) <= 0:
            reject("INVALID_STRIKE", "contract")
        if bool(duplicate_mask.iloc[position]):
            # Keep the first complete occurrence while recording every duplicate.
            if symbol in accepted_symbols:
                reject("DUPLICATE_CONTRACT", "contract")

        if not is_number(bid_value):
            reject("MISSING_BID", "quote")
        elif float(bid_value) == 0:
            reject("ZERO_BID", "quote")
        elif float(bid_value) < 0:
            reject("NEGATIVE_BID", "quote")
        if not is_number(ask_value):
            reject("MISSING_ASK", "quote")
        elif float(ask_value) == 0:
            reject("ZERO_ASK", "quote")
        elif float(ask_value) < 0:
            reject("NEGATIVE_ASK", "quote")
        if is_number(bid_value) and is_number(ask_value):
            if float(ask_value) < float(bid_value):
                reject("CROSSED_MARKET", "quote")
            elif float(ask_value) == float(bid_value) and float(bid_value) > 0:
                pass

        expiry = parsed["expiry"] if parsed is not None else pd.NaT
        vendor_expiry = pd.to_datetime(row.get("expirationDate"), errors="coerce")
        if pd.isna(expiry) and pd.notna(vendor_expiry):
            expiry = vendor_expiry.normalize()
        if pd.isna(expiry):
            reject("MISSING_EXPIRY", "maturity")
        elif expiry <= as_of_stamp:
            reject("EXPIRED_CONTRACT", "maturity")
        elif pd.notna(vendor_expiry) and expiry != vendor_expiry.normalize():
            reject("EXPIRY_MISMATCH", "maturity")

        locked = bool(
            is_number(bid_value)
            and is_number(ask_value)
            and float(bid_value) > 0
            and float(ask_value) == float(bid_value)
        )
        if not reasons:
            accepted_symbols.add(symbol)
            retained.append(index)
        records.append(
            {
                "row_number": int(position),
                "contract_symbol": symbol,
                "expiry": expiry.isoformat() if pd.notna(expiry) else None,
                "option_type": _side(supplied_side, parsed),
                "strike": float(strike_value) if is_number(strike_value) else None,
                "bid": float(bid_value) if is_number(bid_value) else None,
                "ask": float(ask_value) if is_number(ask_value) else None,
                "retained": not reasons,
                "flags": ["LOCKED_MARKET"] if locked else [],
                "first_failure_stage": first_stage,
                "rejection_reasons": reasons,
            }
        )

    clean_rows = []
    for index, record in zip(raw.index, records):
        if not record["retained"]:
            continue
        parsed = parse_contract_symbol(record["contract_symbol"])
        source = raw.loc[index]
        bid = float(source["bid"])
        ask = float(source["ask"])
        expiry = pd.Timestamp(record["expiry"]).normalize()
        mid = (bid + ask) / 2.0
        clean_rows.append(
            {
                "expiry": expiry,
                "option_type": parsed["option_type"] if parsed else record["option_type"],
                "strike": float(source["strike"]),
                "bid": bid,
                "ask": ask,
                "mid": mid,
                "spread_pct": 0.0 if mid == 0 else ((ask - bid) / mid) * 100.0,
                "days": int((expiry - as_of_stamp).days),
                "years_act365": float((expiry - as_of_stamp).days) / 365.0,
                "wide_spread": bool(mid > 0 and ((ask - bid) / mid) * 100.0 > 20),
                "locked_market": "LOCKED_MARKET" in record["flags"],
                "contract_symbol": record["contract_symbol"],
                "volume": source.get("volume", 0),
                "openInterest": source.get("openInterest", 0),
                "lastTradeDate": source.get("lastTradeDate", pd.NaT),
                "inTheMoney": source.get("inTheMoney", False),
            }
        )
    clean = pd.DataFrame(clean_rows, columns=(
        "expiry",
        "option_type",
        "strike",
        "bid",
        "ask",
        "mid",
        "spread_pct",
        "days",
        "years_act365",
        "wide_spread",
        "locked_market",
        "contract_symbol",
        "volume",
        "openInterest",
        "lastTradeDate",
        "inTheMoney",
    ))
    if clean.empty:
        clean = clean.reset_index(drop=True)

    rejected = [row for row in records if not row["retained"]]
    retained_records = [row for row in records if row["retained"]]
    reasons = _reason_counts(rejected)
    summary = {
        "raw_quotes": int(len(raw)),
        "raw_calls": int(sum(row["option_type"] == "call" for row in records)),
        "raw_puts": int(sum(row["option_type"] == "put" for row in records)),
        "missing_bids": int(reasons.get("MISSING_BID", 0)),
        "missing_asks": int(reasons.get("MISSING_ASK", 0)),
        "zero_bids": int(reasons.get("ZERO_BID", 0)),
        "zero_asks": int(reasons.get("ZERO_ASK", 0)),
        "negative_quotes": int(
            reasons.get("NEGATIVE_BID", 0) + reasons.get("NEGATIVE_ASK", 0)
        ),
        "locked_markets": int(
            sum("LOCKED_MARKET" in row["flags"] for row in records)
        ),
        "crossed_markets": int(reasons.get("CROSSED_MARKET", 0)),
        "duplicate_contracts": int(duplicate_mask.sum()),
        "unsupported_contract_types": int(
            reasons.get("UNSUPPORTED_CONTRACT_TYPE", 0)
        ),
        "incorrect_symbol_parsing": int(
            reasons.get("INVALID_SYMBOL", 0)
            + reasons.get("SYMBOL_STRIKE_MISMATCH", 0)
            + reasons.get("OPTION_TYPE_MISMATCH", 0)
        ),
        "expired_contracts": int(reasons.get("EXPIRED_CONTRACT", 0)),
        "non_usd_contracts": int(reasons.get("NON_USD", 0)),
        "wide_spreads": int(clean["wide_spread"].sum()) if not clean.empty else 0,
        "financially_valid": int(len(clean)),
        "rejected": int(len(rejected)),
    }
    by_expiry = []
    expiry_series = pd.Series(
        [row["expiry"] for row in records], dtype="object"
    )
    for expiry_value, positions in expiry_series.groupby(expiry_series).groups.items():
        subset = [records[int(position)] for position in positions]
        expiry_rejections = [row for row in subset if not row["retained"]]
        expiry_reasons = _reason_counts(expiry_rejections)
        by_expiry.append(
            {
                "expiry": expiry_value,
                "raw_quotes": len(subset),
                "raw_calls": sum(
                    row["option_type"] == "call" for row in subset
                ),
                "raw_puts": sum(
                    row["option_type"] == "put" for row in subset
                ),
                "missing_bids": expiry_reasons.get("MISSING_BID", 0),
                "missing_asks": expiry_reasons.get("MISSING_ASK", 0),
                "zero_bids": expiry_reasons.get("ZERO_BID", 0),
                "zero_asks": expiry_reasons.get("ZERO_ASK", 0),
                "negative_quotes": (
                    expiry_reasons.get("NEGATIVE_BID", 0)
                    + expiry_reasons.get("NEGATIVE_ASK", 0)
                ),
                "locked_markets": sum(
                    "LOCKED_MARKET" in row["flags"] for row in subset
                ),
                "crossed_markets": expiry_reasons.get("CROSSED_MARKET", 0),
                "retained": sum(row["retained"] for row in subset),
                "rejected": len(expiry_rejections),
                "rejection_reason_counts": expiry_reasons,
            }
        )
    by_expiry.sort(key=lambda row: str(row["expiry"] or ""))
    report = {
        "schema_version": 1,
        "as_of": as_of_stamp.isoformat(),
        "summary": summary,
        "stages": [
            {"stage": "RAW_VENDOR", "count": int(len(raw))},
            {
                "stage": "FINANCIAL_QUOTE_VALID",
                "count": int(len(retained_records)),
            },
        ],
        "rejection_reason_counts": reasons,
        "rejections": rejected,
        "quote_flags": [
            {
                "contract_symbol": row["contract_symbol"],
                "flags": row["flags"],
            }
            for row in records
            if row["flags"]
        ],
        "by_expiry": by_expiry,
        "reconciles": len(raw)
        == summary["financially_valid"] + summary["rejected"],
    }
    clean.attrs["quote_funnel"] = report
    return clean, report


def is_number(value: Any) -> bool:
    try:
        return bool(pd.notna(value) and np.isfinite(float(value)))
    except (TypeError, ValueError):
        return False


def _maturity_capabilities(frame: pd.DataFrame) -> list[dict[str, Any]]:
    result = []
    if frame is None or frame.empty:
        return result
    for days, group in frame.groupby("days", sort=True):
        strikes = int(group.strike.nunique())
        sides = (
            sorted(str(value) for value in group.option_type.unique())
            if "option_type" in group
            else []
        )
        result.append(
            {
                "days": int(days),
                "observations": int(len(group)),
                "unique_strikes": strikes,
                "sides": sides,
                "moneyness_min": float(group.log_moneyness.min()),
                "moneyness_max": float(group.log_moneyness.max()),
                "svi_eligible": strikes >= 5,
            }
        )
    return result


def volatility_capability_matrix(
    vols_df: pd.DataFrame,
    *,
    svi_params: pd.DataFrame | None = None,
    manual_volatility: Any = None,
) -> dict[str, Any]:
    """Central source eligibility used by snapshots, engines and UI services."""
    frame = vols_df.copy() if isinstance(vols_df, pd.DataFrame) else pd.DataFrame()
    maturities = _maturity_capabilities(frame)
    observations = int(len(frame))
    unique_strikes = int(frame.strike.nunique()) if observations else 0
    calibrated_days = (
        sorted(int(value) for value in svi_params.days.unique())
        if isinstance(svi_params, pd.DataFrame)
        and not svi_params.empty
        and "days" in svi_params
        else []
    )
    svi_days = sorted(
        set([row["days"] for row in maturities if row["svi_eligible"]])
        | set(calibrated_days)
    )
    multi_strike_days = [
        row["days"] for row in maturities if row["unique_strikes"] >= 3
    ]
    sources = [
        {
            "source": "EXACT_MARKET_IV",
            "available": observations > 0,
            "observations": observations,
            "unique_strikes": unique_strikes,
            "maturity_coverage": len(maturities),
            "eligible": observations > 0,
            "reason": None
            if observations
            else "No independently inverted market IV observation.",
            "interpolation_eligible": False,
            "extrapolation_eligible": False,
            "selection_rule": "Matching strike, maturity and option side are required.",
        },
        {
            "source": "LINEAR_INTERPOLATION",
            "available": bool(multi_strike_days),
            "observations": observations,
            "unique_strikes": unique_strikes,
            "maturity_coverage": len(multi_strike_days),
            "eligible": bool(multi_strike_days),
            "reason": None
            if multi_strike_days
            else "Each interpolation maturity requires at least three unique strikes.",
            "interpolation_eligible": bool(multi_strike_days),
            "extrapolation_eligible": False,
            "eligible_days": multi_strike_days,
        },
        {
            "source": "SVI",
            "available": bool(svi_days),
            "observations": int(
                frame[frame.days.isin(svi_days)].shape[0] if observations else 0
            ),
            "unique_strikes": unique_strikes,
            "maturity_coverage": len(svi_days),
            "eligible": bool(svi_days),
            "reason": None
            if svi_days
            else "SVI requires at least five unique strikes in a maturity.",
            "interpolation_eligible": bool(svi_days),
            "extrapolation_eligible": bool(len(svi_days) >= 2),
            "eligible_days": svi_days,
            "calibrated_days": calibrated_days,
            "calibration_convergence": bool(calibrated_days),
        },
        {
            "source": "LOCAL_VOLATILITY",
            "available": len(svi_days) >= 2,
            "observations": observations,
            "unique_strikes": unique_strikes,
            "maturity_coverage": len(svi_days),
            "eligible": len(svi_days) >= 2,
            "reason": None
            if len(svi_days) >= 2
            else "Local volatility requires at least two SVI-eligible maturities.",
            "interpolation_eligible": len(svi_days) >= 2,
            "extrapolation_eligible": False,
        },
        {
            "source": "HESTON",
            "available": observations >= 6 and len(maturities) >= 2,
            "observations": observations,
            "unique_strikes": unique_strikes,
            "maturity_coverage": len(maturities),
            "eligible": observations >= 6 and len(maturities) >= 2,
            "reason": None
            if observations >= 6 and len(maturities) >= 2
            else (
                "Heston calibration requires at least six valid IV "
                "observations across two maturities."
            ),
            "interpolation_eligible": observations >= 6 and len(maturities) >= 2,
            "extrapolation_eligible": False,
        },
        {
            "source": "MANUAL",
            "available": manual_volatility is not None,
            "observations": 1 if manual_volatility is not None else 0,
            "unique_strikes": 0,
            "maturity_coverage": 0,
            "eligible": manual_volatility is not None,
            "reason": None
            if manual_volatility is not None
            else "No explicit manual volatility was supplied.",
            "interpolation_eligible": False,
            "extrapolation_eligible": False,
            "scenario_label": (
                "explicit manual volatility"
                if manual_volatility is not None
                else None
            ),
        },
    ]
    for source in sources:
        source.setdefault("calibration_convergence", None)
        source.setdefault("parameter_stability", None)
        source.setdefault("arbitrage_diagnostics", "NOT_RUN")
        source.setdefault(
            "data_quality_assessment",
            "ELIGIBLE" if source["eligible"] else "INSUFFICIENT",
        )
    return {
        "observations": observations,
        "unique_strikes": unique_strikes,
        "maturities": maturities,
        "svi_eligible_observations": int(
            frame[frame.days.isin(svi_days)].shape[0] if observations else 0
        ),
        "svi_eligible_maturities": int(len(svi_days)),
        "sources": sources,
    }


def require_volatility_source(
    frame: pd.DataFrame, source: str, *, svi_params: pd.DataFrame | None = None
) -> None:
    """Raise a traceable error when the centralized capability is unavailable."""
    matrix = volatility_capability_matrix(frame, svi_params=svi_params)
    normalized = source.strip().upper().replace(" ", "_")
    aliases = {
        "LINEAR": "LINEAR_INTERPOLATION",
        "LOCAL_VOL": "LOCAL_VOLATILITY",
        "MARKET_IV": "EXACT_MARKET_IV",
    }
    normalized = aliases.get(normalized, normalized)
    item = next((row for row in matrix["sources"] if row["source"] == normalized), None)
    if item is None:
        raise ValueError(f"Unknown volatility source: {source}")
    if not item["eligible"]:
        raise ValueError(f"{normalized} unavailable: {item['reason']}")


def historical_data_capability_matrix() -> list[dict[str, Any]]:
    """Describe supported historical integrity without claiming vendor history."""
    return [
        {
            "capability": "Current live observations",
            "source": "LIVE",
            "supported": True,
            "cutoff": "Retrieval-time market state",
            "limitations": "Vendor quote observation time may be incomplete.",
        },
        {
            "capability": "Immutable archived point-in-time snapshot",
            "source": "ARCHIVED",
            "supported": True,
            "cutoff": "Archived valuation timestamp",
            "limitations": "Availability depends on prior archived snapshots.",
        },
        {
            "capability": "Latest eligible immutable snapshot",
            "source": "LAST_KNOWN_GOOD",
            "supported": True,
            "cutoff": "Explicit prior valuation timestamp with age",
            "limitations": "Never current; stale warning is required.",
        },
        {
            "capability": "Explicit historical manual input",
            "source": "MANUAL",
            "supported": True,
            "cutoff": "Caller-provided as-of timestamp",
            "limitations": "Completeness and provenance rely on caller evidence.",
        },
        {
            "capability": "Synthetic educational scenario",
            "source": "DEMO",
            "supported": True,
            "cutoff": "Fixed deterministic fixture",
            "limitations": "Not market data and not suitable for valuation.",
        },
        {
            "capability": "Yahoo historical option chains",
            "source": "VENDOR_HISTORICAL_OPTIONS",
            "supported": False,
            "cutoff": "Unavailable",
            "limitations": (
                "Current Yahoo chains are never relabeled as historical; "
                "no historical option-chain fabrication is attempted."
            ),
        },
        {
            "capability": "Network fallback during archive restoration",
            "source": "ALL_ARCHIVED_MODES",
            "supported": False,
            "cutoff": "N/A",
            "limitations": "Archived restoration is explicitly network-free.",
        },
        {
            "capability": "Future-dated curves, dividends or correlations",
            "source": "HISTORICAL_CUTOFF_CONTROL",
            "supported": False,
            "cutoff": "Strict as-of end of day",
            "limitations": "Inputs crossing cutoff are rejected, not clipped.",
        },
    ]
