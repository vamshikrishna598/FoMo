"""SPX sensitivity experiment. Neither the clocks nor the smiles use range quotes."""
from datetime import date, datetime
from math import exp, isfinite, log, pi, sqrt

import json
import numpy as np
from scipy.optimize import brentq
from scipy.special import ndtr

FIVE_MINUTE = ('https://stock.finance.sina.com.cn/usstock/api/json.php/'
               'US_MinKService.getMinK?symbol=.INX&type=5')
METHODS = ('strikeLinear','deltaLinear','strikeProfile','deltaProfile')
N = 8


def profile(body, day):
    """Average daily variance shares, giving each prior full session equal weight."""
    rows = {}
    cutoff = date.fromisoformat(day)
    for bar in json.loads(body):
        stamp = datetime.strptime(bar['d'], '%Y-%m-%d %H:%M:%S')
        if stamp.date() >= cutoff or stamp.weekday()>=5:
            continue
        minute = stamp.hour*60+stamp.minute-570
        if not 0<minute<=390 or minute%5 or stamp.second:
            continue
        bars = rows.setdefault(stamp.date(),{})
        if minute in bars:
            raise ValueError('Duplicate five-minute observation')
        bars[minute] = bar
    curves, days = [], []
    for session in sorted(rows,reverse=True):
        bars = rows[session]
        if len(bars)!=78:
            continue
        prices = np.array([bars[5]['o']]+[bars[m]['c'] for m in range(5,391,5)],float)
        if not np.all(np.isfinite(prices) & (prices>0)):
            continue
        rv = np.diff(np.log(prices))**2
        if rv.sum()<=0:
            continue
        curves.append(np.r_[0.,np.cumsum(rv)/rv.sum()])
        days.append(session.isoformat())
        if len(days)==N:
            return tuple(reversed(days)), np.mean(curves,axis=0)
    raise ValueError('Need eight complete earlier sessions')


def remaining(curve, elapsed, duration):
    # Stretch or compress session time, including a scheduled early close.
    if not 0<=elapsed<duration:
        raise ValueError('Outside session')
    return 1-float(np.interp(78*elapsed/duration,np.arange(79),curve))


def mapped(smile, f, k, scale, delta):
    """Return total standard deviation and its log-strike derivative.

    Equal Black forward call deltas imply equal d1. At opening log-strike
    x with total deviation w(x), the new log-strike is
    y = s*x + s*(s-1)*w(x)^2/2. Differentiate the map for the digital.
    """
    if not (0<scale<=1 and f>0 and k>0):
        raise ValueError('Invalid mapping')
    a,b,c = smile.coef
    y = log(k/f)
    left,right = log(smile.lo/smile.forward),log(smile.hi/smile.forward)
    if delta:
        def residual(x):
            w = a+b*x+c*x*x
            return scale*(x+.5*(scale-1)*w*w)-y
        x = brentq(residual,left,right,xtol=1e-14)
    else:
        x = log(k/smile.forward)
        if not left<=x<=right:
            raise ValueError('Outside opening strikes')
    w = a+b*x+c*x*x
    slope = b+2*c*x
    if w<=0:
        raise ValueError('Nonpositive deviation')
    if delta:
        jac = 1+(scale-1)*w*slope
        if jac<=0 or 1-x*slope/w-.5*w*slope<=0:
            raise ValueError('Non-monotone delta map')
        first = slope/jac
        second = (2*c-(scale-1)*slope**3)/(scale*jac**3)
    else:
        first,second = scale*slope,scale*2*c
    total = scale*w
    if (1-y*first/total)**2-(total*first/2)**2+total*second < -1e-10:
        raise ValueError('Negative local density')
    return total,first


def price(smile, f, discount, low, scale, delta):
    def tail(k):
        w,slope = mapped(smile,f,k,scale,delta)
        d2 = log(f/k)/w-w/2
        return ndtr(d2)-exp(-d2*d2/2)/sqrt(2*pi)*slope
    lower,upper = tail(low),tail(low+25)
    if not 0<=upper<=lower<=1:
        raise ValueError('Invalid range tails')
    return float(discount*(lower-upper))


def scenarios(smile,spot,elapsed,duration,low,curve,rate=.0434,yield_=.015):
    if not isfinite(spot) or spot<=0 or not 0<=elapsed<duration:
        raise ValueError('Invalid fill')
    years = (duration-elapsed)/(365*86400)
    f = spot*exp((rate-yield_)*years)
    discount = exp(-rate*years)
    shares = (1-elapsed/duration,remaining(curve,elapsed,duration))
    return [price(smile,f,discount,low,sqrt(share),delta)
            for share in shares for delta in (False,True)]


def compare(smile, inputs, low, duration, history):
    """One fixed fill sample for all four methods. No repricing against targets."""
    dates,curve = history
    totals = np.zeros(len(METHODS))
    units = 0.
    for spot,elapsed,n in inputs:
        totals += n*np.asarray(scenarios(smile,spot,elapsed,duration,low,curve))
        units += n
    if not units:
        raise ValueError('No observations')
    return dict(zip(METHODS,(totals/units).tolist(),strict=True),
                dates=dates,first30=1-remaining(curve,1800,duration))
