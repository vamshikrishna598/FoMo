"""Continuous, projected and discrete dividend assumptions."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp, isfinite, log
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd


def _date(value: Any) -> pd.Timestamp:
    stamp = pd.Timestamp(value)
    if pd.isna(stamp):
        raise ValueError("Dividend date must be valid")
    if stamp.tzinfo is not None:
        stamp = stamp.tz_convert("UTC").tz_localize(None)
    return stamp.normalize()


@dataclass(frozen=True)
class DividendCurve:
    valuation_date: str
    continuous_yield: float | None = None
    events: tuple[dict[str, Any], ...] = ()
    status: str = "discrete"
    source: str = "manual"
    confirmed_zero: bool = False
    projection_method: str | None = None
    warnings: tuple[str, ...] = ()
    source_timestamps: Mapping[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        _date(self.valuation_date)
        if self.continuous_yield is not None and (
            not isfinite(float(self.continuous_yield)) or float(self.continuous_yield) < 0
        ):
            raise ValueError("continuous_yield must be finite and nonnegative")
        normalised = []
        identifiers: set[tuple[str, str]] = set()
        for item in self.events:
            values = dict(item)
            stamp = _date(values.get("ex_date"))
            amount = float(values.get("amount"))
            kind = str(values.get("kind", "supplied")).lower()
            if not isfinite(amount) or amount < 0:
                raise ValueError("Dividend amounts must be finite and nonnegative")
            if kind not in {
                "announced",
                "projected",
                "historical",
                "supplied",
                "special",
            }:
                raise ValueError(f"Unsupported dividend kind: {kind}")
            key = (stamp.date().isoformat(), kind)
            if key in identifiers:
                raise ValueError("Duplicate dividend ex-date and kind")
            identifiers.add(key)
            values["ex_date"] = stamp.date().isoformat()
            values["amount"] = amount
            values["kind"] = kind
            normalised.append(values)
        normalised.sort(key=lambda value: value["ex_date"])
        object.__setattr__(self, "events", tuple(normalised))
        if self.source_timestamps is None:
            object.__setattr__(self, "source_timestamps", {})
        if self.confirmed_zero and self.events:
            raise ValueError("A confirmed-zero curve cannot contain dividend events")
        if not self.confirmed_zero and self.continuous_yield is None and not self.events:
            raise ValueError("Dividend assumption is unavailable; supply explicit zero or schedule")

    @classmethod
    def from_zero(cls, valuation_date: Any, source: str = "confirmed_zero") -> "DividendCurve":
        return cls(
            str(_date(valuation_date).date()),
            continuous_yield=0.0,
            status="confirmed_zero",
            source=source,
            confirmed_zero=True,
        )

    @classmethod
    def from_continuous_yield(
        cls,
        valuation_date: Any,
        dividend_yield: float,
        *,
        source: str = "manual_override",
    ) -> "DividendCurve":
        return cls(
            str(_date(valuation_date).date()),
            continuous_yield=float(dividend_yield),
            status="continuous_yield",
            source=source,
        )

    @classmethod
    def from_schedule(
        cls,
        valuation_date: Any,
        events: Iterable[Mapping[str, Any]],
        *,
        source: str = "supplied",
        **kwargs: Any,
    ) -> "DividendCurve":
        return cls(
            str(_date(valuation_date).date()),
            events=tuple(dict(item) for item in events),
            status="discrete",
            source=source,
            **kwargs,
        )

    @classmethod
    def from_market_calendar(
        cls,
        valuation_date: Any,
        calendar: Mapping[str, Any],
        *,
        source: str = "Yahoo Finance",
        trailing_annual_dividend: float | None = None,
        projection_horizon_days: int = 1095,
        split_dates: Sequence[str] = (),
    ) -> "DividendCurve":
        cutoff = _date(valuation_date)
        parsed: list[dict[str, Any]] = []
        for raw_date, raw_amount in dict(calendar).items():
            try:
                stamp = _date(raw_date)
                amount = float(raw_amount)
            except (TypeError, ValueError):
                continue
            if not isfinite(amount) or amount <= 0:
                continue
            parsed.append(
                {
                    "ex_date": stamp.date().isoformat(),
                    "amount": amount,
                    "kind": "historical" if stamp <= cutoff else "announced",
                }
            )
        if not parsed:
            if trailing_annual_dividend is not None and float(trailing_annual_dividend) == 0:
                return cls.from_zero(cutoff, f"{source}:confirmed_zero")
            raise ValueError("Dividend history is unavailable; zero is not confirmed")
        historical = [item for item in parsed if item["kind"] == "historical"]
        recent = sorted(historical[-24:], key=lambda item: item["ex_date"])
        projected: list[dict[str, Any]] = []
        projection_method = None
        regular = recent
        if len(recent) >= 3:
            amounts = np.asarray([item["amount"] for item in recent], dtype=float)
            median = float(np.median(amounts))
            regular = [
                item for item in recent if median == 0 or abs(item["amount"] / median - 1.0) < 1.0
            ]
            projected = [dict(item, kind="special") for item in recent if item not in regular]
        if len(regular) >= 3:
            regular_dates = [_date(item["ex_date"]) for item in regular]
            gaps = np.diff(np.asarray([stamp.to_julian_date() for stamp in regular_dates]))
            cadence = float(np.median(gaps))
            if 20 <= cadence <= 150:
                frequency = (
                    "monthly"
                    if cadence < 45
                    else "quarterly"
                    if cadence < 110
                    else "semiannual_or_irregular"
                )
                amount = float(regular[-1]["amount"])
                next_date = regular_dates[-1]
                limit = cutoff + pd.Timedelta(days=int(projection_horizon_days))
                existing_dates = {_date(item["ex_date"]) for item in parsed}
                while True:
                    next_date = next_date + pd.DateOffset(days=int(round(cadence)))
                    if next_date > limit:
                        break
                    if next_date > cutoff and next_date not in existing_dates:
                        projected.append(
                            {
                                "ex_date": next_date.date().isoformat(),
                                "amount": amount,
                                "kind": "projected",
                            }
                        )
                projection_method = (
                    f"{frequency}:{cadence:.0f}-day median cadence; last regular amount"
                )
        announced = [item for item in parsed if item["kind"] == "announced"]
        events = [
            *[item for item in parsed if item["kind"] == "historical"],
            *announced,
            *projected,
        ]
        unique = {(item["ex_date"], item["kind"]): item for item in events}
        warnings = []
        if not projected and not announced:
            warnings.append(
                "No announced future dividends or reliable payment pattern; "
                "historical cash flows are not projected."
            )
        warnings.append(
            "Projected dividends use vendor historical payments and may not reflect "
            "future board decisions, specials or split adjustments."
        )
        if split_dates:
            warnings.append(
                "Split dates found in vendor history; dividend amounts are treated "
                "on the provider's adjusted-history convention: "
                + ", ".join(str(item) for item in split_dates)
            )
        return cls(
            str(cutoff.date()),
            events=tuple(unique.values()),
            status="discrete_with_projection",
            source=source,
            projection_method=projection_method,
            warnings=tuple(warnings),
        )

    def get_dividend_schedule(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self.events]

    def _cash_events(self, days: float) -> tuple[dict[str, Any], ...]:
        origin = _date(self.valuation_date)
        end = origin + pd.Timedelta(days=float(days))
        return tuple(
            item
            for item in self.events
            if origin < _date(item["ex_date"]) <= end and float(item["amount"]) > 0
        )

    def pv_dividends(self, days: float, discount_curve: Any = None) -> float:
        total = 0.0
        origin = _date(self.valuation_date)
        for item in self._cash_events(days):
            event_day = float((_date(item["ex_date"]) - origin).days)
            factor = (
                float(discount_curve.discount_factor(event_day))
                if discount_curve is not None
                else 1.0
            )
            total += float(item["amount"]) * factor
        return float(total)

    def dividend_yield(self, spot: float, days: float, discount_curve: Any = None) -> float:
        if self.continuous_yield is not None:
            return float(self.continuous_yield)
        if float(days) <= 0:
            return 0.0
        pv = self.pv_dividends(days, discount_curve)
        spot_value = float(spot)
        if spot_value <= 0 or spot_value <= pv:
            raise ValueError("Dividend PV leaves a nonpositive prepaid forward")
        return float(-log((spot_value - pv) / spot_value) * 365.0 / float(days))

    def forward_price(
        self,
        spot: float,
        days: float,
        discount_curve: Any = None,
    ) -> float:
        spot_value = float(spot)
        if spot_value <= 0:
            raise ValueError("spot must be positive")
        if self.continuous_yield is not None:
            if discount_curve is None:
                raise ValueError("discount_curve is required")
            zero = float(discount_curve.zero_rate(days))
            return float(
                spot_value * exp((zero - float(self.continuous_yield)) * float(days) / 365.0)
            )
        if discount_curve is None:
            raise ValueError("discount_curve is required")
        prepaid = spot_value - self.pv_dividends(days, discount_curve)
        if prepaid <= 0 or not isfinite(prepaid):
            raise ValueError("Dividend schedule creates an invalid prepaid forward")
        return float(prepaid / discount_curve.discount_factor(days))

    def diagnostics(self, spot: float | None = None, days: Iterable[float] = ()) -> dict[str, Any]:
        rows = []
        for day in days:
            if spot is None or self.status == "unavailable":
                rows.append({"days": float(day), "yield": None, "pv_dividends": None})
            else:
                rows.append({"days": float(day)})
        return {
            "valuation_date": self.valuation_date,
            "status": self.status,
            "source": self.source,
            "confirmed_zero": self.confirmed_zero,
            "continuous_yield": self.continuous_yield,
            "schedule": self.get_dividend_schedule(),
            "projection_method": self.projection_method,
            "warnings": [
                *self.warnings,
                (
                    "Maturity-equivalent continuous yields preserve the forward "
                    "only at that maturity and are not dividend-forecast rates."
                ),
            ],
            "source_timestamps": dict(self.source_timestamps),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "valuation_date": self.valuation_date,
            "continuous_yield": self.continuous_yield,
            "events": list(self.events),
            "status": self.status,
            "source": self.source,
            "confirmed_zero": self.confirmed_zero,
            "projection_method": self.projection_method,
            "warnings": list(self.warnings),
            "source_timestamps": dict(self.source_timestamps),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "DividendCurve":
        return cls(**dict(payload))


def fetch_yahoo_dividend_data(ticker_symbol: str, time_horizon_years: float):
    """Compatibility wrapper retained for existing callers."""
    from derivpricing.marketdata.quotes import YahooFinanceQuotes

    market = YahooFinanceQuotes.get_dividend_market_data(ticker_symbol)
    curve = DividendCurve.from_market_calendar(
        pd.Timestamp.today().date(),
        market["calendar"],
        trailing_annual_dividend=market["trailing_annual_dividend"],
        projection_horizon_days=int(float(time_horizon_years) * 365),
    )
    return market["trailing_annual_dividend_yield"], curve.get_dividend_schedule()
