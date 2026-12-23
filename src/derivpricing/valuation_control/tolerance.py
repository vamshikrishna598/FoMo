"""Configurable educational tolerance policies with observable precedence."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping

from .exceptions import ControlError
from .models import ControlStatus


@dataclass(frozen=True)
class TolerancePolicy:
    policy_id: str = "educational-default"
    product: str = "*"
    underlying: str = "*"
    portfolio: str = "*"
    source: str = "*"
    model: str = "*"
    absolute_price: float = 0.10
    absolute_money: float = 2_500.0
    relative_price: float = 0.02
    exposure_basis_points: float = 25.0
    spread_multiple: float = 1.0
    volatility_points: float = 1.0
    monte_carlo_uncertainty: float = 3.0
    materiality: float = 5_000.0
    precedence: int = 0
    liquidity: str = "*"
    maturity: str = "*"
    educational: bool = True


def _match(pattern: str, value: str) -> bool:
    return pattern in ("*", "", value)


class ToleranceEngine:
    def __init__(self, policies: Iterable[TolerancePolicy] = ()) -> None:
        self.policies = tuple(policies) or (TolerancePolicy(),)

    def select(
        self,
        *,
        product: str,
        underlying: str = "",
        portfolio: str = "",
        source: str = "",
        model: str = "",
        liquidity: str = "",
        maturity: str = "",
    ) -> TolerancePolicy:
        matching = [
            policy
            for policy in self.policies
            if _match(policy.product, product)
            and _match(policy.underlying, underlying)
            and _match(policy.portfolio, portfolio)
            and _match(policy.source, source)
            and _match(policy.model, model)
            and _match(policy.liquidity, liquidity)
            and _match(policy.maturity, maturity)
        ]
        if not matching:
            raise ControlError("No tolerance policy matches the valuation result")
        return max(
            matching,
            key=lambda item: (
                item.precedence,
                sum(
                    value != "*"
                    for value in (
                        item.product,
                        item.underlying,
                        item.portfolio,
                        item.source,
                        item.model,
                        item.liquidity,
                        item.maturity,
                    )
                ),
            ),
        )

    def assess(
        self,
        *,
        desk_price: float,
        independent_price: float | None,
        position_difference: float | None,
        gross_exposure: float,
        spread: float | None = None,
        policy: TolerancePolicy,
        volatility_difference: float | None = None,
        monte_carlo_standard_error: float | None = None,
    ) -> tuple[str, str]:
        if independent_price is None or position_difference is None:
            return ControlStatus.UNAVAILABLE.value, "no independent executable price"
        unit_gap = abs(independent_price - desk_price)
        money_gap = abs(position_difference)
        scale = max(abs(desk_price), 1e-8)
        checks = [
            (unit_gap <= policy.absolute_price, "absolute price"),
            (money_gap <= policy.absolute_money, "absolute money"),
            (unit_gap / scale <= policy.relative_price, "relative price"),
            (
                money_gap * 10_000 / max(abs(gross_exposure), 1e-8)
                <= policy.exposure_basis_points,
                "exposure basis points",
            ),
        ]
        if spread is not None:
            checks.append((unit_gap <= spread * policy.spread_multiple, "bid-ask spread"))
        if volatility_difference is not None:
            checks.append(
                (abs(volatility_difference) <= policy.volatility_points, "volatility points")
            )
        if monte_carlo_standard_error is not None:
            checks.append(
                (
                    money_gap
                    <= policy.monte_carlo_uncertainty * max(monte_carlo_standard_error, 0.0),
                    "Monte Carlo uncertainty",
                )
            )
        failed = [name for passed, name in checks if not passed]
        if not failed:
            return ControlStatus.PASS.value, "all configured thresholds satisfied"
        rule = " and ".join(name for _, name in checks)
        if money_gap >= policy.materiality:
            return (
                ControlStatus.FAIL.value,
                f"material breach: {', '.join(failed)}; evaluated by {rule}",
            )
        return ControlStatus.REVIEW.value, f"tolerance breach: {', '.join(failed)}"


def policy_from_mapping(value: Mapping[str, Any]) -> TolerancePolicy:
    known = TolerancePolicy.__dataclass_fields__
    return TolerancePolicy(**{key: item for key, item in value.items() if key in known})


def policy_override(policy: TolerancePolicy, **values: Any) -> TolerancePolicy:
    return replace(policy, **values)
