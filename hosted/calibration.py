"""Hold the whole target strike out of each smile. ACT/365 prices, session weights."""
from datetime import date, timedelta
from math import exp, isfinite, log, sqrt

from scipy.optimize import brentq

from derivpricing.instruments.equity import AmericanOption, EuropeanOption, VarianceSwap


def solve(price, mark):
    return brentq(lambda z:price(z)-mark, .001, 3, xtol=1e-10)


def smile(target, days, rate, pairs):
    # (strike, call mid, put mid) for a single expiry and timestamp
    clean={k:(c,p) for k,c,p in pairs if k!=target and min(c,p)>0}
    lower=max(k for k in clean if k<target)
    u=min(k for k in clean if k>target)
    def knot(k):
        c,p=clean[k]
        f=k+(c-p)*exp(rate*days/365)
        opt=EuropeanOption(k,days,'call')
        return f,solve(lambda v:opt.price_bsm(f,rate,v,q=rate),c)
    a,b=knot(lower),knot(u)
    w=log(target/lower)/log(u/lower)
    return (a[0]+b[0])/2, a[1]+w*(b[1]-a[1]), (lower,u)


def term(asof, target, peers, holidays, minutes_left=0):
    # Dates supplied by the market-data adapter, including exchange holidays.
    t=date.fromisoformat(target)
    start=date.fromisoformat(asof)
    rows={date.fromisoformat(d):z for d,z in peers if d!=target}
    left=max(d for d in rows if d<t)
    right=min(d for d in rows if d>t)
    if left<=start or min(rows[left],rows[right])<=0:
        raise ValueError('Need positive future expiries and volatilities')
    def sessions(d):
        return sum(day.weekday()<5 and day.isoformat() not in holidays
                   for day in (left+timedelta(days=i+1) for i in range((d-left).days)))
    w=sessions(t)/sessions(right)
    if not 0<w<1:
        raise ValueError('No session bracket')
    def days(d):return (d-start).days+minutes_left/1440
    a,b=days(left)*rows[left]**2,days(right)*rows[right]**2
    if b < a:
        raise ValueError("Decreasing total variance")
    return sqrt(((1-w)*a+w*b)/days(t)),w


def spx(pairs):
    f,v,legs=smile(7400,3,.045,pairs)
    def pv(sigma):
        return EuropeanOption(7400,3,'call').price_bsm(f,.045,sigma,q=.045)
    return pv,v,f,legs


def spy(peers):
    def call(day,z):
        return AmericanOption(723,day+222/1440,'call').price_binomial(736,.045,z,steps=1000)
    ivs=[]
    for d,b,a in peers:
        if d == "2026-12-31":
            continue
        days=(date.fromisoformat(d)-date(2026,12,29)).days
        ivs.append((d,solve(lambda z:call(days,z),(b+a)/2)))
    v,w=term('2026-12-29','2026-12-31',ivs,{'2027-01-01'},222)
    return lambda z:call(2,z),v,w,ivs


def remaining_strip(rows,forward,rate):
    """Jan 15 SPX European PM strip, as of Dec 29. Require both wings."""
    if not isfinite(forward) or not 0<forward or not -.05<=rate<=.25:
        raise ValueError('Invalid rate or forward')
    quotes={}
    for k,side,b,a in rows:
        if k in quotes or not 0<b<=a or not all(map(isfinite,(k,b,a))):
            raise ValueError('Invalid or duplicate quote')
        if side!=('put' if k<forward else 'call'):
            raise ValueError('Use OTM puts below the forward and calls above')
        quotes[k]=(a+b)/2
    ks=sorted(quotes)
    if len(ks)<10 or ks[4]>=forward or ks[-5]<=forward:
        raise ValueError('Require at least five strikes on each side')
    var=VarianceSwap(0,17,12).strip_variance(forward,rate,ks,[quotes[k] for k in ks])
    return sqrt(var)*100
