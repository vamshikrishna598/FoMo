"""Base contracts for pricing engines."""

from abc import ABC, abstractmethod

from derivpricing.instruments.base import Instrument
from derivpricing.models.base import Model


class PricingEngine(ABC):
    """A valuation method for an instrument under a model."""

    @abstractmethod
    def price(self, instrument: Instrument, model: Model) -> float:
        """Return the model value of an instrument."""
