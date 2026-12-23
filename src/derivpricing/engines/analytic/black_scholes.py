"""Closed-form Black-Scholes pricing for European vanilla options."""

from math import exp, log, sqrt
from statistics import NormalDist

from derivpricing.engines.base import PricingEngine
from derivpricing.instruments.equity.vanilla import EuropeanCall, EuropeanPut
from derivpricing.models.black_scholes import BlackScholesModel


class BlackScholesEngine(PricingEngine):
    """Price European calls and puts under Black-Scholes-Merton."""

    def price(self, instrument: EuropeanCall | EuropeanPut, model: BlackScholesModel) -> float:
        if not isinstance(model, BlackScholesModel):
            raise TypeError("BlackScholesEngine requires a BlackScholesModel")
        if not isinstance(instrument, (EuropeanCall, EuropeanPut)):
            raise TypeError("BlackScholesEngine supports EuropeanCall and EuropeanPut")
        if instrument.expiry == 0:
            return instrument.payoff(model.spot)
        if model.volatility == 0:
            forward = model.spot * exp((model.rate - model.dividend_yield) * instrument.expiry)
            discounted_payoff = instrument.payoff(forward)
            return exp(-model.rate * instrument.expiry) * discounted_payoff

        time = instrument.expiry
        volatility_sqrt_time = model.volatility * sqrt(time)
        d1 = (
            log(model.spot / instrument.strike)
            + (model.rate - model.dividend_yield + 0.5 * model.volatility**2) * time
        ) / volatility_sqrt_time
        d2 = d1 - volatility_sqrt_time
        normal = NormalDist()
        spot_pv = model.spot * exp(-model.dividend_yield * time)
        strike_pv = instrument.strike * exp(-model.rate * time)
        if isinstance(instrument, EuropeanCall):
            return spot_pv * normal.cdf(d1) - strike_pv * normal.cdf(d2)
        return strike_pv * normal.cdf(-d2) - spot_pv * normal.cdf(-d1)
