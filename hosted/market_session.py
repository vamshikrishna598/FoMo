"""Dated tape review. The target transaction never enters its own calibration."""
from datetime import date
from math import exp, sqrt

import numpy as np
from scipy.optimize import brentq

from derivpricing.instruments.equity import EuropeanOption


def days(start, end):
    return (date.fromisoformat(end)-date.fromisoformat(start)).days


def realized(prices):
    return float(np.std(np.diff(np.log(prices)), ddof=1)*sqrt(252))


ASOF='2026-12-29'
SP='https://www.optionistics.com/quotes/stock-option-chains/SPX?date=2026-12-28&expirations=0&greeks=0&nonstd=-1&putcall=all&range=ntm&strike=7400'
SPY='https://finviz.com/stock?b=1&bd=bd-map&ov=list_strike&p=w&r=y2&s=723&t=SPY&tt=tt-table&ty=oc'
VOL='https://robomacro.com/notes/VIX_Daily/VIX_Daily_20261229.html'
V9='https://www.investing.com/indices/s-p-500-9day-volatility-historical-data'
def autocall():
    from derivpricing.instruments.equity import Autocallable
    closes=[99.92,102.89,103.05,100.48,102.12,102.04,99.90,94.83,94.64,93.71,
            94.14,94.19,96.43,94.93,92.55,90.59,93.53,94.87,93.57,91.91,88.77]
    v=realized(closes)
    def run(sigma,hit=False):
        note=Autocallable((108.88,),tuple(days(ASOF,x) for x in ('2027-03-22','2027-06-22')),
                          .03,coupon_barrier=1e-12,knock_in=.59,monitoring='daily',
                          already_hit=hit,memory=False,notional=100)
        return note.price_mc([100.225],0,[sigma],q=-.04,paths=50000,seed=42)
    result=run(v)
    return dict(
        group="Autocallable",
        product="Autocallable",
        name="Leonteq · EchoStar 12%",
        code="CH1447744603",
        label="Dealer midpoint",
        bid=102.85,
        ask=103.73,
        market=(102.85 + 103.73) / 2,
        price=result.price,
        unit="CHF per 100 face",
        inputs=[
            "17:07:59 issuer time · 102.85 bid / 103.73 ask · CHF 1,000 denomination",
            "EchoStar $100.225 on issuer screen · initial $108.88 · barrier $64.2392",
            (
                "March 22 call at 100% · final fixing June 22, 2027 · 3% "
                "quarterly. Dec 28 ex-coupon excluded."
            ),
            (
                f"20 daily returns through Dec 28 · volatility {v:.2%} · assumed "
                "CHF rate 0% and equity drift 4%"
            ),
            f"50,000 Monte Carlo paths · standard error {result.standard_error:.3f} per 100",
        ],
        note=(
            "Indicative valuation. Daily monitoring approximates a continuous "
            "barrier. Base assumes no prior breach. Historical barrier state "
            "and quote accrual treatment are unverified. Issuer credit and "
            "quanto correlation are omitted."
        ),
        scenarios={
            "Barrier previously touched": run(v, True).price,
            "Volatility +10 points": run(v + 0.1).price,
        },
        sources={
            "Leonteq terms and quote": "https://structuredproducts-ch.leonteq.com/isin/CH1447744603?language_id=1",
            "Stock history": "https://stockanalysis.com/stocks/echo/history/",
        },
    )


CLOSE=7393.40
CLOSE_URL='https://apnews.com/article/a258be904578b15928e8122c9aebd531'


def variance(strip_vol=None):
    from derivpricing.instruments.equity.variance_swap import VarianceSwap
    # Official prior sum in squared percentage points. Today's return is added once.
    for symbol,expiry,n,total,prior,market,lo,hi in [
        ('VAF7','2027-01-15',113,125,146.6035,312.75,(9,13.37,'VIX9D'),(30,15.43,'VIX')),
        ('VAK7','2027-05-21',24,123,34.3834,397.25,(93,18.25,'VIX3M'),(186,20.95,'VIX6M'))]:
        d=days(ASOF,expiry)
        w=(d-lo[0])/(hi[0]-lo[0])
        vol=sqrt(((1-w)*lo[0]*lo[1]**2+w*hi[0]*hi[1]**2)/d)
        if strip_vol is not None:
            vol=strip_vol
        remaining=VarianceSwap(0,d,total-n)
        accrued=prior+remaining.realized_variance([7418.97,CLOSE])*10000/252
        def model(sigma):
            return (252*accrued+(total-n)*sigma**2)/total
        implied=sqrt((market*total-252*accrued)/(total-n))
        yield dict(
            group="Variance",
            product="Variance future",
            name="S&P 500 · " + expiry,
            code=symbol,
            label="Cboe settlement",
            market=market,
            price=model(vol),
            unit="Variance points",
            inputs=[
                f"Cboe schedule · {n} of {total} returns elapsed · prior accrued {prior:.4f}",
                (
                    f"SPX 7,418.97 to 7,393.40 · updated sum {accrued:.4f} · realized "
                    f"contribution {252 * accrued / total:.2f}"
                ),
                (
                    f"Uploaded strip · remaining volatility {vol:.2f}%"
                    if strip_vol is not None
                    else (
                        f"{lo[2]} {lo[1]:.2f} and {hi[2]} {hi[1]:.2f} · interpolated "
                        f"remaining volatility {vol:.2f}%"
                    )
                ),
                f"Settlement implies {implied:.2f}% remaining volatility · diagnostic only",
            ],
            note=(
                "User-supplied European strip with finite strike coverage. "
                "Unquoted tails are omitted. This is a futures benchmark."
            )
            if strip_vol is not None
            else (
                "Listed variance futures benchmark only. No OTC swap trade "
                "was confirmed. The model adds realized and remaining "
                "variance using Cboe’s return counts. The Dec 28 closing "
                "volatility curve is held flat for one session. The "
                "settlement and accrued variance include Dec 29. Calendar "
                "interpolation approximates the remaining trading-day "
                "exposure."
            ),
            scenarios={lo[2] + " held flat": model(lo[1]), hi[2] + " held flat": model(hi[1])},
            sources={
                "Cboe settlements": "https://www.cboe.com/markets/us/futures/market-statistics/settlement/futures/daily",
                "Accrual schedule": "https://www.cboe.com/tradable-products/sp-500/variance-futures/variance-calculator",
                "Equation 2": "https://cdn.cboe.com/resources/participant_resources/Cboe_Variance_Calculator_User_Guide.pdf#page=4",
                "Index close": CLOSE_URL,
                "Dec 28 curve": VOL,
                "VIX9D history": V9,
            },
        )


def binary():
    from derivpricing.instruments.equity import DigitalOption
    # Dec 28 close. Derive the forward and a single local IV from the same expiry.
    d=1
    r=.045
    f=7400+(31.15-9.15)*exp(r*d/365)
    v=brentq(lambda x: EuropeanOption(7400,d,'call').price_bsm(f,r,x,q=r)-31.15,.001,2)
    def leg(k,sigma):
        return DigitalOption(k,d,'call','cash',1).price_bsm(f,r,sigma,q=r)
    for lower in (7375,7400):
        upper=lower+25
        def pv(sigma):
            return leg(lower,sigma)-leg(upper,sigma)
        payout=int(lower<=CLOSE<upper)
        yield dict(
            group="Binary",
            product="Range binary",
            name=f"SPX [{lower:,}, {upper:,})",
            code="KXINX-26DEC29H1600",
            label="Payout check",
            unit="USD per $1",
            market=None,
            price=pv(v),
            payout=payout,
            inputs=[
                f"Dec 28 close · SPX 7,418.97 · 1 day to fixing · forward {f:.2f}",
                f"7,400 call / put mids 31.15 and 9.15 · flat IV {v:.2%} · assumed rate 4.5%",
                f"Pays $1 from {lower:,} inclusive to {upper:,} exclusive · 4 pm close 7,393.40",
            ],
            note=(
                "Two cash digitals approximate a range contract under a "
                "continuous distribution. No timestamp-matched premium was "
                "verified. The realized payoff checks the rule only and is "
                "never treated as an observed premium."
            ),
            scenarios={"IV −1 point": pv(v - 0.01), "IV +1 point": pv(v + 0.01)},
            sources={
                "Kalshi rules": "https://kalshi.com/markets/kxinx/sp-500-range/kxinx-26dec29h1600",
                "Optionistics · SPXW": SP,
                "Index close": CLOSE_URL,
            },
        )


HKRATE='https://www.aastocks.com/tc/%28Z%28%27ontesting%3D%40%40UStqW%29%29/mobile/News.aspx?NewsID=NOW.1561342&NewsSource=HK6&NewsType='


SPX_PEERS=((7395,51.95,20.55),(7405,45.10,23.70))
SPY_PEERS=(('2026-12-30',13.35,13.76),('2027-01-04',14.38,14.63))


def listed(spx_mark=(48.30,48.60),spy_mark=(13.93,14.31)):
    from .calibration import spx, spy
    euro,v,f,legs=spx(SPX_PEERS)
    # Invert held-out midpoints only after locking the model value.
    fixed=euro(v)
    market_iv=brentq(lambda z:euro(z)-sum(spx_mark)/2,.001,2)
    yield dict(
        model_iv=v,
        diagnostic_iv=market_iv,
        product="European",
        name="SPX · 7,400 call",
        code="SPXW261231C07400000",
        market=sum(spx_mark) / 2,
        bid=spx_mark[0],
        ask=spx_mark[1],
        price=fixed,
        unit="Index points",
        label="Quote midpoint",
        inputs=[
            "Dec 28 close · SPX 7,418.97 · Dec 31 PM expiry · last 47.90",
            "7,395 call / put mids 51.95 / 20.55 · 7,405 mids 45.10 / 23.70",
            f"Rate assumption 4.5% · forward {f:.3f} · implied volatility {v:.3%}",
        ],
        note=(
            "Both sides at 7,400 were excluded. The two neighboring strikes "
            "give parity forwards and implied volatilities. FoMo averages the "
            "forwards and interpolates volatility in log strike."
        ),
        scenarios={"IV −1 point": euro(v - 0.01), "IV +1 point": euro(v + 0.01)},
        sources={"Target · 7400": SP, **{f"Peer · {k}": SP.replace("7400", str(k)) for k in legs}},
    )
    american,v,weight,ivs=spy(SPY_PEERS)
    fixed=american(v)
    market_iv=brentq(lambda z:american(z)-sum(spy_mark)/2,.001,2)
    yield dict(
        model_iv=v,
        diagnostic_iv=market_iv,
        product="American",
        name="SPY · $723 call",
        code="SPY261231C00723000",
        market=sum(spy_mark) / 2,
        bid=spy_mark[0],
        ask=spy_mark[1],
        price=fixed,
        unit="USD per share",
        label="Quote midpoint",
        inputs=[
            "Dec 29 · 12:18 ET · SPY $736.00 · Dec 31 expiry · delayed screen",
            f"Dec 30 bid / ask 13.35 / 13.76 · IV {ivs[0][1]:.2%}",
            f"Jan 4 bid / ask 14.38 / 14.63 · IV {ivs[1][1]:.2%}",
            f"1,000 steps · IV {v:.2%} · 4.5% rate · no dividend assumed",
        ],
        note=(
            "Only the two other $723 expiries feed the tree. Dec 31 and Jan 4 "
            "are the two intervening trading sessions including the endpoint. "
            "Jan 1 and the weekend carry no interpolation weight. The Dec 31 "
            "quote is reserved for scoring."
        ),
        scenarios={"IV −1 point": american(v - 0.01), "IV +1 point": american(v + 0.01)},
        sources={"Finviz · SPY chain": SPY},
    )


def asian(mark=.020):
    from derivpricing.instruments.equity import AsianOption
    def warrant(k,end,dates):
        return AsianOption(k,days(ASOF,'2027-'+end),'call',
                           fixing_days=tuple(days(ASOF,'2027-'+d) for d in dates.split()))
    peer=warrant(450,'07-05','06-25 06-28 06-29 06-30 07-02')
    target=warrant(465,'07-30','07-23 07-26 07-27 07-28 07-29')
    def pv(w,z):
        return w.price(348.20,.0384857,z,.01614,paths=30000,seed=42)/500
    v=brentq(lambda z:pv(peer,z)-.018,.03,1.2)
    fixed=pv(target,v)
    market_iv=brentq(lambda z:pv(target,z)-mark,.03,1.2)
    return dict(
        model_iv=v,
        diagnostic_iv=market_iv,
        product="Asian",
        name="Tencent · $465 call",
        code="HK 13020",
        label="Warrant price",
        market=mark,
        price=fixed,
        unit="HKD per warrant",
        inputs=[
            "16:15 HKT screen · turnover HK$175,900 · Tencent HK$348.20 · 500 warrants per share",
            "Average closes Jul 23, 26–29 · expiry Jul 30, 2027 · 30,000 paths",
            "6M HIBOR 3.84857% · expected dividend yield 1.614%",
            f"Peer 13134 at HK$0.018 · strike 450 · Jul 5 expiry · fitted volatility {v:.2%}",
        ],
        note=(
            "The peer warrant supplies flat volatility across strikes and "
            "maturities. Both use five scheduled trading days before expiry. "
            "Issuer risk, disruptions and settlement lag are omitted."
        ),
        scenarios={"IV −2 points": pv(target, v - 0.02), "IV +2 points": pv(target, v + 0.02)},
        sources={
            "ET Net · 00700": "https://content.etnet.com.hk/content/cpyrevamp/tc/stock_quote.php?code=00700",
            "HKEX 13020": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0529/2026052901153.pdf#page=2",
            "HKEX 13134": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0601/2026060102435.pdf#page=2",
            "HIBOR": HKRATE,
        },
    )


def barrier():
    from derivpricing.instruments.equity import BarrierOption
    v=realized([19.71,18.35,18.93,18.12,18.11,19.05,18.92,18.82,17.93,17.28,17.04,16.87,18.37,18.86,19.09,18.35,19.04,19.03,18.81,18.69,19.04])
    def pv(z):
        return (
            BarrierOption(15.4, days(ASOF, "2027-08-27"), "call", 16, "down_out").price_analytic(
                19.71, 0.0384857, z, q=0.02
            )
            / 100
        )

    return dict(
        product="Barrier",
        name="Lenovo · bull CBBC",
        code="HK 56804",
        market=0.044,
        price=pv(v),
        unit="HKD per unit",
        label="Related CBBC",
        skip=True,
        inputs=[
            "16:20 HKT screen · HK$178k turnover · spot 19.71 · strike 15.40 · call level 16",
            "100 units per share · Aug 27 last trading day · Aug 30, 2027 expiry",
            f"20-return volatility {v:.2%} · HIBOR 3.84857% · dividend assumption 2%",
        ],
        note=(
            "Scenario only. A category R certificate can pay a residual value "
            "on a mandatory call. FoMo uses a continuously monitored "
            "zero-rebate down-and-out call to the last trading day and omits "
            "funding adjustments. Confirm call status with the issuer."
        ),
        scenarios={"Volatility +5 points": pv(v + 0.05)},
        sources={
            "SG price": "https://hk.warrants.com/tc/stock/hs-tech-index/top-mover",
            "SG terms": "https://hk.warrants.com/tc/cbbc/indicator/code/56804",
            "Lenovo": "https://stockanalysis.com/quote/hkg/0992/history/",
            "HIBOR": HKRATE,
        },
    )


def records():
    digital=next(binary())
    digital.update(code='KXINX-26DEC29H1600-B7387',market=.18,label='Ask · time unknown',skip=True)
    digital["inputs"].insert(
        0, "Kalshi YES ask $0.18 · NO ask $0.89 · Dec 29 expiry. Quote may predate this session."
    )
    digital["note"] = (
        (
            "The asking price has no verified timestamp. The model uses two "
            "cash digitals at the Dec 28 close. The $1 realized payout is "
            "separate from the premium."
        )
    )
    va=next(variance())
    va.update(product='Variance swap',label='Futures settlement')
    basket = dict(
        product="Basket",
        name="Barclays · Cash Collect",
        code="XS3120880615",
        price=None,
        market=None,
        unit="EUR",
        label="Different payoff",
        inputs=["Related EuroTLX sale · €69.88 at 09:56:24 CET · quantity 8"],
        note=(
            "This four-stock certificate has conditional payments. Its sale "
            "cannot establish a weighted basket call premium."
        ),
        scenarios={},
        sources={
            "Borsa Italiana": "https://www.borsaitaliana.it/borsa/cw-e-certificates/eurotlx/scheda/XS3120880615-ETLX.html?lang=it"
        },
    )
    lookback = dict(
        product="Lookback",
        name="ČSOB · Racer 2027",
        code="CZ0000302864",
        price=None,
        market=None,
        unit="CZK",
        label="Terms only",
        inputs=["Lookback Racer Transatlantic · issuance document only"],
        note=(
            "No dated secondary quote for a matching lookback option was "
            "verified. Issue proceeds are excluded."
        ),
        scenarios={},
        sources={
            "ČSOB terms": "https://www.csob.cz/documents/10710/75593/emisni-dodatek-ic-cz0000302864.pdf"
        },
    )
    rows=[]
    for g, items in [
        ("Quotes", [autocall(), *listed(), asian()]),
        ("Benchmarks", [va]),
        ("Review", [digital, barrier(), basket, lookback]),
    ]:
        for row in items:
            row['group']=g
            row["kind"] = {"Range binary": "digital", "Variance swap": "variance"}.get(
                row["product"], row["product"].lower()
            )
            row["date"] = {
                "European": "28 Dec",
                "Range binary": "Time unknown",
                "Basket": "Related only",
                "Lookback": "No quote",
            }.get(row["product"], "29 Dec")
            rows.append(row)
    return rows


