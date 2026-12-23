"""Product registry and market-aware dispatch for portfolio valuation."""

from __future__ import annotations

from dataclasses import MISSING, dataclass, fields, is_dataclass
from functools import lru_cache
from inspect import signature
from math import isfinite
from typing import TYPE_CHECKING, Any, Callable, Iterable

if TYPE_CHECKING:
    from .models import Trade
    from .valuation import FrozenMarketContext


@dataclass(frozen=True)
class InstrumentSpec:
    name: str
    aliases: tuple[str, ...]
    instrument_type: Any = None
    market_mode: str = "single"
    default_multiplier: float = 1.0
    constructor_terms: tuple[str, ...] = ()
    term_aliases: tuple[tuple[str, str], ...] = ()

    def canonical(self, value: str) -> str:
        name = str(value).strip().lower().replace("-", "_").replace(" ", "_")
        return name if name == self.name or name in self.aliases else ""


def _option_specs() -> list[InstrumentSpec]:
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

    return [
        InstrumentSpec(
            "european",
            (
                "european_option",
                "european_call",
                "european_put",
                "vanilla",
            ),
            EuropeanOption,
            default_multiplier=100.0,
        ),
        InstrumentSpec(
            "american", ("american_option",), AmericanOption,
            default_multiplier=100.0,
        ),
        InstrumentSpec(
            "digital", ("digital_option", "binary"), DigitalOption,
            default_multiplier=100.0,
        ),
        InstrumentSpec(
            "asian", ("asian_option",), AsianOption,
            default_multiplier=100.0,
        ),
        InstrumentSpec(
            "barrier", ("barrier_option",), BarrierOption,
            default_multiplier=100.0,
        ),
        InstrumentSpec(
            "lookback", ("lookback_option",), LookbackOption,
            default_multiplier=100.0,
        ),
        InstrumentSpec(
            "basket", ("basket_option",), BasketOption, "multi",
            default_multiplier=100.0,
        ),
        InstrumentSpec(
            "variance_swap", ("variance", "var_swap"), VarianceSwap,
            default_multiplier=1.0,
        ),
        InstrumentSpec(
            "autocallable", ("autocall", "phoenix"), Autocallable, "multi",
            default_multiplier=1.0,
        ),
        InstrumentSpec(
            "convertible", ("convertible_bond", "convert"), ConvertibleBond,
            default_multiplier=1.0,
        ),
        InstrumentSpec("equity", ("stock", "share"), market_mode="equity"),
        InstrumentSpec(
            "cash", ("money", "currency"), market_mode="cash",
            term_aliases=(("value", "unit_value"),),
        ),
    ]


_SPECS: dict[str, InstrumentSpec] | None = None


def instrument_specs() -> tuple[InstrumentSpec, ...]:
    global _SPECS
    if _SPECS is None:
        specs = _option_specs()
        _SPECS = {spec.name: spec for spec in specs}
        for spec in specs:
            for alias in spec.aliases:
                _SPECS[alias] = spec
    return tuple(dict.fromkeys(_SPECS.values()))


@lru_cache(maxsize=128)
def normalize_instrument(name: str) -> str:
    value = str(name).strip().lower().replace("-", "_").replace(" ", "_")
    for spec in instrument_specs():
        if spec.canonical(value):
            return spec.name
    raise ValueError(
        f"Unsupported portfolio instrument: {name}. "
        f"Choose from {', '.join(spec.name for spec in instrument_specs())}"
    )


@lru_cache(maxsize=128)
def get_spec(name: str) -> InstrumentSpec:
    normal = str(name).strip().lower().replace("-", "_").replace(" ", "_")
    for spec in instrument_specs():
        if spec.canonical(normal):
            return spec
    return _missing_spec(name)


def _missing_spec(name: str) -> InstrumentSpec:
    raise ValueError(f"Unsupported portfolio instrument: {name}")


def default_multiplier(name: str) -> float:
    return get_spec(name).default_multiplier


def registered_instruments() -> tuple[str, ...]:
    return tuple(spec.name for spec in instrument_specs())


@lru_cache(maxsize=128)
def _signature(function: Callable[..., Any]):
    return signature(function)


@lru_cache(maxsize=128)
def _constructor_names(constructor: Any) -> tuple[tuple[str, Any], ...]:
    if is_dataclass(constructor):
        return tuple((item.name, item) for item in fields(constructor))
    return tuple(
        (key, value)
        for key, value in _signature(constructor).parameters.items()
    )


def _constructor_kwargs(spec: InstrumentSpec, trade: "Trade") -> dict[str, Any]:
    terms = dict(trade.terms)
    for source, target in spec.term_aliases:
        if source in terms and target not in terms:
            terms[target] = terms[source]
    terms.pop("ticker", None)
    terms.pop("tickers", None)
    terms.pop("instrument", None)
    constructor = spec.instrument_type
    if constructor is None:
        return {}
    constructor_fields = _constructor_names(constructor)
    names = {name for name, _ in constructor_fields}
    kwargs = {key: value for key, value in terms.items() if key in names}
    for key in names.difference(kwargs):
        parameter = dict(constructor_fields).get(key)
        required = (
            parameter is None
            or (
                is_dataclass(constructor)
                and parameter.default is MISSING
                and parameter.default_factory is MISSING
            )
            or (
                not is_dataclass(constructor)
                and parameter.default is parameter.empty
            )
        )
        if required:
            if key not in kwargs:
                raise ValueError(
                    f"{spec.name} is missing required instrument term '{key}'"
                )
    return kwargs


def build_instrument(trade: "Trade") -> Any:
    spec = get_spec(trade.instrument)
    if spec.instrument_type is None:
        return None
    return spec.instrument_type(**_constructor_kwargs(spec, trade))


def _pricing_kwargs(trade: "Trade") -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in ("overrides", "numerical", "manual"):
        nested = trade.pricing.get(key)
        if isinstance(nested, dict):
            result.update(nested)
    result.update(
        (key, value)
        for key, value in trade.terms.items()
        if key
        not in (
            "ticker",
            "tickers",
            "instrument",
            "instrument_type",
        )
    )
    result.update(trade.pricing)
    for key in ("overrides", "numerical", "manual"):
        result.pop(key, None)
    if "option_type" in result:
        # This is an instrument term, but leaving it in method kwargs would fail.
        pass
    return result


def _filtered_kwargs(function: Callable[..., Any], values: dict[str, Any]) -> dict[str, Any]:
    parameters = _signature(function).parameters
    if any(item.kind == item.VAR_KEYWORD for item in parameters.values()):
        return values
    return {key: value for key, value in values.items() if key in parameters}


def _scalar_result(value: Any) -> float:
    if hasattr(value, "price"):
        value = value.price
    result = float(value)
    if not isfinite(result):
        raise ValueError("Instrument valuation returned a non-finite value")
    return result


def value_trade(
    trade: "Trade",
    context: "FrozenMarketContext",
    *,
    pricing: dict[str, Any] | None = None,
) -> float:
    """Value one unit of a trade through the instrument's market adapter."""
    spec = get_spec(trade.instrument)
    values = _pricing_kwargs(trade)
    if pricing:
        values.update(pricing)
    if spec.market_mode == "cash":
        amount = values.get("unit_value", values.get("value", 1.0))
        return _scalar_result(amount)
    if spec.market_mode == "equity":
        names = context.names_for(trade)
        if len(names) != 1:
            raise ValueError("Equity trades require exactly one ticker")
        market = context.market(names[0])
        unit_value = values.get("spot", values.get("unit_value"))
        return _scalar_result(market.spot if unit_value is None else unit_value)

    instrument = build_instrument(trade)
    function = getattr(instrument, "price_from_market", None)
    if function is None:
        raise TypeError(f"{spec.name} does not expose a market adapter")
    names = context.names_for(trade)
    if spec.market_mode == "multi":
        if "vol" in values and "vols" not in values:
            values["vols"] = values.pop("vol")
        values.setdefault(
            "correlation",
            context.correlation_for(names, values.get("correlation")),
        )
        values["markets"] = context.markets(names)
    else:
        if len(names) != 1:
            raise ValueError(f"{spec.name} requires exactly one ticker")
        values["market"] = context.market(names[0])
    # Terms used to build the instrument must not leak into adapter dispatch.
    constructor_names = _constructor_kwargs(spec, trade).keys()
    for name in constructor_names:
        values.pop(name, None)
    return _scalar_result(function(**_filtered_kwargs(function, values)))


def instantiate_all(trades: Iterable["Trade"]) -> dict[str, Any]:
    """Convenience helper for notebooks to inspect registered instruments."""
    return {trade.trade_id: build_instrument(trade) for trade in trades}


class InstrumentRegistry:
    """Object facade retained for discoverability in notebooks."""

    @staticmethod
    def names() -> tuple[str, ...]:
        return registered_instruments()

    @staticmethod
    def get(name: str) -> InstrumentSpec:
        return get_spec(name)

    @staticmethod
    def build(trade: "Trade") -> Any:
        return build_instrument(trade)

    @staticmethod
    def value(trade: "Trade", context: "FrozenMarketContext", **kwargs: Any) -> float:
        return value_trade(trade, context, **kwargs)
