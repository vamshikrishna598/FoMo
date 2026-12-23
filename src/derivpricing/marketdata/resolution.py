"""Explicit, non-mixing market snapshot resolution policy."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

import pandas as pd

from derivpricing.marketdata.snapshot import MarketSnapshot

SNAPSHOT_MODES = ("LIVE", "LAST_KNOWN_GOOD", "ARCHIVED", "MANUAL", "DEMO")


@dataclass(frozen=True)
class MarketDataResolutionPolicy:
    """One requested mode; fallback is never implicit."""

    mode: str = "LIVE"
    archive_snapshot_id: int | None = None
    max_stale_days: float | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        selected = str(self.mode).strip().upper()
        if selected not in SNAPSHOT_MODES:
            raise ValueError(f"mode must be one of {', '.join(SNAPSHOT_MODES)}")
        object.__setattr__(self, "mode", selected)
        if selected == "ARCHIVED" and self.archive_snapshot_id is None:
            raise ValueError("ARCHIVED mode requires archive_snapshot_id")
        if self.max_stale_days is not None and float(self.max_stale_days) < 0:
            raise ValueError("max_stale_days must be nonnegative")


def resolve_market_snapshot(
    ticker: str,
    policy: MarketDataResolutionPolicy | str,
    *,
    live_factory: Callable[[str], MarketSnapshot] = MarketSnapshot,
    archive: Any = None,
    manual_inputs: dict[str, Any] | None = None,
    demo_factory: Callable[[str], MarketSnapshot] | None = None,
) -> MarketSnapshot:
    """Resolve exactly one complete coherent snapshot unit."""
    if isinstance(policy, str):
        policy = MarketDataResolutionPolicy(policy)
    elif not isinstance(policy, MarketDataResolutionPolicy):
        raise TypeError("policy must be a mode string or MarketDataResolutionPolicy")

    selected = policy.mode
    if selected == "LIVE":
        snapshot = live_factory(ticker)
    elif selected in {"LAST_KNOWN_GOOD", "ARCHIVED"}:
        if archive is None:
            raise ValueError(f"{selected} mode requires a snapshot archive")
        if selected == "ARCHIVED":
            snapshot = archive.restore_snapshot(policy.archive_snapshot_id)
        else:
            restore = getattr(archive, "latest_eligible_snapshot", None)
            if restore is None:
                restore = getattr(archive, "restore_latest_eligible", None)
            if restore is None:
                raise ValueError("Archive does not support last-known-good selection")
            snapshot = restore(
                ticker,
                max_stale_days=policy.max_stale_days,
            )
        snapshot.mode = selected
    elif selected == "MANUAL":
        if not manual_inputs:
            raise ValueError("MANUAL mode requires complete explicit market inputs")
        snapshot = MarketSnapshot(str(ticker), mode="MANUAL", **manual_inputs)
    else:
        if demo_factory is None:
            demo_factory = create_demo_snapshot
        snapshot = demo_factory(str(ticker))
    snapshot.resolution_mode = selected
    snapshot.resolution_warnings = list(policy.warnings)
    if selected == "DEMO":
        snapshot.resolution_warnings.append(
            "SYNTHETIC DEMO data: not for valuation, calibration or trading."
        )
    return snapshot


def create_demo_snapshot(
    ticker: str, *, valuation_date: str | date = "2025-01-02"
) -> MarketSnapshot:
    """Create a deterministic, explicitly synthetic educational snapshot."""
    from derivpricing.models.black_scholes import BlackScholesModel

    origin = pd.Timestamp(valuation_date).normalize()
    spot = 100.0
    rate = 0.03
    rows = []
    for days in (30, 90, 180):
        time = days / 365.0
        forward = spot * (1.03**time)
        for ratio in (0.70, 0.80, 0.90, 1.00, 1.10, 1.20, 1.30):
            strike = forward * ratio
            side = "put" if strike < forward else "call"
            volatility = 0.22 + 0.03 * abs(ratio - 1.0)
            model = BlackScholesModel(
                spot, strike, rate, volatility, time, dividend_yield=0.0
            )
            mid = float(
                model.BSM_put() if side == "put" else model.BSM_call()
            )
            rows.append(
                {
                    "days": days,
                    "strike": strike,
                    "mid": mid,
                    "bid": max(mid - 0.05, 0.001),
                    "ask": mid + 0.05,
                    "option_type": side,
                    "expiry": origin + pd.Timedelta(days=days),
                    "contract_symbol": (
                        f"{ticker.upper()}{(origin + pd.Timedelta(days=days)):%y%m%d}"
                        f"{'C' if side == 'call' else 'P'}"
                        f"{round(strike * 1000):08d}"
                    ),
                    "locked_market": False,
                    "wide_spread": False,
                    "spread_pct": 1.0,
                    "volume": 100,
                    "openInterest": 100,
                    "lastTradeDate": origin,
                }
            )
    return MarketSnapshot(
        ticker,
        spot=spot,
        option_chain=pd.DataFrame(rows),
        rate_curve={"1M": rate, "1Y": rate},
        dividend_yield=0.0,
        as_of=origin,
        mode="DEMO",
        data_sources={
            "spot": "SYNTHETIC_DEMO",
            "option_chain": "SYNTHETIC_DEMO",
            "rates": "SYNTHETIC_DEMO",
            "dividend_yield": "SYNTHETIC_DEMO",
        },
        valuation_timestamp=f"{origin.date()}T16:00:00+00:00",
    )
