"""One self-contained comparison set per EOD book. No network in model functions."""
import json
import logging
from math import isfinite, log, sqrt

from derivpricing.instruments.equity import (
    AmericanOption,
    AsianOption,
    Autocallable,
    BarrierOption,
    BasketOption,
    DigitalOption,
    EuropeanOption,
    LookbackOption,
    VarianceSwap,
)

from .market_validation import mid, training_iv, valid_quote

KINDS=('american','european','digital','variance','asian','barrier','autocallable','basket','lookback')
DOLT='https://www.dolthub.com/repositories/post-no-preference/options'
SOURCES={'DoltHub options':DOLT,'Stocks':DOLT.replace('options','stocks'),
         'License':'https://creativecommons.org/licenses/by-sa/4.0/'}


def card(day,key,title,contract,price,inputs,note,unit='USD per unit',sources=None,
         market=None,label='No direct quote',basis='model',**fields):
    if (
        not isfinite(price)
        or price < 0
        or (market is not None and (not isfinite(market) or market <= 0))
    ):
        raise ValueError('Invalid price')
    return dict(kind=key,date=day,name=title,code=contract,price=float(price),inputs=inputs,
                note=note,unit=unit,sources=sources or SOURCES,market=market,label=label,
                basis=basis,skip=market is None,scenarios={},**fields)


def select(book,side):
    """Choose by tenor and moneyness before measuring errors. Never use fitted surface."""
    s=book['spot']
    rows=[x for x in book['rows'] if valid_quote(x)]
    candidates=sorted((x for x in rows if x['option_type']==side),
                      key=lambda x:(abs(x['days']-30),abs(log(x['strike']/s)),x['strike']))
    for t in candidates:
        k=t['strike']
        peers=[x for x in rows if x['expiry']==t['expiry'] and x['strike']!=k]
        lhs=[x for x in peers if x['strike']<k]
        rhs=[x for x in peers if x['strike']>k]
        if not lhs or not rhs:
            continue
        a=max(lhs,key=lambda x:x['strike'])
        b=min(rhs,key=lambda x:x['strike'])
        va,vb=[training_iv(x,s,book['dividend']) for x in (a,b)]
        if va is None or vb is None:
            continue
        w=log(k/a['strike'])/log(b['strike']/a['strike'])
        v=va+w*(vb-va)
        desc=[f"{book['symbol']} spot {s:.2f} · {t['expiry']} · {t['days']} calendar days",
              f"Rate {t['rate']:.3%} · dividend yield {book['dividend']:.2%} · peer IV {v:.3%}"]
        desc.extend(
            (
                f"{x['option_type'].title()} {x['strike']:g} · {x['bid']:.3f} / "
                f"{x['ask']:.3f} · IV {z:.3%}"
            )
            for x, z in ((a, va), (b, vb))
        )
        return t,v,desc
    raise ValueError('No bracketing quotes')


def vanilla(book,american):
    side='put' if american else 'call'
    t,v,inputs=select(book,side)
    s,k,d,r,q=book['spot'],t['strike'],t['days'],t['rate'],book['dividend']
    if american:
        p=AmericanOption(k,d,side).price_binomial(s,r,v,steps=1000,q=q)
        note = (
            "Listed American put. Both sides of the target strike are held "
            "out. Neighboring premiums are inverted with an American tree."
        )
    else:
        p=EuropeanOption(k,d,side).price_bsm(s,r,v,q=q)
        note = (
            "Exercise proxy only. This is a listed American call. Under the "
            "zero dividend and positive rate assumptions, early exercise has "
            "no model benefit. Both sides at this strike are excluded."
        )
    return card(
        book["asof"],
        "american" if american else "european",
        f"{book['symbol']} · {k:g} {side}",
        t["expiry"],
        p,
        inputs,
        note,
        "USD per share",
        market=mid(t),
        bid=t["bid"],
        ask=t["ask"],
        basis="direct" if american else "proxy",
        label="Midpoint" if american else "US call proxy",
    )


def vertical(book):
    # Two held-out calls, calibration strikes strictly outside the spread.
    calls=[x for x in book['rows'] if valid_quote(x) and x['option_type']=='call']
    for d in sorted(set(x['days'] for x in calls),key=lambda n:abs(n-30)):
        chain=sorted([x for x in calls if x['days']==d],key=lambda x:x['strike'])
        if len(chain) < 4:
            continue
        a,lower,h,b=chain[:4]
        s = book["spot"]
        q = book["dividend"]
        va,vb=[training_iv(x,s,q) for x in (a,b)]
        if va is None or vb is None:
            continue
        width=h['strike']-lower['strike']
        k=(h['strike']+lower['strike'])/2
        z=va+(vb-va)*log(k/a['strike'])/log(b['strike']/a['strike'])
        p=DigitalOption(k,d,'call','cash',1).price_bsm(s,lower['rate'],z,q=q)
        low=(lower['bid']-h['ask'])/width
        high=(lower['ask']-h['bid'])/width
        if not 0 < low <= high <= 1:
            continue
        return card(
            book["asof"],
            "digital",
            f"{book['symbol']} · digital call",
            lower["expiry"],
            p,
            [
                f"Spot {s:.2f} · digital strike {k:g} · rate {lower['rate']:.3%} · IV {z:.2%}",
                f"Call spread {lower['strike']:g} / {h['strike']:g} divided by {width:g}",
                f"Outer training strikes {a['strike']:g} and {b['strike']:g}",
            ],
            (
                "A finite-width call spread approximates a $1 binary. The two "
                "legs are excluded from the IV fit. The spread has a ramp "
                "payoff and is only a proxy."
            ),
            "USD per $1",
            market=(low + high) / 2,
            bid=low,
            ask=high,
            basis="proxy",
            label="Spread proxy",
        )
    raise ValueError('No usable call vertical')


def strip(book,vix=None):
    points=[]
    for d in sorted(set(x['days'] for x in book['rows'])):
        rows = sorted(
            [x for x in book["rows"] if x["days"] == d and valid_quote(x)],
            key=lambda x: x["strike"],
        )
        if len(rows) < 10:
            continue
        f=rows[0]['forward']
        if not rows[4]["strike"] < f < rows[-5]["strike"]:
            continue
        value=VarianceSwap(0,d,d).strip_variance(f,rows[0]['rate'],
                       [x['strike'] for x in rows],[mid(x) for x in rows])
        points.append((d,value,len(rows)))
    a=max(x for x in points if x[0]<=30)
    b=min(x for x in points if x[0]>=30)
    w=(30-a[0])/(b[0]-a[0]) if b!=a else 0
    p=((1-w)*a[0]*a[1]+w*b[0]*b[1])*10000/30
    return card(
        book["asof"],
        "variance",
        "SPY · 30-day implied variance",
        "OTM option strip",
        p,
        [f"{d} days · {n} premiums · volatility {sqrt(v):.2%}" for d, v, n in sorted({a, b})],
        (
            "Truncated SPY option strip with American mids treated as "
            "European equivalents. Total variance is interpolated to 30 days. "
            "VIX squared uses SPX and is a cross-market reference only. No "
            "OTC swap or futures trade is implied."
        ),
        "Variance points",
        sources={
            **SOURCES,
            "VIX history": "https://www.cboe.com/tradable_products/vix/vix_historical_data/",
        },
        market=vix * vix if vix else None,
        basis="proxy" if vix else "model",
        label="VIX² proxy" if vix else "VIX unavailable",
    )


def exotic(book,key,other):
    t,v,inputs=select(book,'call')
    s,k,d,r,q=book['spot'],t['strike'],t['days'],t['rate'],book['dividend']
    name='SPY · '+key.title()
    if key=='asian':
        trade=AsianOption(k,d,'call',fixing_days=tuple(range(d-4,d+1)))
        p=trade.price(s,r,v,q,paths=30000,seed=42)
        inputs.append('Arithmetic average of final five calendar days')
    elif key=='barrier':
        p=BarrierOption(k,d,'call',s*.9,'down_out').price_analytic(s,r,v,q=q)
        inputs.append(f'Continuous down-and-out · barrier {s*.9:.2f} · no rebate')
    elif key=='lookback':
        p=LookbackOption(k,d,'call').price_analytic(s,r,v,q=q)
        inputs.append('Continuous monitoring from today · fixed strike')
    elif key=='basket':
        subset=dict(other,rows=[x for x in other['rows'] if x['expiry']==t['expiry']])
        _,z,details=select(subset,'call')
        name='SPY + MSFT · basket call'
        k=(s+other['spot'])/2
        inputs+=details+['Equal weights · assumed correlation 0.50']
        p=BasketOption(k,d,'call',(.5,.5)).price_mc([s,other['spot']],r,[v,z],
            [[1,.5],[.5,1]],[q,other['dividend']],paths=20000,seed=42).price
    elif key=='autocallable':
        k=s
        inputs.append(
            (
                "New $100 note · halfway and final observations · coupon 1% "
                "at 80% · call 100% · daily knock-in 60%"
            )
        )
        p=Autocallable((s,),(d//2,d),.01,coupon_barrier=.8,knock_in=.6,
            monitoring='daily',notional=100,memory=False).price_mc([s],r,[v],q=q,paths=20000,seed=42).price
    return card(
        book["asof"],
        key,
        name,
        f"{t['expiry']} · {'Initial' if key == 'autocallable' else 'Strike'} {k:.2f}",
        p,
        inputs,
        (
            "Rolling model example using listed vanilla quotes. No "
            "independent price for this exact payoff was verified. The "
            "historical example has separate terms."
        ),
    )


def generate(snapshot,external=False,prior=None):
    day=snapshot['date']
    books=snapshot['books']
    spy=books['SPY']
    jobs={'american':lambda:vanilla(spy,True),'european':lambda:vanilla(books['AMZN'],False),
          'digital':lambda:vertical(books['AMZN']),'variance':lambda:strip(spy)}
    rows={}
    for key in KINDS:
        try:
            rows[key]=jobs[key]() if key in jobs else exotic(spy,key,books['MSFT'])
        except (ValueError,ArithmeticError,IndexError) as error:
            logging.warning('%s unavailable: %s',key,error)
            rows[key]=dict(kind=key,date=day,name=key.title(),code='No matched inputs',price=None,
                market=None,basis='unavailable',unit='—',skip=True,label='Unavailable',inputs=[],
                scenarios={},sources=SOURCES,note='The snapshot lacks sufficient eligible quotes.')
    if external:
        from .public_sources import enrich
        enrich(rows,day,books)
        from .pairs import record
        for key in ('basket','lookback','autocallable'):
            base=rows[key]
            if base['basis']!='model':
                continue
            try:
                alternate=exotic(spy if key=='basket' else books['MSFT'],key,books['AAPL'])
                first,second=('SPY + MSFT','SPY + AAPL') if key=='basket' else ('SPY','MSFT')
                base["checks"] = [
                    record(f"{symbol} · {row['code']}", row["price"], None, "Model only", DOLT)
                    for symbol, row in [(first, base), (second, alternate)]
                ]
                base["checkNote"] = (
                    (
                        "USD. The same payoff assumptions apply to both "
                        "examples. Source links are for vanilla inputs only. "
                        "No matching trade verified."
                    )
                )
            except (KeyError, ValueError, ArithmeticError, IndexError):
                logging.info("Missing inputs for second %s example", key)
    if prior and prior.get('date')==day and prior.get('books')==books:
        rank={'unavailable':0,'model':1,'related':2,'proxy':2,'direct':3}
        for key,old in prior.get('comparisons',{}).items():
            if key=='digital' and (old.get('opening') or rows[key].get('opening')):
                from .matched import retain_opening
                rows[key]=retain_opening(old,rows[key])
                continue
            if (
                key in rows
                and old.get("date") == day
                and rank.get(old.get("basis"), -1) > rank[rows[key]["basis"]]
            ):
                rows[key]=old
    json.dumps(rows,allow_nan=False)
    return rows
