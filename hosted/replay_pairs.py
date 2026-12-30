"""Rebuild dated contract examples from frozen peer observations."""

import json
from pathlib import Path

from derivpricing.instruments.equity import Autocallable, BasketOption, LookbackOption

from .matched import RANGE_NOTE, range_rows
from .pairs import (
    AmericanOption,
    american_pair,
    attach_book,
    brentq,
    date,
    issuer_bulls,
    record,
    residual_call,
    tencent,
    variance_future,
)
from .spx_smile import archived

HK = 'https://www.hkex.com.hk/eng/stat/smstat/dayquot/d261229e.htm'
US = 'https://www.dolthub.com/repositories/post-no-preference/options'
VA = 'https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VA/VA_2027-{}.csv'


def replay():
    cases = {}
    def add(key, note, rows):
        cases[key] = dict(note=note, rows=rows)
    history=json.loads(Path(__file__).with_name('matched_history.json').read_text())
    archived(history)
    latest=history[-1]
    add(
        "european",
        (
            "30 Dec · NIFTY points · 25 Jan expiry. Peer last prices at "
            "strikes 25,350 and 25,450. Assumed INR rate 6%. Trade times are "
            "unavailable."
        ),
        latest["nifty"],
    )
    cases['european']['history']=[dict(day=x['day'],rows=x['nifty']) for x in history]
    rate = .04343452054794521
    put,call = american_pair(736.27,31,rate,0,736,(729,'put',7.42),(744,'call',7.96))
    add(
        "american",
        (
            "29 Dec · USD per share · SPY 29 Jan expiry. CRR with 1,000 steps "
            "and neighboring 729 put and 744 call mids. Both 736 sides "
            "withheld."
        ),
        [
            record(
                "SPY 736 " + side,
                p,
                m,
                url="https://chartexchange.com/symbol/opra-spy20270129"
                + side[0]
                + "736/historical/",
            )
            for side, p, m in [("put", put, 9.60), ("call", call, 12.54)]
        ],
    )
    a,b,_,_ = tencent(date(2026,12,29),348.2,.125,.0135)
    add(
        "asian",
        (
            "29 Dec · HKD per Tencent warrant. Same-issuer 20160 for 13020. "
            "Equal IV blend of 20160 and 13249 for 20540. Strike risk remains."
        ),
        [
            record("HK 13020 · 465 call", a, 0.02, url=HK),
            record("HK 20540 · 418 call", b, 0.165, url=HK),
        ],
    )
    add('digital','30 Dec · '+RANGE_NOTE,range_rows(latest['ranges']))
    cases['digital']['history']=[dict(day=x['day'],rows=x['ranges']) for x in history]
    aug,october = issuer_bulls(19.71,.120,.085)
    residuals = [residual_call(19.71,k,h,d,.62)[1] for k,h,d in [(15.4,16,241),(12.9,13.5,302)]]
    add(
        "barrier",
        (
            "29 Dec · HKD per Lenovo bull certificate. SG funding implied by "
            "58007 and 55246. Separate residual-value scenarios at 62% "
            f"volatility give {residuals[0]:.5f} and {residuals[1]:.5f}. "
            "Neither validates a zero-rebate barrier."
        ),
        [
            record("HK 56804", aug, 0.044, "Issuer estimate", HK),
            record("HK 61232", october, 0.07, "Issuer estimate", HK),
        ],
    )
    # 252 * 10000 * sum of squared SPX log returns since first listed close,
    # from FRED SP500, July 20 / August 24 through December 28.
    add(
        "variance",
        (
            "28 Dec · Cboe futures in variance points. Realized SPX returns "
            "plus total variance interpolated from VIX9D, VIX and VIX3M. "
            "Separate from OTC swaps."
        ),
        [
            record(
                "VA Jan 15",
                variance_future(36944.091893903045, 112, 13, 18, (9, 13.37), (30, 15.43)),
                315,
                "Future estimate",
                VA.format("01-15"),
            ),
            record(
                "VA Feb 19",
                variance_future(32900.9446748104, 87, 36, 53, (30, 15.43), (93, 18.25)),
                364.50,
                "Future estimate",
                VA.format("02-19"),
            ),
        ],
    )

    # Snapshot closes and independently observed vanilla quotes. No exotic mark inferred.
    def volatility(s,k,m):
        return brentq(lambda v:AmericanOption(k,31,'call').price_binomial(s,rate,v)-m,.01,2)
    equity = [(name,s,volatility(s,k,m)) for name,s,k,m in
              [('SPY',736.27,744,7.96),('MSFT',461.84,465,19.95),('AAPL',343.4,345,9.10)]]
    def model(name,p):
        return record(name,p,None,'Model only',US)

    text = (
        "29 Dec · 31 days · USD. No matching transaction verified. Links show "
        "vanilla calibration sources."
    )
    add(
        "lookback",
        text + " Fixed ATM strike, continuous running high.",
        [
            model(n + " call", LookbackOption(s, 31, "call").price_analytic(s, rate, v))
            for n, s, v in equity[:2]
        ],
    )
    add(
        "basket",
        text + " Equal weights, ATM call, assumed 0.50 correlation.",
        [
            model(
                "SPY + " + n,
                BasketOption((736.27 + s) / 2, 31, "call", (0.5, 0.5))
                .price_mc(
                    [736.27, s], rate, [equity[0][2], v], [[1, 0.5], [0.5, 1]], paths=50000, seed=42
                )
                .price,
            )
            for n, s, v in equity[1:]
        ],
    )
    add(
        "autocallable",
        text
        + " Per 100 face, days 15 and 31, 1% coupon at 80%, call at par and daily 60% knock-in.",
        [
            model(
                n + " note",
                Autocallable(
                    (s,),
                    (15, 31),
                    0.01,
                    coupon_barrier=0.8,
                    knock_in=0.6,
                    monitoring="daily",
                    notional=100,
                    memory=False,
                )
                .price_mc([s], rate, [v], paths=50000, seed=42)
                .price,
            )
            for n, s, v in equity[:2]
        ],
    )
    # Validation books only. The original trade and the input peer books stay distinct.
    for key, quotes, timing, url in [
        ('american',[(9.57,9.69),(12.54,12.64)],'EOD',US),
        ('asian',[(.019,.020),(.164,.165)],'Close',HK),
        ('barrier',[(.044,.045),(.069,.071)],'Close',HK)]:
        for row,(bid,ask) in zip(cases[key]['rows'],quotes,strict=True):
            attach_book(row,bid,ask,timing,url)
    return cases


if __name__ == '__main__':
    cases = replay()
    path = Path(__file__).with_name('comparisons.js')
    marker = '// Frozen contract replay\n'
    source = path.read_text().split(marker)[0]
    path.write_text(
        source
        + marker
        + "const datedChecks = "
        + json.dumps(cases, allow_nan=False, indent=2)
        + ";\n"
    )
    for key,item in cases.items():
        print(
            key,
            [
                (
                    round(x["price"], 6),
                    round((x["price"] / x["market"] - 1) * 100, 3) if x["market"] else None,
                )
                for x in item["rows"]
            ],
        )
