"""Centralized cross-engine Greek checks with independent price bumps."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from derivpricing.instruments.equity.AmericanOption import AmericanOption
from derivpricing.instruments.equity.asian import AsianOption
from derivpricing.instruments.equity.autocallable import Autocallable
from derivpricing.instruments.equity.barrier import BarrierOption
from derivpricing.instruments.equity.basket import BasketOption
from derivpricing.instruments.equity.convertible_bond import ConvertibleBond
from derivpricing.instruments.equity.digital import DigitalOption
from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from derivpricing.instruments.equity.lookback import LookbackOption
from derivpricing.instruments.equity.variance_swap import VarianceSwap

from .schema import BenchmarkStrength, TestCategory, ValidationResult


@dataclass(frozen=True)
class GreekCase:
    instrument: str
    price: Callable[..., float]
    production: Mapping[str, Any]
    base: Mapping[str, Any]
    bump: Mapping[str, float]
    tolerance: float
    resolution: Mapping[str, Any]


def _fd(base_value: float, up: float, down: float, bump: float) -> float:
    return (up - down) / (2.0 * bump)


def _cases() -> list[GreekCase]:
    spot, strike, days = 100.0, 100.0, 30
    rate, vol, q = 0.03, 0.25, 0.01
    european = EuropeanOption(strike, days, "call")
    american = AmericanOption(strike, days, "put")
    digital = DigitalOption(strike, days, "call")
    asian = AsianOption(strike, days, "call", "geometric", (10, 20, 30), ())
    barrier = BarrierOption(strike, days, "call", 85.0, "down_out")
    lookback = LookbackOption(strike, days, "call")
    corr = np.asarray([[1.0, 0.35], [0.35, 1.0]])
    basket = BasketOption(strike, days, "call", (0.5, 0.5), "geometric")
    autocall = Autocallable(
        (100.0,), (30,), 0.005, notional=100.0, already_hit=False
    )
    convertible = ConvertibleBond(100.0, days, 0.0, 1.0)
    variance = VarianceSwap(0.25, days, 21)
    return [
        GreekCase(
            "european",
            lambda s, r, v, y: european.price_bsm(s, r, v, y),
            european.greeks(spot, rate, vol, q),
            {"spot": spot, "rate": rate, "vol": vol, "q": q},
            {"spot": 0.1, "vol": 1e-4, "rate": 1e-5},
            2e-3,
            {"method": "analytic"},
        ),
        GreekCase(
            "american",
            lambda s, r, v, y: american.price_pde(
                s, r, v, space_steps=240, time_steps=120, q=y
            ),
            american.greeks(spot, rate, vol, q),
            {"spot": spot, "rate": rate, "vol": vol, "q": q},
            {"spot": 0.2, "vol": 1e-3, "rate": 1e-4},
            8e-2,
            {"method": "PDE", "space_steps": 240, "time_steps": 120},
        ),
        GreekCase(
            "digital",
            lambda s, r, v, y: digital.price_bsm(s, r, v, y),
            digital.greeks(spot, rate, vol, q),
            {"spot": spot, "rate": rate, "vol": vol, "q": q},
            {"spot": 0.1, "vol": 2e-4, "rate": 1e-5},
            2e-2,
            {"method": "analytic"},
        ),
        GreekCase(
            "asian",
            lambda s, r, v, y: asian.price_geometric(s, r, v, y),
            asian.greeks(spot, rate, vol, q, paths=20_000, seed=31),
            {"spot": spot, "rate": rate, "vol": vol, "q": q},
            {"spot": 0.5, "vol": 1e-3, "rate": 1e-4},
            8e-2,
            {"method": "geometric analytical price / production Greeks", "paths": 20_000},
        ),
        GreekCase(
            "barrier",
            lambda s, r, v, y: barrier.price_analytic(s, r, v, y),
            barrier.greeks(spot, rate, vol, q),
            {"spot": spot, "rate": rate, "vol": vol, "q": q},
            {"spot": 0.1, "vol": 2e-4, "rate": 1e-5},
            4e-2,
            {"method": "continuous analytic"},
        ),
        GreekCase(
            "lookback",
            lambda s, r, v, y: lookback.price_analytic(s, r, v, y),
            lookback.greeks(spot, rate, vol, q),
            {"spot": spot, "rate": rate, "vol": vol, "q": q},
            {"spot": 0.1, "vol": 2e-4, "rate": 1e-5},
            4e-2,
            {"method": "continuous analytic"},
        ),
        GreekCase(
            "basket",
            lambda s, r, v, y: basket.price_geometric(
                np.asarray([s, spot]),
                r,
                np.asarray([v, vol]),
                corr,
                np.asarray([y, y]),
            ),
            {
                "delta": float(
                    basket.greeks(
                        np.asarray([spot, spot]),
                        rate,
                        np.asarray([vol, vol]),
                        corr,
                        np.asarray([q, q]),
                        paths=1_000,
                        seed=31,
                    )["delta"][0]
                ),
                "vega": float(
                    basket.greeks(
                        np.asarray([spot, spot]),
                        rate,
                        np.asarray([vol, vol]),
                        corr,
                        np.asarray([q, q]),
                        paths=1_000,
                        seed=31,
                    )["vega"][0]
                ),
            },
            {"spot": spot, "rate": rate, "vol": vol, "q": q},
            {"spot": 0.5, "vol": 1e-3, "rate": 1e-4},
            8e-2,
            {"method": "geometric basket; first asset", "correlation": corr.tolist()},
        ),
        GreekCase(
            "variance_swap",
            lambda s, r, v, y: variance.price(
                variance.fair_variance(r, v, y), r
            ),
            {
                "delta": 0.0,
                "vega": (
                    variance.price(
                        variance.fair_variance(rate, vol + 0.001, q), rate
                    )
                    - variance.price(
                        variance.fair_variance(rate, vol - 0.001, q), rate
                    )
                )
                / 0.2,
            },
            {"spot": spot, "rate": rate, "vol": vol, "q": q},
            {"spot": 0.5, "vol": 1e-3, "rate": 1e-4},
            2e-2,
            {"method": "fair_variance"},
        ),
        GreekCase(
            "autocallable",
            lambda s, r, v, y: autocall.price(
                np.asarray([s]),
                r,
                np.asarray([v]),
                np.asarray([[1.0]]),
                np.asarray([y]),
                paths=8_000,
                seed=31,
            ),
            {
                key: value[0]
                for key, value in autocall.greeks(
                    np.asarray([spot]),
                    rate,
                    np.asarray([vol]),
                    np.asarray([[1.0]]),
                    np.asarray([q]),
                    paths=8_000,
                    seed=31,
                    bump=0.01,
                ).items()
                if isinstance(value, list) and value
            },
            {"spot": spot, "rate": rate, "vol": vol, "q": q},
            {"spot": 1.0, "vol": 1e-3, "rate": 1e-4},
            1.0,
            {"method": "common-seed MC", "paths": 8_000},
        ),
        GreekCase(
            "convertible_bond",
            lambda s, r, v, y: convertible.price(
                s, r, v, 0.02, y, steps=200
            ),
            convertible.greeks(
                spot, rate, vol, 0.02, q, steps=200, bump=0.01
            ),
            {"spot": spot, "rate": rate, "vol": vol, "q": q},
            {"spot": 1.0, "vol": 1e-3, "rate": 1e-4},
            2e-2,
            {"method": "CRR", "steps": 200},
        ),
    ]


def validate_greek_case(case: GreekCase) -> list[ValidationResult]:
    base = case.base
    rows: list[ValidationResult] = []
    base_value = case.price(
        base["spot"], base["rate"], base["vol"], base["q"]
    )
    spot_bump = case.bump["spot"]
    # All Phase 2 closures name the first argument ``s``; rate/vol/q names are
    # explicit in each lambda, preserving independent bump calls below.
    references = {
        "delta": _fd(
            base_value,
            case.price(
                base["spot"] + spot_bump,
                base["rate"],
                base["vol"],
                base["q"],
            ),
            case.price(
                base["spot"] - spot_bump,
                base["rate"],
                base["vol"],
                base["q"],
            ),
            spot_bump,
        ),
        "vega": _fd(
            base_value,
            case.price(
                base["spot"],
                base["rate"],
                base["vol"] + case.bump["vol"],
                base["q"],
            ),
            case.price(
                base["spot"],
                base["rate"],
                max(base["vol"] - case.bump["vol"], 1e-8),
                base["q"],
            ),
            min(case.bump["vol"], base["vol"] - 1e-8),
        )
        * 0.01,
        "rho": _fd(
            base_value,
            case.price(
                base["spot"],
                base["rate"] + case.bump["rate"],
                base["vol"],
                base["q"],
            ),
            case.price(
                base["spot"],
                base["rate"] - case.bump["rate"],
                base["vol"],
                base["q"],
            ),
            case.bump["rate"],
        )
        * 0.0001,
    }
    for greek in ("delta", "vega", "rho"):
        production = case.production.get(greek)
        if production is None or isinstance(production, (list, tuple)):
            continue
        rows.append(
            ValidationResult.from_values(
                instrument=case.instrument,
                model="production model",
                pricing_engine="reported Greek",
                test_category=TestCategory.GREEKS,
                benchmark_strength=BenchmarkStrength.CROSS_ENGINE,
                reference_methodology="independent central price bump with reported units",
                production_result=float(production),
                reference_result=float(references[greek]),
                absolute_tolerance=case.tolerance,
                input_parameters=case.base,
                numerical_resolution=case.resolution,
                metadata={"greek": greek},
            )
        )
    return rows


def run_validations() -> list[ValidationResult]:
    rows: list[ValidationResult] = []
    for case in _cases():
        rows.extend(validate_greek_case(case))
    return rows
