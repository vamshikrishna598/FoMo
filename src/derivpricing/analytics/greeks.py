"""Sensitivity calculations and frozen-volatility Greek helpers."""


def bsm_european_greeks_from_market(option, market=None, ticker=None,
                                    vol_model="svi", vol=None):
    """Reusable market-based BSM Greek adapter for European equity options."""
    if not hasattr(option, "greeks_from_market"):
        raise AttributeError("The option does not provide greeks_from_market")
    return option.greeks_from_market(
        market=market,
        ticker=ticker,
        vol_model=vol_model,
        vol=vol,
    )
