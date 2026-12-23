"""European and American-style vanilla equity instruments."""

from dataclasses import dataclass
from math import exp, isfinite

from derivpricing.analytics import interpol_r as ip
from derivpricing.analytics.implied_vol import implied_volatility
from derivpricing.marketdata.quotes import YahooFinanceQuotes as mktd
from derivpricing.models.black_scholes import BlackScholesModel


@dataclass(frozen=True)
class EuropeanCall:
    strike: float
    expiry: float

    def __post_init__(self):
        if not isfinite(self.strike) or self.strike <= 0:
            raise ValueError("strike must be positive")
        if not isfinite(self.expiry) or self.expiry < 0:
            raise ValueError("expiry cannot be negative")

    def payoff(self, spot):
        return max(float(spot) - self.strike, 0.0)


@dataclass(frozen=True)
class EuropeanPut:
    strike: float
    expiry: float

    def __post_init__(self):
        if not isfinite(self.strike) or self.strike <= 0:
            raise ValueError("strike must be positive")
        if not isfinite(self.expiry) or self.expiry < 0:
            raise ValueError("expiry cannot be negative")

    def payoff(self, spot):
        return max(self.strike - float(spot), 0.0)


def vanilla_european_call(ticker, strike, time):
    stock = mktd.get_stock_price(ticker)
    if time == 0:
        print(f'error: zero time to expiry at time {strike, time}')
        return max(stock - strike, 0.0)             
    
    vol = implied_volatility(stock, strike, time, 'call')
    rate = ip.interpolate_rates(time)  
    if vol == 0:
        print(f'error: zero volatility at time {strike, time}')
        return max(stock - strike * exp(-rate * time), 0.0) 

    return BlackScholesModel(stock, strike, rate, vol, time).BSM_call()

def vanilla_european_put(ticker, strike, time):
    stock = mktd.get_stock_price(ticker)
    if time == 0:
        print(f'error: zero time to expiry at time {strike, time}')
        return max(strike - stock, 0.0)            
    vol = implied_volatility(stock, strike, time, 'put')
    rate = ip.interpolate_rates(time)  
    if vol == 0:
        print(f'error: zero volatility at time {strike, time}')
        return max(strike * exp(-rate * time) - stock, 0.0) 

    return BlackScholesModel(stock, strike, rate, vol, time).BSM_put()
