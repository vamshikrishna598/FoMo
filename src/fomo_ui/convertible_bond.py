"""Structured backend adapter for ConvertibleBond."""

from time import perf_counter
from typing import Literal

from pydantic import AliasChoices, Field

from derivpricing.instruments.equity.convertible_bond import ConvertibleBond

from ._structured import (
    FiniteModel,
    finite,
    json_value,
    load_markets,
    market_metadata,
    market_sources,
    result_payload,
)


class ConvertibleOverrides(FiniteModel):
    spot: float | None = Field(default=None, gt=0)
    rate: float | None = None
    dividend_yield: float | None = Field(default=None, ge=-0.5, le=1)
    vol: float | None = Field(default=None, gt=0)


class ConvertibleTicket(FiniteModel):
    ticker: str
    face: float = Field(gt=0)
    days: int = Field(gt=0, le=10_000)
    coupon_rate: float = Field(ge=0)
    conversion_ratio: float = Field(ge=0)
    frequency: int = Field(default=2, gt=0, le=365)
    calls: tuple[tuple[int, float], ...] | dict[int, float] = ()
    puts: tuple[tuple[int, float], ...] | dict[int, float] = ()
    conversion_start: int = Field(default=0, ge=0)
    coupons: tuple[tuple[int, float], ...] | dict[int, float] | None = None
    spread: float = Field(
        ge=0, validation_alias=AliasChoices("spread", "credit_spread")
    )
    vol_model: Literal["market_iv", "linear", "svi", "manual"] = "svi"
    overrides: ConvertibleOverrides = Field(default_factory=ConvertibleOverrides)
    steps: int = Field(default=1000, ge=10, le=10_000)
    greek_bump: float = Field(default=0.02, gt=0, lt=1)
    include_greeks: bool = True
    instrument: Literal["convertible"] = "convertible"


Ticket = ConvertibleTicket
Request = ConvertibleTicket
ConvertibleBondTicket = ConvertibleTicket
Overrides = ConvertibleOverrides


def _schedule(value):
    items = value.items() if isinstance(value, dict) else value
    return [(int(day), finite(cash, "schedule cash")) for day, cash in items]


def _day(value):
    return int(value) if value == int(value) else float(value)


def analyse(ticket: ConvertibleTicket | dict, market=None, markets=None):
    ticket = (
        ticket
        if isinstance(ticket, ConvertibleTicket)
        else ConvertibleTicket.model_validate(ticket)
    )
    supplied = markets if markets is not None else (
        [market] if market is not None else None
    )
    snapshot = load_markets([ticket.ticker], supplied)[0]
    overrides = ticket.overrides
    calls, puts = _schedule(ticket.calls), _schedule(ticket.puts)
    coupons = None if ticket.coupons is None else _schedule(ticket.coupons)
    trade = ConvertibleBond(
        face=ticket.face,
        days=ticket.days,
        coupon_rate=ticket.coupon_rate,
        conversion_ratio=ticket.conversion_ratio,
        frequency=ticket.frequency,
        calls=calls,
        puts=puts,
        conversion_start=ticket.conversion_start,
        coupons=coupons,
    )
    started = perf_counter()
    result = trade.price_from_market(
        market=snapshot,
        vol_model=ticket.vol_model,
        vol=overrides.vol,
        spread=ticket.spread,
        steps=ticket.steps,
        return_result=True,
        spot=overrides.spot,
        rate=overrides.rate,
        dividend_yield=overrides.dividend_yield,
    )
    runtime_ms = (perf_counter() - started) * 1000.0
    payload = result_payload(result)
    resolved = snapshot.get_resolved_market_inputs()
    spot = finite(resolved["spot"]["value"], "spot")
    rate = finite(resolved["rate"]["value"], "rate")
    q = finite(resolved["dividend_yield"]["value"], "dividend_yield")
    volatility = finite(resolved["volatility"]["value"], "volatility")
    if ticket.include_greeks and overrides.vol != 0.0 and ticket.conversion_ratio > 0:
        greeks = trade.greeks_from_market(
            market=snapshot,
            vol_model=ticket.vol_model,
            vol=overrides.vol,
            spread=ticket.spread,
            steps=ticket.steps,
            bump=ticket.greek_bump,
            spot=overrides.spot,
            rate=overrides.rate,
            dividend_yield=overrides.dividend_yield,
        )
    elif ticket.include_greeks:
        base = finite(payload["price"])
        up_rate = trade.price(
            spot, rate + 0.0001, volatility, ticket.spread, q, ticket.steps
        )
        down_rate = trade.price(
            spot, rate - 0.0001, volatility, ticket.spread, q, ticket.steps
        )
        up_credit = trade.price(
            spot, rate, volatility, ticket.spread + 0.0001, q, ticket.steps
        )
        greeks = {
            "delta": 0.0,
            "gamma": 0.0,
            "vega": 0.0,
            "rho": finite((up_rate - down_rate) / 2.0),
            "cs01": finite(up_credit - base),
        }
    else:
        greeks = {}
    cash_component = finite(payload["cash_component"])
    equity_component = finite(payload["equity_component"])
    price = finite(payload["price"])
    straight = finite(payload["straight_bond"])
    bond_floor = finite(payload["bond_floor"])
    conversion_value = finite(payload["conversion_value"])
    source_schedule = [
        {"day": _day(day), "cash": finite(cash)}
        for day, cash in trade._coupons().items()
    ]
    output = {
        "product": "convertible_bond",
        "product_id": "convertible",
        "instrument": "ConvertibleBond",
        "contract": {
            "ticker": ticket.ticker,
            "face": ticket.face,
            "days": ticket.days,
            "coupon_rate": ticket.coupon_rate,
            "conversion_ratio": ticket.conversion_ratio,
            "frequency": ticket.frequency,
            "calls": json_value(calls),
            "puts": json_value(puts),
            "conversion_start": ticket.conversion_start,
            "coupons": source_schedule,
            "credit_spread": ticket.spread,
        },
        "inputs": {
            "spot": spot,
            "rate": rate,
            "dividend_yield": q,
            "volatility": volatility,
            "credit_spread": ticket.spread,
        },
        "price": price,
        "standard_error": 0.0,
        "ci95": [price, price],
        "runtime_ms": finite(runtime_ms, "runtime_ms"),
        "result": payload,
        "greeks": json_value(greeks, "greeks"),
        "analytics": {
            "conversion_price": (
                ticket.face / ticket.conversion_ratio
                if ticket.conversion_ratio
                else None
            ),
            "conversion_value": conversion_value,
            "straight_bond": straight,
            "bond_floor": bond_floor,
            "cash_component": cash_component,
            "equity_component": equity_component,
            "equity_fraction": (
                equity_component / price if price != 0.0 else 0.0
            ),
            "conversion_premium": (
                price - conversion_value
                if ticket.conversion_ratio
                else None
            ),
            "option_value_to_floor": price - bond_floor,
            "option_value_to_straight": price - straight,
            "steps_aligned": payload["steps"],
            "credit_spread": ticket.spread,
        },
        "lifecycle": {
            "state": "pricing",
            "maturity_day": ticket.days,
            "conversion_start_day": ticket.conversion_start,
            "coupon_schedule": source_schedule,
            "call_schedule": json_value(calls),
            "put_schedule": json_value(puts),
            "next_contract_event": (
                min(
                    [ticket.days]
                    + [row["day"] for row in source_schedule]
                    + [day for day, _ in calls]
                    + [day for day, _ in puts]
                )
                if ticket.days
                else None
            ),
        },
        "sources": market_sources([snapshot]),
        "market_metadata": market_metadata([snapshot]),
        "limitations": [
            "A nonnegative convertible credit spread is mandatory and is "
            "treated as a deterministic discounting spread.",
            "Valuation uses a Tsiveriotis-Fernandes CRR split, deterministic "
            "rates and a fixed equity volatility.",
            "Issuer transition probabilities, recovery, liquidity and "
            "dilution/convertibility adjustments are not modeled.",
            "Event dates are grid-aligned; aligned steps above the source limit are rejected.",
        ],
    }
    return json_value(output, "convertible_analysis")


analyze = analyse


class ConvertibleComparisonRequest(FiniteModel):
    ticket: ConvertibleTicket
    tolerance: float = Field(default=0.02, gt=0, le=10)


ComparisonRequest = ConvertibleComparisonRequest


def comparison(
    request: ConvertibleComparisonRequest | dict,
    markets=None,
    snap=None,
):
    request = (
        request
        if isinstance(request, ConvertibleComparisonRequest)
        else ConvertibleComparisonRequest.model_validate(request)
    )
    ticket = request.ticket
    snapshots = load_markets([ticket.ticker], markets)
    rows = []
    reference = None
    for steps in (250, 500, 1000):
        if steps > ticket.steps and steps != 250:
            continue
        trial = ticket.model_copy(update={"steps": steps})
        started = perf_counter()
        result = analyse(trial, markets=snapshots)
        value = finite(result["price"])
        if reference is None:
            reference = value
        rows.append({
            "name": f"CRR {steps} steps",
            "engine": "binomial",
            "price": value,
            "difference": value - reference,
            "standard_error": 0.0,
            "runtime_ms": finite((perf_counter() - started) * 1000.0),
            "status": "ok",
            "error": None,
        })
    final = rows[-1]["price"]
    for row in rows:
        row["difference"] = row["price"] - final
        if abs(row["difference"]) > request.tolerance:
            row["status"] = "review"
    return {
        "tolerance": request.tolerance,
        "rows": rows,
        "references": {"final_steps": final},
    }


compare = comparison

