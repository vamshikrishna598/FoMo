"""Base contracts for derivative instruments."""

from abc import ABC, abstractmethod


class Instrument(ABC):
    """A contract that can be valued by a pricing engine."""

    @abstractmethod
    def payoff(self, spot: float) -> float:
        """Return the payoff at expiry for a given terminal spot."""
