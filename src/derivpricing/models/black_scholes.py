import math


class BlackScholesModel:
    def __init__(
        self,
        stock=None,
        strike=None,
        rate=None,
        vol=None,
        time=None,
        *,
        spot=None,
        volatility=None,
        dividend_yield=0.0,
    ):
        if spot is not None:
            stock = spot
        if volatility is not None:
            vol = volatility

        if stock is None or rate is None or vol is None:
            raise TypeError("BlackScholesModel requires spot, rate, and volatility")
        if time is None:
            time = 1.0
        numeric_values = (stock, rate, vol, time, dividend_yield)
        if strike is not None:
            numeric_values += (strike,)
        if not all(isinstance(value, (int, float)) for value in numeric_values):
            raise TypeError("Black-Scholes inputs must be numeric")

        if stock < 0:
            raise ValueError("spot must be nonnegative")
        if strike is not None and strike <= 0:
            raise ValueError("strike must be positive")
        if vol < 0:
            raise ValueError("volatility cannot be negative")
        if dividend_yield < 0:
            raise ValueError("dividend_yield cannot be negative")
        if time < 0:
            raise ValueError("time cannot be negative")

        self.spot = float(stock)
        self.stock = float(stock)
        self.strike = None if strike is None else float(strike)
        self.rate = float(rate)
        self.volatility = float(vol)
        self.vol = float(vol)
        self.dividend_yield = float(dividend_yield)
        self.time = float(time)

    def BSM_call(self):
        total_vol = self.vol * math.sqrt(self.time)
        d1 = (
            math.log(self.stock / self.strike)
            + (self.rate - self.dividend_yield + 0.5 * self.vol**2) * self.time
        ) / total_vol
        d2 = d1 - total_vol
        from statistics import NormalDist

        normal = NormalDist()
        return self.stock * math.exp(-self.dividend_yield * self.time) * normal.cdf(
            d1
        ) - self.strike * math.exp(-self.rate * self.time) * normal.cdf(d2)

    def BSM_put(self):
        total_vol = self.vol * math.sqrt(self.time)
        d1 = (
            math.log(self.stock / self.strike)
            + (self.rate - self.dividend_yield + 0.5 * self.vol**2) * self.time
        ) / total_vol
        d2 = d1 - total_vol

        from statistics import NormalDist

        normal = NormalDist()
        return self.strike * math.exp(-self.rate * self.time) * normal.cdf(
            -d2
        ) - self.stock * math.exp(-self.dividend_yield * self.time) * normal.cdf(-d1)

    def BSM_put_call_parity(self):
        return (
            self.BSM_call()
            - self.BSM_put()
            - (
                self.stock * math.exp(-self.dividend_yield * self.time)
                - self.strike * math.exp(-self.rate * self.time)
            )
        )
