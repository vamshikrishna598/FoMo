"""Immutable Phase 4 domain models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from math import isfinite
from typing import Any, Mapping
from uuid import uuid4

from .exceptions import ControlError


class ControlStatus(str, Enum):
    PASS = "PASS"
    REVIEW = "REVIEW"
    FAIL = "FAIL"
    UNAVAILABLE = "UNAVAILABLE"


class SourceType(str, Enum):
    TRADING_DESK = "TRADING_DESK"
    INDEPENDENT_MARKET_QUOTE = "INDEPENDENT_MARKET_QUOTE"
    BROKER = "BROKER"
    VENDOR = "VENDOR"
    EXCHANGE_SETTLEMENT = "EXCHANGE_SETTLEMENT"
    INDEPENDENT_MODEL = "INDEPENDENT_MODEL"
    ALTERNATIVE_ENGINE = "ALTERNATIVE_ENGINE"
    MANUAL = "MANUAL"
    SYNTHETIC = "SYNTHETIC"


class IndependenceClass(str, Enum):
    EXTERNAL_INDEPENDENT_OBSERVATION = "EXTERNAL_INDEPENDENT_OBSERVATION"
    INDEPENDENT_IMPLEMENTATION = "INDEPENDENT_IMPLEMENTATION"
    ALTERNATIVE_MODEL = "ALTERNATIVE_MODEL"
    SHARED_MARKET_INPUTS = "SHARED_MARKET_INPUTS"
    INTERNAL_CONSISTENCY_CHECK = "INTERNAL_CONSISTENCY_CHECK"
    SYNTHETIC_EDUCATIONAL_REFERENCE = "SYNTHETIC_EDUCATIONAL_REFERENCE"
    UNAVAILABLE = "UNAVAILABLE"


class QuoteConvention(str, Enum):
    PER_UNIT = "PER_UNIT"
    PERCENT_OF_PAR = "PERCENT_OF_PAR"
    POSITION_VALUE = "POSITION_VALUE"
    CLEAN = "CLEAN"
    DIRTY = "DIRTY"


@dataclass(frozen=True)
class Mark:
    source_id: str
    source_type: SourceType | str
    trade_id: str
    observation_timestamp: str
    valuation_timestamp: str
    currency: str = "USD"
    quote_convention: QuoteConvention | str = QuoteConvention.PER_UNIT
    bid: float | None = None
    ask: float | None = None
    mid: float | None = None
    price: float | None = None
    price_units: str = "per unit"
    multiplier: float = 1.0
    instrument_id: str | None = None
    source_quality: float = 1.0
    independence: IndependenceClass | str = IndependenceClass.UNAVAILABLE
    calibration_lineage: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        values = [
            value
            for value in (self.bid, self.ask, self.mid, self.price)
            if value is not None
        ]
        if values and any(not isfinite(float(value)) for value in values):
            raise ControlError("mark values must be finite")
        if self.bid is not None and self.ask is not None and self.bid > self.ask:
            raise ControlError("bid cannot exceed ask")
        if self.bid is None and self.ask is None and self.mid is None and self.price is None:
            raise ControlError("a mark must contain bid, ask, mid or price")
        if float(self.multiplier) <= 0:
            raise ControlError("mark multiplier must be positive")
        quality = float(self.source_quality)
        if not 0.0 <= quality <= 1.0:
            raise ControlError("source_quality must be between zero and one")
        currency = str(self.currency).upper()
        object.__setattr__(self, "currency", currency)
        object.__setattr__(self, "source_type", SourceType(self.source_type))
        object.__setattr__(
            self, "quote_convention", QuoteConvention(self.quote_convention)
        )
        object.__setattr__(self, "independence", IndependenceClass(self.independence))
        object.__setattr__(self, "source_id", str(self.source_id))
        object.__setattr__(self, "trade_id", str(self.trade_id))

    @property
    def unit_price(self) -> float:
        if self.price is not None:
            return float(self.price)
        if self.mid is not None:
            return float(self.mid)
        if self.bid is not None and self.ask is not None:
            return (float(self.bid) + float(self.ask)) / 2.0
        raise ControlError(f"source {self.source_id} does not contain an executable price")

    @property
    def spread(self) -> float | None:
        return None if self.bid is None or self.ask is None else float(self.ask) - float(self.bid)

    @property
    def is_inside_spread(self) -> bool | None:
        if self.spread is None:
            return None
        return float(self.bid) <= self.unit_price <= float(self.ask)


@dataclass(frozen=True)
class IPVResult:
    trade_id: str
    instrument: str
    signed_quantity: float
    multiplier: float
    currency: str
    desk_unit_price: float
    independent_unit_price: float | None
    desk_position_value: float
    independent_position_value: float | None
    signed_difference: float | None
    absolute_difference: float | None
    relative_difference: float | None
    unit_price_difference: float | None
    exposure_basis_points: float | None
    inside_spread: bool | None
    spread_normalized_discrepancy: float | None
    mark_dispersion: float | None
    source_count: int
    source_reliability: float
    independence: str
    status: str
    policy_id: str
    rule: str
    raw_marks: tuple[Mark, ...] = ()

    @property
    def is_available(self) -> bool:
        return self.independent_unit_price is not None


@dataclass(frozen=True)
class ControlRun:
    run_id: str = field(default_factory=lambda: uuid4().hex)
    portfolio_id: str = ""
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    valuation_timestamp: str = ""
    currency: str = "USD"
    results: tuple[IPVResult, ...] = ()
    desk_value: float = 0.0
    independent_value: float | None = None
    net_discrepancy: float | None = None
    gross_discrepancy: float = 0.0
    verified_count: int = 0
    verified_value: float = 0.0
    missing_marks: int = 0
    status: str = ControlStatus.PASS.value
    market_quality: tuple[Mapping[str, Any], ...] = ()
    model_validation: tuple[Mapping[str, Any], ...] = ()
    reconciliations: tuple[Mapping[str, Any], ...] = ()
    adjustments: tuple[Mapping[str, Any], ...] = ()
    hierarchy: tuple[Mapping[str, Any], ...] = ()
    exceptions: tuple[Mapping[str, Any], ...] = ()
    limitations: tuple[str, ...] = ()
    input_hash: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
