"""Bootstrapped discount curves with explicit Treasury-proxy provenance."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from math import exp, isfinite, log
from typing import Any, Mapping

import numpy as np
import pandas as pd

TENOR_DAYS = {
    "d": 1.0,
    "w": 7.0,
    "m": 365.0 / 12.0,
    "mo": 365.0 / 12.0,
    "month": 365.0 / 12.0,
    "y": 365.0,
    "yr": 365.0,
    "year": 365.0,
}


def tenor_days(value: Any) -> float | None:
    text = str(value).strip().lower().replace("months", "month").replace("years", "year")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(d|w|m|mo|month|y|yr|year)s?", text)
    if match is None:
        return None
    return float(match.group(1)) * TENOR_DAYS[match.group(2)]


def _dated_tenor_days(value: Any, valuation_date: str | None) -> float | None:
    if valuation_date is None:
        return tenor_days(value)
    text = str(value).strip().lower().replace("months", "month").replace("years", "year")
    match = re.fullmatch(r"(\d+)\s*(m|mo|month|y|yr|year)s?", text)
    if match is None:
        return tenor_days(value)
    origin = pd.Timestamp(valuation_date).normalize()
    amount = int(match.group(1))
    unit = match.group(2)
    target = origin + pd.DateOffset(
        months=amount if unit in {"m", "mo", "month"} else 0,
        years=amount if unit in {"y", "yr", "year"} else 0,
    )
    return float((target - origin).days)


def _quotes_frame(rate_curve: Mapping[str, Any] | pd.DataFrame) -> dict[str, float]:
    if isinstance(rate_curve, pd.DataFrame):
        if rate_curve.empty:
            raise ValueError("No Treasury rate quotes are available")
        values = rate_curve.iloc[-1].to_dict()
    elif isinstance(rate_curve, Mapping):
        values = dict(rate_curve)
    else:
        raise TypeError("rate_curve must be a mapping or pandas DataFrame")
    result: dict[str, float] = {}
    for label, raw in values.items():
        days = tenor_days(label)
        if days is None:
            continue
        try:
            quote = float(raw)
        except (TypeError, ValueError):
            continue
        if isfinite(quote):
            result[str(label)] = quote
    if not result:
        raise ValueError("No finite supported tenor quotes are available")
    return result


@dataclass(frozen=True)
class DiscountCurve:
    """A positive discount curve interpolated log-linearly in calendar days."""

    days: np.ndarray
    discount_factors: np.ndarray
    labels: tuple[str, ...] = ()
    original_quotes: Mapping[str, float] = field(default_factory=dict)
    source: str = "zero-rate input"
    valuation_date: str | None = None
    source_timestamps: Mapping[str, Any] = field(default_factory=dict)
    instrument_convention: str = "ACT/365; log-linear discount factors"
    extrapolation_policy: str = "flat_zero"
    warnings: tuple[str, ...] = ()
    repricing_residuals: Mapping[str, float] = field(default_factory=dict)
    method: str = "zero"

    def __post_init__(self) -> None:
        days = np.asarray(self.days, dtype=float)
        factors = np.asarray(self.discount_factors, dtype=float)
        if (
            days.ndim != 1
            or factors.ndim != 1
            or len(days) != len(factors)
            or not len(days)
            or not np.isfinite(days).all()
            or not np.isfinite(factors).all()
            or np.any(days < 0)
            or np.any(factors <= 0)
            or np.any(np.diff(days) <= 0)
        ):
            raise ValueError("Curve days must increase and discount factors be finite and positive")
        if self.extrapolation_policy not in {"flat_zero", "error"}:
            raise ValueError("extrapolation_policy must be 'flat_zero' or 'error'")
        object.__setattr__(self, "days", days)
        object.__setattr__(self, "discount_factors", factors)

    @classmethod
    def from_zero_rates(
        cls,
        rates: Mapping[str, float] | pd.DataFrame,
        **kwargs: Any,
    ) -> "DiscountCurve":
        quotes = _quotes_frame(rates)
        points = sorted(
            (float(tenor_days(label) or 0.0), label, rate)
            for label, rate in quotes.items()
            if tenor_days(label) is not None
        )
        if not points or points[0][0] <= 0:
            raise ValueError("Zero-rate curve requires positive supported tenors")
        values = np.asarray([point[0] for point in points])
        factors = np.asarray(
            [exp(-point[2] * point[0] / 365.0) for point in points]
        )
        return cls(
            values,
            factors,
            tuple(point[1] for point in points),
            dict(quotes),
            repricing_residuals={
                point[1]: 0.0 for point in points
            },
            method="zero",
            **kwargs,
        )

    @classmethod
    def from_flat_zero_rate(cls, rate: float, **kwargs: Any) -> "DiscountCurve":
        if not isfinite(float(rate)):
            raise ValueError("rate must be finite")
        return cls(
            np.asarray([1.0, 365.0]),
            np.asarray([exp(-float(rate) / 365.0), exp(-float(rate))]),
            ("1D", "1Y"),
            {"1D": float(rate), "1Y": float(rate)},
            method="flat_zero",
            **kwargs,
        )

    @classmethod
    def from_treasury_par_yields(
        cls,
        quotes: Mapping[str, Any] | pd.DataFrame,
        **kwargs: Any,
    ) -> "DiscountCurve":
        """Bootstrap Treasury CMT-style par yields.

        Sub-year tenors use simple ACT/365 discounting. The first 6-month point
        anchors a semiannual coupon schedule; intermediate missing coupon dates
        are obtained from the log-linear curve built from prior points.
        """
        quoted = _quotes_frame(quotes)
        nodes = sorted(
            (
                float(
                    _dated_tenor_days(label, kwargs.get("valuation_date")) or 0.0
                ),
                label,
                rate,
            )
            for label, rate in quoted.items()
            if tenor_days(label) is not None
        )
        nodes = [(day, label, rate) for day, label, rate in nodes if day > 0]
        if not nodes:
            raise ValueError("No positive Treasury tenors are available")
        fitted_days: list[float] = []
        fitted_df: list[float] = []
        repricing: dict[str, float] = {}
        for days, label, par_yield in nodes:
            if days <= 184:
                discount = 1.0 / (1.0 + float(par_yield) * days / 365.0)
            else:
                if kwargs.get("valuation_date") is not None:
                    origin = pd.Timestamp(kwargs["valuation_date"]).normalize()
                    maturity = origin + pd.Timedelta(days=days)
                    coupon_dates = []
                    index = 1
                    while True:
                        coupon = origin + pd.DateOffset(months=6 * index)
                        if coupon >= maturity:
                            break
                        coupon_dates.append(float((coupon - origin).days))
                        index += 1
                    interim = np.asarray(coupon_dates, dtype=float)
                else:
                    coupon_times = np.arange(182.5, days + 1e-9, 182.5)
                    interim = coupon_times[coupon_times < days - 1e-9]
                prior_curve = cls(
                    np.asarray(fitted_days),
                    np.asarray(fitted_df),
                    source=kwargs.get("source", "U.S. Treasury par yield proxy"),
                    extrapolation_policy="flat_zero",
                ) if fitted_days else None
                coupon = float(par_yield) * 0.5
                if prior_curve is None:
                    raise ValueError(
                        "A 6-month-or-shorter Treasury tenor is required "
                        "to bootstrap coupon dates"
                    )

                def candidate_factor(day: float, final: float) -> float:
                    if day <= fitted_days[-1]:
                        return prior_curve.discount_factor(day)
                    return float(exp(
                        log(fitted_df[-1])
                        + (day - fitted_days[-1])
                        / (days - fitted_days[-1])
                        * (log(final) - log(fitted_df[-1]))
                    ))

                def residual(final: float) -> float:
                    annuity = sum(
                        candidate_factor(float(coupon_day), final)
                        for coupon_day in interim
                    )
                    return coupon * annuity + (1.0 + coupon) * final - 1.0

                low, high = np.finfo(float).tiny, 2.0
                if residual(low) * residual(high) > 0:
                    raise ValueError(f"Cannot bracket discount factor for {label}")
                for _ in range(100):
                    middle = (low + high) / 2.0
                    value = residual(middle)
                    if abs(value) < 1e-13:
                        discount = middle
                        break
                    if value < 0:
                        low = middle
                    else:
                        high = middle
                else:
                    raise ArithmeticError(f"Bootstrap did not converge for {label}")
            if discount <= 0 or not isfinite(discount):
                raise ValueError(f"Invalid bootstrapped discount factor for {label}")
            fitted_days.append(days)
            fitted_df.append(float(discount))
            # A par instrument reprices its first synthetic coupon at half-year
            # frequency; short tenors are simple/instrument-equivalent.
            if days <= 184:
                residual = discount * (1.0 + par_yield * days / 365.0) - 1.0
            else:
                coupon = par_yield * 0.5
                final_curve = cls(
                    np.asarray(fitted_days),
                    np.asarray(fitted_df),
                    extrapolation_policy="flat_zero",
                )
                pv = coupon * sum(
                    final_curve.discount_factor(float(day))
                    for day in interim
                ) + final_curve.discount_factor(days) * (1.0 + coupon)
                residual = pv - 1.0
            repricing[ label] = float(residual)
        warning = (
            "Treasury CMT/par yields are used as a discounting proxy; this is not an OIS curve."
        )
        existing = tuple(kwargs.pop("warnings", ()))
        convention = kwargs.pop(
            "instrument_convention",
            (
                "USD Treasury par-yield proxy; ACT/365; semiannual coupons for "
                "maturities above six months"
            ),
        )
        return cls(
            np.asarray(fitted_days),
            np.asarray(fitted_df),
            tuple(label for _, label, _ in nodes),
            dict(quoted),
            instrument_convention=convention,
            warnings=existing + (warning,),
            repricing_residuals=repricing,
            method="treasury_par_bootstrap",
            **kwargs,
        )

    def _factor(self, days: float) -> tuple[float, str]:
        day = float(days)
        if day < self.days[0]:
            if self.extrapolation_policy == "error":
                raise ValueError(f"{day:g} days is before curve support")
            zero = self.zero_rate(float(self.days[0]))
            return exp(-zero * day / 365.0), "extrapolated_short"
        if day > self.days[-1]:
            if self.extrapolation_policy == "error":
                raise ValueError(f"{day:g} days is after curve support")
            zero = self.zero_rate(float(self.days[-1]))
            return exp(-zero * day / 365.0), "extrapolated_long"
        if day == 0:
            return 1.0, "origin"
        value = exp(
            float(np.interp(day, self.days, np.log(self.discount_factors)))
        )
        treatment = (
            "node"
            if any(abs(day - item) <= 1e-10 for item in self.days)
            else "interpolated_log_linear"
        )
        return float(value), treatment

    def discount_factor(self, days: float) -> float:
        day = float(days)
        if not isfinite(day) or day < 0:
            raise ValueError("days must be finite and nonnegative")
        if day == 0:
            return 1.0
        return self._factor(day)[0]

    def zero_rate(self, days: float) -> float:
        day = float(days)
        factor = self.discount_factor(day)
        if day == 0:
            return 0.0
        return float(-log(factor) * 365.0 / day)

    def forward_rate(self, start_days: float, end_days: float) -> float:
        start, end = float(start_days), float(end_days)
        if end <= start or start < 0:
            raise ValueError("forward period requires 0 <= start_days < end_days")
        start_df = self.discount_factor(start)
        end_df = self.discount_factor(end)
        return float(log(start_df / end_df) * 365.0 / (end - start))

    def diagnostics(self, max_days: float | None = None) -> dict[str, Any]:
        last = float(max_days if max_days is not None else self.days[-1])
        curve_days = sorted(set(
            [0.0, *self.days.tolist(), last]
        ))
        rows = []
        for day in curve_days:
            if day < 0 or day > max(self.days[-1], last):
                continue
            factor, treatment = self._factor(day)
            rows.append(
                {
                    "days": day,
                    "discount_factor": factor,
                    "zero_rate": (
                        0.0 if day == 0 else -log(factor) * 365.0 / day
                    ),
                    "forward_rate_from_previous": (
                        None
                        if not rows
                        else self.forward_rate(rows[-1]["days"], day)
                        if day > rows[-1]["days"]
                        else None
                    ),
                    "treatment": treatment,
                }
            )
        return {
            "method": self.method,
            "source": self.source,
            "valuation_date": self.valuation_date,
            "instrument_convention": self.instrument_convention,
            "extrapolation_policy": self.extrapolation_policy,
            "original_quotes": dict(self.original_quotes),
            "bootstrapped_nodes": [
                {
                    "label": self.labels[index] if index < len(self.labels) else str(day),
                    "days": float(day),
                    "discount_factor": float(factor),
                    "zero_rate": -log(float(factor)) * 365.0 / float(day),
                }
                for index, (day, factor) in enumerate(zip(self.days, self.discount_factors))
            ],
            "repricing_residuals": dict(self.repricing_residuals),
            "curve": rows,
            "warnings": list(self.warnings),
            "source_timestamps": dict(self.source_timestamps),
        }

    def get_curve_diagnostics(self, max_days: float | None = None) -> dict[str, Any]:
        return self.diagnostics(max_days)

    def to_dict(self) -> dict[str, Any]:
        return {
            "days": self.days.tolist(),
            "discount_factors": self.discount_factors.tolist(),
            "labels": list(self.labels),
            "original_quotes": dict(self.original_quotes),
            "source": self.source,
            "valuation_date": self.valuation_date,
            "source_timestamps": dict(self.source_timestamps),
            "instrument_convention": self.instrument_convention,
            "extrapolation_policy": self.extrapolation_policy,
            "warnings": list(self.warnings),
            "repricing_residuals": dict(self.repricing_residuals),
            "method": self.method,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "DiscountCurve":
        return cls(**dict(payload))


def discount_factor(days: float, curve: DiscountCurve) -> float:
    return curve.discount_factor(days)
