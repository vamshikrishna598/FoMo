"""Representative deterministic fixtures; independent of production pricing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SPOTS = (50.0, 100.0, 250.0, 500.0)
MONEYNESS = (0.50, 0.80, 0.95, 1.00, 1.05, 1.20, 1.50)
DAYS = (0, 1, 7, 30, 90, 180, 365, 730)
VOLATILITIES = (0.0, 0.01, 0.10, 0.20, 0.30, 0.50, 0.80, 1.50)
RATES = (-0.02, 0.0, 0.02, 0.05, 0.10)
DIVIDEND_YIELDS = (0.0, 0.01, 0.03, 0.05, 0.10)


@dataclass(frozen=True)
class MarketCase:
    spot: float = 100.0
    strike: float = 100.0
    days: int = 30
    volatility: float = 0.25
    rate: float = 0.03
    dividend_yield: float = 0.01
    option_type: str = "call"

    def as_dict(self) -> dict[str, Any]:
        return {
            "spot": self.spot,
            "strike": self.strike,
            "days": self.days,
            "volatility": self.volatility,
            "rate": self.rate,
            "dividend_yield": self.dividend_yield,
            "option_type": self.option_type,
        }


FAST_CASES = (
    MarketCase(),
    MarketCase(spot=50.0, strike=25.0, days=1, volatility=0.0),
    MarketCase(spot=100.0, strike=50.0, days=7, volatility=1.5),
    MarketCase(spot=250.0, strike=375.0, days=180, volatility=0.50),
    MarketCase(
        spot=500.0,
        strike=500.0,
        days=365,
        volatility=0.30,
        rate=-0.02,
        dividend_yield=0.05,
        option_type="put",
    ),
    MarketCase(
        spot=100.0,
        strike=100.0,
        days=730,
        volatility=0.20,
        rate=0.05,
        dividend_yield=0.10,
    ),
)
