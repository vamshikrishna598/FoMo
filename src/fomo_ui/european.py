"""European-option API adapter. Financial analytics stay in derivpricing."""
from math import exp, isfinite, log
from time import monotonic, perf_counter
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from derivpricing.instruments.equity.market_adapter import single_market_inputs
from derivpricing.marketdata.snapshot import MarketSnapshot
from derivpricing.models.black_scholes import BlackScholesModel

from .volatility.service import LazySnapshotService


class Manual(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    spot: float = Field(gt=0)
    rate: float = Field(ge=-0.5, le=0.5)
    dividend_yield: float = Field(ge=-0.5, le=1)
    vol: float = Field(gt=0, le=3)


class Overrides(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    spot: float | None = Field(default=None, gt=0)
    rate: float | None = Field(default=None, ge=-0.5, le=0.5)
    dividend_yield: float | None = Field(default=None, ge=-0.5, le=1)
    vol: float | None = Field(default=None, gt=0, le=3)


class Numerical(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    paths: int = Field(default=100_000, ge=100, le=2_000_000)
    steps: int = Field(default=1_000, ge=10, le=20_000)
    time_steps: int = Field(default=400, ge=10, le=5_000)
    space_steps: int = Field(default=800, ge=20, le=5_000)
    steps_per_day: int = Field(default=1, ge=1, le=24)
    seed: int = Field(default=42, ge=0, le=2**32 - 1)
    mc_method: Literal["regular", "antithetic", "control"] = "regular"


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    ticker: str = Field(pattern=r"^[A-Z][A-Z0-9.\-]{0,11}$")
    instrument: Literal["european"] = "european"
    contract_mode: Literal["listed", "custom"] = "custom"
    strike: float | None = Field(default=None, gt=0)
    expiry: str | None = None
    days: int = Field(gt=0, le=3650)
    option_type: Literal["call", "put"]
    engine: Literal["bsm", "binomial", "mc", "pde", "fourier"] = "bsm"
    selection_mode: Literal["quick", "standard", "validation", "manual"] = "standard"
    vol_model: Literal[
        "market_iv",
        "linear",
        "svi",
        "local_vol",
        "heston",
        "manual",
    ] = "svi"
    manual: Manual | None = None
    overrides: Overrides = Field(default_factory=Overrides)
    numerical: Numerical = Field(default_factory=Numerical)
    refresh: bool = False
    contracts: int = Field(default=1, ge=1, le=1_000_000)
    multiplier: int = Field(default=100, ge=1, le=10_000)
    entry_premium: float | None = Field(default=None, ge=0)
    position: Literal["long", "short"] = "long"


class SnapshotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticker: str = Field(pattern=r"^[A-Z][A-Z0-9.\-]{0,11}$")
    refresh: bool = False


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket: Ticket
    tolerance: float = Field(default=0.02, gt=0, le=1)


PRODUCTS = [
    {"id": "european", "label": "European Option", "enabled": True},
    {"id": "american", "label": "American Option", "enabled": False},
    {"id": "digital", "label": "Digital Option", "enabled": False},
    {"id": "asian", "label": "Asian Option", "enabled": False},
    {"id": "barrier", "label": "Barrier Option", "enabled": False},
    {"id": "lookback", "label": "Lookback Option", "enabled": False},
    {"id": "basket", "label": "Basket Option", "enabled": False},
    {"id": "variance", "label": "Variance Swap", "enabled": False},
    {"id": "autocallable", "label": "Autocallable", "enabled": False},
    {"id": "convertible", "label": "Convertible Bond", "enabled": False},
]

ENGINE_MODELS = {
    "bsm": ["market_iv", "linear", "svi", "manual"],
    "binomial": ["market_iv", "linear", "svi", "manual"],
    "pde": ["market_iv", "linear", "svi", "manual"],
    "mc": ["market_iv", "linear", "svi", "manual", "local_vol", "heston"],
    "fourier": ["heston"],
}

SP500_SYMBOLS = (
    "MMM,AOS,ABT,ABBV,ACN,ADBE,AMD,AFL,A,APD,ABNB,AKAM,ALB,ARE,ALGN,ALLE,"
    "LNT,ALL,GOOGL,GOOG,MO,AMZN,AMCR,AEE,AEP,AXP,AIG,AMT,AWK,AMP,AME,AMGN,"
    "APH,ADI,AON,APA,APO,AAPL,AMAT,APP,APTV,ACGL,ADM,ARES,ANET,AJG,AIZ,T,"
    "ATO,ADSK,ADP,AZO,AVY,AXON,BKR,BALL,BAC,BAX,BDX,BRK-B,BBY,BIIB,BLK,"
    "BX,XYZ,BE,BNY,BA,BKNG,BSX,BMY,AVGO,BR,BRO,BF-B,BG,BXP,CHRW,CDNS,"
    "CPT,COF,CAH,CCL,CARR,CVNA,CASY,CAT,CBOE,CBRE,CDW,COR,CNC,CNP,CF,CRL,"
    "SCHW,CHTR,CVX,CMG,CB,CHD,CIEN,CI,CINF,CTAS,CSCO,C,CFG,CLX,CME,CMS,KO,"
    "CTSH,COHR,COIN,CL,CMCSA,FIX,COP,ED,STZ,CEG,COO,CPRT,GLW,CPAY,CSGP,"
    "COST,CRH,CRWD,CCI,CSX,CMI,CVS,DHR,DRI,DDOG,DVA,DECK,DE,DELL,DAL,"
    "DVN,DXCM,FANG,DLR,DG,DLTR,D,DPZ,DASH,DOV,DOW,DHI,DTE,DUK,DD,ETN,EBAY,"
    "ECHO,ECL,EIX,EW,ELV,EME,EMR,ETR,EOG,EQT,EFX,EQIX,ERIE,ESS,EL,EG,"
    "EVRG,P,ES,EXC,EXE,EXPE,EXPD,EXR,XOM,FFIV,FDS,FICO,FAST,FRT,FDX,"
    "FERG,FIS,FITB,FSLR,FE,FISV,FLEX,F,FTNT,FTV,FOXA,FOX,BEN,FCX,GRMN,IT,"
    "GE,GEHC,GEV,GEN,GNRC,GD,GIS,GM,GPC,GILD,GPN,GL,GDDY,GS,HAL,HIG,HAS,"
    "HCA,DOC,HSIC,HSY,HPE,HLT,HD,HON,HRL,HST,HWM,HPQ,HUBB,HUM,HBAN,HII,"
    "IBM,IEX,IDXX,ITW,ILMN,INCY,IR,PODD,INTC,IBKR,ICE,IFF,IP,INTU,ISRG,"
    "IVZ,INVH,IQV,IRM,JBHT,JBL,JKHY,J,JNJ,JCI,JPM,KDP,KEY,KEYS,KMB,KIM,"
    "KMI,KKR,KLAC,KHC,KR,LHX,LH,LRCX,LVS,LDOS,LEN,LII,LLY,LIN,LYV,LMT,L,"
    "LOW,LULU,LITE,LYB,MTB,MPC,MAR,MRSH,MLM,MRVL,MAS,MA,MKC,MCD,MCK,MDT,"
    "MRK,META,MET,MTD,MGM,MCHP,MU,MSFT,MAA,MRNA,MDLZ,MPWR,MNST,MCO,MS,"
    "MOS,MSI,MSCI,NDAQ,NTAP,NFLX,NEM,NWSA,NWS,NEE,NKE,NI,NDSN,NSC,NTRS,"
    "NOC,NCLH,NRG,NUE,NVDA,NVR,NXPI,ORLY,OXY,OKTA,ODFL,OMC,ON,OKE,ORCL,"
    "OTIS,PCAR,PKG,PLTR,PANW,PH,PAYX,PYPL,PNR,PEP,PFE,PCG,PM,PSX,PNW,"
    "PNC,PPG,PPL,PFG,PG,PGR,PLD,PRU,PTC,PEG,PSA,PHM,Q,QCOM,PWR,DGX,RL,"
    "RJF,RDDT,O,REG,REGN,RF,RSG,RMD,RVTY,HOOD,RKT,ROK,ROL,ROP,ROST,RCL,"
    "RTX,SPGI,CRM,SNDK,SBAC,SLB,STX,SRE,NOW,SN,SHW,SPG,SKYD,SWKS,SJM,SW,"
    "SNA,SOLV,SO,LUV,SWK,SBUX,STT,STLD,STE,SYK,SMCI,SYF,SNPS,SYY,TMUS,"
    "TROW,TTWO,TPR,TRGP,TGT,TEL,TDY,TER,TSLA,TXN,TPL,TXT,TMO,TJX,TKO,"
    "TSCO,TT,TDG,TRV,TRMB,TFC,TWLO,TYL,TSN,USB,UBER,UDR,ULTA,UNP,UAL,"
    "UPS,URI,UNH,UHS,VLO,VEEV,VTR,VLTO,VRSN,VRSK,VZ,VRTX,VRT,VTRS,VICI,V,"
    "VST,VMRK,VMC,VYLR,WRB,GWW,WAB,WMT,DIS,WM,WAT,WEC,WFC,WELL,WST,WDC,"
    "WY,WSM,WMB,WTW,WDAY,WYNN,XEL,XYL,YUM,ZBRA,ZBH,ZTS"
).split(",")

_snapshot_service = LazySnapshotService(
    snapshot_factory=lambda symbol: MarketSnapshot(symbol),
    clock=lambda: monotonic(),
)
_cache = _snapshot_service.cache


def snapshot(symbol, refresh):
    return _snapshot_service.load(symbol, refresh)


def number(value):
    result = float(value)
    if not isfinite(result):
        raise ValueError("Backend returned a non-finite value.")
    return result


def public_inputs(snap):
    result = {}
    for name, item in snap.get_resolved_market_inputs().items():
        if not isinstance(item, dict) or "value" not in item:
            continue
        value = item["value"]
        if isinstance(value, (int, float, np.integer, np.floating)):
            result[name] = {
                "value": float(value),
                "source": item.get("source", "unknown"),
            }
    return result


def quote_catalog(snap):
    frame = getattr(snap, "option_chain", None)
    if frame is None or frame.empty:
        return {
            "spot": number(snap.spot),
            "expiries": [],
            "contracts": [],
            "source": "unavailable",
        }
    contracts = []
    for row in frame.itertuples():
        contracts.append(
            {
                "expiry": str(pd.Timestamp(row.expiry).date()),
                "days": int(row.days),
                "side": str(row.option_type).lower(),
                "strike": number(row.strike),
                "bid": number(row.bid),
                "ask": number(row.ask),
                "mid": number(row.mid),
                "volume": (
                    int(row.volume)
                    if pd.notna(getattr(row, "volume", np.nan))
                    else 0
                ),
                "open_interest": (
                    int(row.openInterest)
                    if pd.notna(getattr(row, "openInterest", np.nan))
                    else 0
                ),
                "contract_symbol": getattr(row, "contract_symbol", None),
                "quote_timestamp": str(getattr(row, "lastTradeDate", "") or ""),
                "liquidity_warning": bool(getattr(row, "wide_spread", False)),
            }
        )
    contracts.sort(key=lambda row: (row["days"], row["side"], row["strike"]))
    expiries = sorted(
        {
            (row["days"], row["expiry"])
            for row in contracts
        },
        key=lambda item: item[0],
    )
    return {
        "spot": number(snap.spot),
        "expiries": [
            {"days": days, "date": expiry}
            for days, expiry in expiries
        ],
        "contracts": contracts,
        "source": "original_option_chain",
    }


def chain_rows(snap, ticket, strike):
    frame = snap.vols_df
    subset = frame[frame.days == ticket.days]
    smile = []
    for row in subset.itertuples():
        side = str(row.option_type).lower()
        if side not in ("call", "put"):
            continue
        try:
            iv = number(row.iv_mid)
            if iv > 0:
                smile.append([number(row.strike), side, iv])
        except (AttributeError, TypeError, ValueError):
            pass

    quote = None
    original = getattr(snap, "option_chain", None)
    if isinstance(original, pd.DataFrame) and not original.empty:
        exact = original[
            (original["days"] == ticket.days)
            & (original["strike"].astype(float) == float(strike))
            & (
                original["option_type"].astype(str).str.lower()
                == ticket.option_type
            )
        ]
        if ticket.expiry:
            exact = exact[
                exact["expiry"].astype(str).str.slice(0, 10)
                == ticket.expiry
            ]
        rows = [
            row
            for _, row in exact.iterrows()
            if number(row.bid) > 0 and number(row.ask) >= number(row.bid)
        ]
        if len(rows) == 1:
            row = rows[0]
            quote = {
                "bid": number(row.bid),
                "ask": number(row.ask),
                "mid": (
                    number(row["mid"])
                    if "mid" in row.index
                    else (number(row.bid) + number(row.ask)) / 2
                ),
                "volume": int(row.get("volume", 0) or 0),
                "open_interest": int(row.get("openInterest", 0) or 0),
                "contract_symbol": row.get("contract_symbol"),
                "last_trade": (
                    str(row.get("lastTradeDate"))
                    if pd.notna(row.get("lastTradeDate"))
                    else None
                ),
                "wide_spread": bool(row.get("wide_spread", False)),
            }
    if quote is None:
        exact = subset[
            (subset["strike"].astype(float) == float(strike))
            & (
                subset["option_type"].astype(str).str.lower()
                == ticket.option_type
            )
        ]
        if len(exact) == 1:
            row = exact.iloc[0]
            try:
                bid, ask = number(row["bid"]), number(row["ask"])
                if 0 < bid <= ask:
                    quote = {
                        "bid": bid,
                        "ask": ask,
                        "mid": number(row["mid"]) if "mid" in row else (bid + ask) / 2,
                        "volume": int(row.get("volume", 0) or 0),
                        "open_interest": int(row.get("openInterest", 0) or 0),
                        "contract_symbol": row.get("contract_symbol"),
                        "last_trade": row.get("lastTradeDate"),
                        "wide_spread": bool(row.get("wide_spread", False)),
                    }
            except (KeyError, TypeError, ValueError):
                pass
    return sorted(smile), quote


def _validate_compatibility(ticket):
    supported = ENGINE_MODELS[ticket.engine]
    effective_model = "manual" if ticket.manual is not None else ticket.vol_model
    if effective_model not in supported:
        raise ValueError(
            f"{ticket.engine} does not support {effective_model}; "
            f"choose one of {', '.join(supported)}."
        )


def _resolve_inputs(ticket, snap):
    strike = ticket.strike
    if ticket.manual is not None:
        if strike is None:
            raise ValueError("Manual mode requires a strike.")
        return (
            strike,
            ticket.manual.spot,
            ticket.manual.rate,
            ticket.manual.dividend_yield,
            ticket.manual.vol,
            {
                "spot": {"value": ticket.manual.spot, "source": "manual"},
                "rate": {"value": ticket.manual.rate, "source": "manual"},
                "dividend_yield": {
                    "value": ticket.manual.dividend_yield,
                    "source": "manual",
                },
                "volatility": {
                    "value": ticket.manual.vol,
                    "source": "manual",
                },
            },
        )

    if strike is None:
        strike = number(snap.spot)
    o = ticket.overrides
    if ticket.vol_model in ("heston", "local_vol"):
        # IV remains the UI's ticket-level SVI mark; the selected model supplies dynamics.
        display_model = "svi"
    else:
        display_model = ticket.vol_model
    try:
        spot, rate, vol, q = single_market_inputs(
            snap,
            ticket.days,
            strike=strike,
            vol_model=display_model,
            vol=o.vol,
            option_type=ticket.option_type,
            spot=o.spot,
            rate=o.rate,
            dividend_yield=o.dividend_yield,
        )
    except (RuntimeError, ArithmeticError, ValueError) as exc:
        if display_model != "svi" or o.vol is not None:
            raise
        import warnings

        warnings.warn(
            "SVI calibration unavailable at this snapshot; using the "
            f"supported linear volatility route instead: {exc}",
            RuntimeWarning,
            stacklevel=2,
        )
        spot, rate, vol, q = single_market_inputs(
            snap,
            ticket.days,
            strike=strike,
            vol_model="linear",
            option_type=ticket.option_type,
            spot=o.spot,
            rate=o.rate,
            dividend_yield=o.dividend_yield,
        )
        snap.resolved_market_inputs["volatility"]["source"] = (
            "linear:fallback_from_svi"
        )
    sources = public_inputs(snap)
    return strike, spot, rate, q, vol, sources


def _pricing_trade(ticket, snap, inputs):
    strike, spot, rate, q, vol, _ = inputs
    trade = EuropeanOption(strike, ticket.days, ticket.option_type)
    n = ticket.numerical
    if ticket.manual is not None:
        if ticket.engine == "bsm":
            value = trade.price_bsm(spot, rate, vol, q)
        elif ticket.engine == "binomial":
            value = trade.price_binomial(spot, rate, vol, n.steps, q)
        elif ticket.engine == "pde":
            value = trade.price_pde(
                spot,
                rate,
                vol,
                n.space_steps,
                n.time_steps,
                q,
            )
        elif ticket.engine == "mc":
            value = trade.price_mc(
                spot,
                rate,
                vol,
                n.paths,
                n.seed,
                n.mc_method,
                q,
            )
        else:
            raise ValueError("Fourier pricing requires a snapshot Heston calibration.")
        return value

    if ticket.engine == "binomial":
        result = trade.price_binomial(spot, rate, vol, n.steps, q)
        snap.resolved_market_inputs["pricing_engine"] = {
            "value": ticket.engine,
            "source": "derivpricing",
        }
        return result
    if ticket.engine == "pde":
        result = trade.price_pde(
            spot,
            rate,
            vol,
            n.space_steps,
            n.time_steps,
            q,
        )
        snap.resolved_market_inputs["pricing_engine"] = {
            "value": ticket.engine,
            "source": "derivpricing",
        }
        return result
    if ticket.engine == "mc":
        if ticket.vol_model in ("market_iv", "linear", "svi", "manual"):
            return trade.price_mc(
                spot,
                rate,
                vol,
                n.paths,
                n.seed,
                n.mc_method,
                q,
            )
        return trade.price_from_market(
            market=snap,
            engine="mc",
            vol_model=ticket.vol_model,
            paths=n.paths,
            seed=n.seed,
            steps_per_day=n.steps_per_day,
            return_result=True,
            spot=ticket.overrides.spot,
            rate=ticket.overrides.rate,
            dividend_yield=ticket.overrides.dividend_yield,
        )
    if ticket.engine == "fourier":
        return trade.price_from_market(
            market=snap,
            engine="fourier",
            vol_model="heston",
            spot=ticket.overrides.spot,
            rate=ticket.overrides.rate,
            dividend_yield=ticket.overrides.dividend_yield,
        )
    return trade.price_bsm(spot, rate, vol, q)


def _greeks(trade, inputs):
    _, spot, rate, q, vol, _ = inputs
    return trade.greeks(spot, rate, vol, q)


def _position_metrics(ticket, model_price, quote, spot, strike, rate):
    del spot
    sign = 1.0 if ticket.position == "long" else -1.0
    scale = ticket.contracts * ticket.multiplier
    entry = ticket.entry_premium
    entry_source = "user"
    if entry is None:
        if quote is not None:
            entry = quote["mid"]
            entry_source = "market_midpoint"
        else:
            entry = model_price
            entry_source = "model"
    premium = entry * scale
    position_cashflow = -sign * premium
    position_value = sign * model_price * scale
    position_pnl = sign * (model_price - entry) * scale
    if ticket.option_type == "call":
        maximum_profit = None if ticket.position == "long" else premium
        maximum_loss = premium if ticket.position == "long" else None
        break_even = strike + entry
    else:
        maximum_profit = (
            (strike - entry) * scale if ticket.position == "long" else premium
        )
        maximum_loss = (
            premium if ticket.position == "long" else (strike - entry) * scale
        )
        break_even = strike - entry
    return {
        "entry_premium": float(entry),
        "entry_source": entry_source,
        "position_scale": scale,
        "position_sign": sign,
        "position_cashflow": position_cashflow,
        "position_market_value": position_value,
        "position_pnl": position_pnl,
        "premium_paid_or_received": premium,
        "break_even": break_even,
        "maximum_profit": maximum_profit,
        "maximum_loss": maximum_loss,
        "maximum_profit_unlimited": maximum_profit is None,
        "maximum_loss_unlimited": maximum_loss is None,
    }, entry


def analyse(ticket, snap=None):
    from .model_registry import select_model

    selection = None
    if ticket.selection_mode != "manual":
        selection = select_model("european", ticket.selection_mode)
        ticket = ticket.model_copy(
            update={
                "engine": selection["engine"],
                "vol_model": selection["vol_model"],
            }
        )
    _validate_compatibility(ticket)
    smile, quote, fetched, as_of = [], None, None, None
    if ticket.manual is None:
        if snap is None:
            snap, fetched = snapshot(ticket.ticker, ticket.refresh)
        else:
            fetched = "supplied_snapshot"
        as_of = str(getattr(snap, "as_of", "") or "") or None
        smile_inputs = ticket.strike
        if smile_inputs is None:
            smile_inputs = number(snap.spot)
        smile, quote = chain_rows(snap, ticket, smile_inputs)
        if ticket.contract_mode == "listed" and quote is None:
            raise ValueError(
                "The selected listed contract is unavailable; choose a listed row "
                "from the same expiry and side or switch to Custom."
            )
        if ticket.vol_model == "market_iv" and quote is None:
            raise ValueError(
                "No unique two-sided quote exists for this exact side, strike and days."
            )
    inputs = _resolve_inputs(ticket, snap)
    strike, spot, rate, q, vol, sources = inputs
    effective_vol_model = ticket.vol_model
    if (
        sources.get("volatility", {}).get("source")
        == "linear:fallback_from_svi"
    ):
        effective_vol_model = "linear"
        if selection is not None:
            selection["vol_model"] = "linear"
            selection["reason"] = (
                "SVI calibration did not converge; explicitly warned linear "
                "volatility fallback was used."
            )
    if snap is not None and strike != ticket.strike:
        smile, quote = chain_rows(snap, ticket, strike)
    trade = EuropeanOption(strike, ticket.days, ticket.option_type)
    started = perf_counter()
    result = _pricing_trade(ticket, snap, inputs)
    runtime_ms = (perf_counter() - started) * 1000
    standard_error = getattr(result, "standard_error", None)
    price = number(result.price if hasattr(result, "price") else result)
    greeks_started = perf_counter()
    greeks = _greeks(trade, inputs)
    greeks_runtime_ms = (perf_counter() - greeks_started) * 1000
    position, entry = _position_metrics(
        ticket, price, quote, spot, strike, rate
    )
    T = ticket.days / 365
    forward = snap.get_forward(ticket.days) if snap is not None else float(
        trade.forward(spot, rate, q)
    )
    discount_factor = (
        snap.get_discount_factor(ticket.days)
        if snap is not None
        else exp(-rate * T)
    )
    intrinsic = number(trade.payoff(spot))
    time_value = price - intrinsic
    if abs(spot - strike) < 0.01 * strike:
        moneyness = "ATM"
    elif (
        ticket.option_type == "call" and spot > strike
    ) or (
        ticket.option_type == "put" and spot < strike
    ):
        moneyness = "ITM"
    else:
        moneyness = "OTM"
    log_forward_moneyness = log(strike / forward)
    if quote is None:
        spread_status = "No comparable quote"
        model_minus_mid = None
    else:
        model_minus_mid = price - quote["mid"]
        if price < quote["bid"]:
            spread_status = "Below bid"
        elif price > quote["ask"]:
            spread_status = "Above ask"
        else:
            spread_status = "Inside spread"

    curve = _chart_curve(ticket, trade, spot, rate, q, vol, entry)
    stress = _stress_grid(trade, spot, rate, q, vol, price)
    stress_position = [
        [
            (
                value
                * ticket.contracts
                * ticket.multiplier
                * position["position_sign"]
                if value is not None
                else None
            )
            for value in row
        ]
        for row in stress
    ]
    signed_greeks = {
        key: number(value)
        for key, value in greeks.items()
        if key in {"delta", "gamma", "vega", "theta", "rho"}
    }
    position_greeks = {
        key: value * position["position_scale"] * position["position_sign"]
        for key, value in signed_greeks.items()
    }
    parity = number(
        BlackScholesModel(
            stock=spot,
            strike=strike,
            rate=rate,
            vol=vol,
            time=T,
            dividend_yield=q,
        ).BSM_put_call_parity()
    )
    source_map = sources
    if snap is not None:
        source_map = public_inputs(snap)
    quote_timestamps = (
        {
            name: str(value)
            for name, value in snap.quote_timestamps.items()
        }
        if snap is not None
        else {}
    )
    heston = (
        heston_parameters(snap)
        if ticket.vol_model == "heston" and snap is not None
        else None
    )
    return {
        "strike": strike,
        "expiry": ticket.expiry,
        "days": ticket.days,
        "inputs": {
            "spot": spot,
            "rate": rate,
            "dividend_yield": q,
            "vol": vol,
        },
        "price": price,
        "quote": (
            [quote["bid"], quote["ask"]] if quote is not None else None
        ),
        "quote_details": quote,
        "smile": smile,
        "greeks": signed_greeks,
        "position_greeks": position_greeks,
        "greek_method": "Analytical frozen-IV BSM",
        "intrinsic": intrinsic,
        "time_value": time_value,
        "forward": forward,
        "discount_factor": discount_factor,
        "moneyness": moneyness,
        "log_forward_moneyness": log_forward_moneyness,
        "model_minus_mid": model_minus_mid,
        "spread_status": spread_status,
        "parity": parity,
        "listed_reference_is_american": ticket.contract_mode == "listed",
        "curve": curve,
        "stress": stress,
        "stress_position": stress_position,
        "position": position,
        "runtime_ms": runtime_ms,
        "greeks_runtime_ms": greeks_runtime_ms,
        "standard_error": (
            number(standard_error) if standard_error is not None else None
        ),
        "ci95": (
            [price - 1.96 * number(standard_error),
             price + 1.96 * number(standard_error)]
            if standard_error is not None
            else None
        ),
        "convergence": [],
        "loaded": fetched,
        "as_of": as_of,
        "model": "manual" if ticket.manual else effective_vol_model,
        "engine": ticket.engine,
        "sources": source_map,
        "quote_timestamps": quote_timestamps,
        "heston": heston,
        "market_diagnostics": (
            snap.get_market_diagnostics() if snap is not None else None
        ),
        "chart_methodology": (
            "Selected BSM engine"
            if ticket.engine == "bsm"
            else "Frozen-IV BSM approximation; reference only"
        ),
        "contracts": ticket.contracts,
        "multiplier": ticket.multiplier,
        "position_side": ticket.position,
        "model_selection": selection
        or {
            "mode": "manual",
            "engine": ticket.engine,
            "vol_model": ticket.vol_model,
            "reason": "User-selected compatible engine and volatility model.",
        },
    }


def _chart_curve(ticket, trade, spot, rate, q, vol, entry):
    half_range = 0.60
    grid = np.linspace(spot * (1 - half_range), spot * (1 + half_range), 161)
    fractions = (0.0, 0.25, 0.5, 0.75, 1.0)
    curves = {}
    position_sign = 1.0 if ticket.position == "long" else -1.0
    scale = ticket.contracts * ticket.multiplier
    for fraction in fractions:
        remaining_days = max(0.0, ticket.days * (1 - fraction))
        horizon_trade = EuropeanOption(
            trade.strike,
            remaining_days,
            trade.option_type,
        )
        values = []
        for underlying in grid:
            model_price = number(
                horizon_trade.price_bsm(
                    float(underlying), rate, vol, q
                )
            )
            expiry_payoff = number(horizon_trade.payoff(underlying))
            per_share_pnl = position_sign * (model_price - entry)
            values.append(
                {
                    "spot": float(underlying),
                    "value": model_price,
                    "value_position": model_price * scale * position_sign,
                    "expiry_payoff": expiry_payoff,
                    "expiry_payoff_position": (
                        expiry_payoff * scale * position_sign
                    ),
                    "expiry_pnl": position_sign * (expiry_payoff - entry),
                    "pnl": per_share_pnl,
                    "pnl_position": per_share_pnl * scale,
                    "remaining_days": remaining_days,
                }
            )
        curves[str(fraction)] = values
    return curves


def _stress_grid(trade, spot, rate, q, vol, base_price):
    rows = []
    for iv_bump in (5, 2, 0, -2, -5):
        row = []
        shocked_vol = vol + iv_bump / 100
        for spot_bump in (-10, -5, 0, 5, 10):
            if shocked_vol <= 0:
                row.append(None)
                continue
            shocked = number(
                trade.price_bsm(
                    spot * (1 + spot_bump / 100),
                    rate,
                    shocked_vol,
                    q,
                )
            )
            row.append(shocked - base_price)
        rows.append(row)
    return rows


def check_reference(row, reference, tolerance):
    """CI checks for sampling error, absolute tolerance for deterministic prices."""
    if row["price"] is None:
        return
    if reference is None:
        row.update(status="review", review_reason="Reference unavailable")
        return
    gap = row["price"] - reference
    row["difference"] = gap
    se = row["standard_error"]
    limit = tolerance if se is None else 1.96 * se
    row["comparison_limit"] = limit
    row["comparison_basis"] = "absolute" if se is None else "95% sampling interval"
    if abs(gap) > limit:
        row.update(status="review", review_reason="Outside " + row["comparison_basis"])
    if row["vol_model"] == "local_vol":
        detail = row.get("diagnostics") or {}
        pde = detail.get("local_pde")
        if pde is None:
            row.update(status="review", review_reason="Local PDE unavailable")
        else:
            detail["simulation_minus_pde"] = row["price"] - pde
            detail["pde_minus_ticket_bsm"] = pde - reference
            if abs(row["price"] - pde) > limit:
                row.update(status="review", review_reason="MC outside local PDE sampling band")
            if abs(pde - reference) > tolerance:
                row.update(status="review", review_reason="Local PDE differs from ticket BSM")
            if abs(detail["mesh_change"]) > tolerance:
                row.update(status="review", review_reason="Check local PDE grid convergence")


def comparison(request):
    ticket = request.ticket
    if ticket.manual is not None:
        raise ValueError("Engine comparison requires a MarketSnapshot.")
    snap, _ = snapshot(ticket.ticker, ticket.refresh)
    inputs = _resolve_inputs(ticket, snap)
    strike, spot, rate, q, vol, _ = inputs
    trade = EuropeanOption(strike, ticket.days, ticket.option_type)
    n = ticket.numerical
    rows = []
    references = {}

    def run(name, engine, vol_model, fn, reference=None):
        started = perf_counter()
        try:
            result = fn()
            elapsed = (perf_counter() - started) * 1000
            price = number(result.price if hasattr(result, "price") else result)
            se = getattr(result, "standard_error", None)
            se = number(se) if se is not None else None
            ci = [price - 1.96 * se, price + 1.96 * se] if se is not None else None
            rows.append(
                {
                    "name": name,
                    "engine": engine,
                    "vol_model": vol_model,
                    "price": price,
                    "standard_error": se,
                    "ci95": ci,
                    "diagnostics": getattr(result, "diagnostics", None),
                    "runtime_ms": elapsed,
                    "status": "ok",
                    "error": None,
                    "reference": reference,
                    "difference": None,
                }
            )
            return price
        except Exception as exc:
            elapsed = (perf_counter() - started) * 1000
            rows.append(
                {
                    "name": name,
                    "engine": engine,
                    "vol_model": vol_model,
                    "price": None,
                    "standard_error": None,
                    "ci95": None,
                    "runtime_ms": elapsed,
                    "status": "failed",
                    "error": str(exc),
                    "reference": reference,
                    "difference": None,
                }
            )
            return None

    references["constant"] = run(
        "BSM",
        "bsm",
        "svi",
        lambda: trade.price_bsm(spot, rate, vol, q),
    )
    run(
        "Binomial",
        "binomial",
        "svi",
        lambda: trade.price_binomial(spot, rate, vol, n.steps, q),
        "constant",
    )
    run(
        "PDE",
        "pde",
        "svi",
        lambda: trade.price_pde(
            spot,
            rate,
            vol,
            n.space_steps,
            n.time_steps,
            q,
        ),
        "constant",
    )
    for method, label in (
        ("regular", "MC Regular"),
        ("antithetic", "MC Antithetic"),
        ("control", "MC Control Variate"),
    ):
        run(
            label,
            "mc",
            "svi",
            lambda method=method: trade.price_mc(
                spot,
                rate,
                vol,
                n.paths,
                n.seed,
                method,
                q,
            ),
            "constant",
        )
    run(
        "MC Dupire Local Vol",
        "mc",
        "local_vol",
        lambda: trade.price_from_market(
            market=snap,
            engine="mc",
            vol_model="local_vol",
            mc_diagnostics=True,
            paths=n.paths,
            seed=n.seed,
            steps_per_day=n.steps_per_day,
            return_result=True,
            spot=ticket.overrides.spot,
            rate=ticket.overrides.rate,
            dividend_yield=ticket.overrides.dividend_yield,
        ),
        "constant",
    )
    references["heston"] = run(
        "Heston Fourier",
        "fourier",
        "heston",
        lambda: trade.price_from_market(
            market=snap,
            engine="fourier",
            vol_model="heston",
            spot=ticket.overrides.spot,
            rate=ticket.overrides.rate,
            dividend_yield=ticket.overrides.dividend_yield,
        ),
        "heston",
    )
    run(
        "Heston MC",
        "mc",
        "heston",
        lambda: trade.price_from_market(
            market=snap,
            engine="mc",
            vol_model="heston",
            paths=n.paths,
            seed=n.seed,
            steps_per_day=n.steps_per_day,
            return_result=True,
            spot=ticket.overrides.spot,
            rate=ticket.overrides.rate,
            dividend_yield=ticket.overrides.dividend_yield,
        ),
        "heston",
    )
    for row in rows:
        reference_name = row["reference"]
        if reference_name is None:
            row["difference"] = 0.0 if row["price"] is not None else None
            continue
        check_reference(row, references.get(reference_name), request.tolerance)
        if row.get("diagnostics") and row["vol_model"] == "local_vol":
            import warnings

            info = row["diagnostics"]
            if "simulation_minus_pde" in info:
                warnings.warn(
                    f"Local vol, {info['actual_steps']} steps. "
                    f"MC minus local PDE {info['simulation_minus_pde']:+.4f}, "
                    f"local PDE minus ticket BSM {info['pde_minus_ticket_bsm']:+.4f}, "
                    f"PDE mesh change {info['mesh_change']:+.4f}. "
                    f"Outside quotes on {info['wing_step_fraction']:.2%} of path steps. "
                    f"Wing stress (-25%, +25%) {info['wing_low']:.4f}, "
                    f"{info['wing_high']:.4f}.",
                    RuntimeWarning, stacklevel=2,
                )
            elif info.get("pde_warning"):
                warnings.warn(info["pde_warning"], RuntimeWarning, stacklevel=2)
    return {
        "tolerance": request.tolerance,
        "rows": rows,
        "references": references,
        "snapshot": {
            "ticker": snap.ticker,
            "as_of": str(snap.as_of),
            "loaded": str(snap.quote_timestamps.get("spot")),
        },
    }


def heston_parameters(snap):
    if snap is None:
        return None
    params = snap.get_heston_params()
    return {
        "parameters": params,
        "feller_ok": bool(2 * params["kappa"] * params["theta"] >= params["xi"] ** 2),
    }


def expiry_dates(snap):
    catalog = quote_catalog(snap)
    nearest = min(
        catalog["expiries"],
        key=lambda item: abs(item["days"] - 30),
        default=None,
    )
    nearest_strike = min(
        catalog["contracts"],
        key=lambda item: abs(item["strike"] - catalog["spot"]),
        default=None,
    )
    return {
        **catalog,
        "default_expiry": nearest,
        "default_contract": nearest_strike,
    }
