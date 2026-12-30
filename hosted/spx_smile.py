"""Prior-session SPXW smile. No binary prices, SPY proxy or fitted tolerance inputs."""
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .range_density import StickyDensity
import csv
import logging
import re
from datetime import date
from math import exp, isfinite, log, pi, sqrt

import numpy as np
from scipy.optimize import brentq
from scipy.special import ndtr

# Input order: near-ATM call and put, three lower puts and three higher calls.
WINGS=(('c',0),('p',0),('p',-75),('p',-50),('p',-25),('c',25),('c',50),('c',75))


def quote_url(expiry,side,k):
    return f'https://chartexchange.com/symbol/opra-spxw{expiry:%Y%m%d}{side}{k}/historical/'


def prior_mark(body,expiry,previous,side,k):
    """Use only the prior session reference. Never use the expiration print as an input."""
    text=body.decode('utf8').replace('<!-- -->','')
    symbol=f'SPXW{expiry:%y%m%d}{side.upper()}{k*1000:08d}'
    if symbol not in text:
        raise ValueError('Wrong or unavailable SPXW contract')
    def field(pattern):
        match=re.search(pattern,text)
        if not match:
            raise ValueError('Unavailable option field')
        return match[1]
    stamp=field(r'class="cx-pb-time">([^<]+)<')
    price=float(field(r'title="Last Price">([\d,.]+)<').replace(',',''))
    def label(day):
        return f'{day:%b} {day.day}, {day.year}'
    if stamp==label(previous):
        return price
    if stamp!=label(expiry):
        raise ValueError('Unexpected option date')
    change=float(field(r'title="Change Amount">\(([+\-\d,.]+)\)').replace(',',''))
    return round(price-change,6)


def black(f,k,w,side):
    """Black forward premium before discount, w is total standard deviation."""
    d1=log(f/k)/w+w/2
    sign=1 if side=='c' else -1
    return sign*(f*ndtr(sign*d1)-k*ndtr(sign*(d1-w)))


@dataclass(frozen=True)
class Smile:
    forward: float
    discount: float
    coef: tuple
    lo: float
    hi: float
    surface: "StickyDensity | None" = None

    def deviation(self,k):
        a,b,c=self.coef
        u=log(k/self.forward)
        return a+b*u+c*u*u

    def tail(self,k):
        # -dC/dK divided by the discount, including the smile's strike derivative.
        if not self.lo<=k<=self.hi:
            raise ValueError('Boundary outside quoted strikes')
        w=self.deviation(k)
        if not w>0:
            raise ValueError('Invalid smile')
        u=log(k/self.forward)
        d2=-u/w-w/2
        slope=self.coef[1]+2*self.coef[2]*u
        return ndtr(d2)-exp(-d2*d2/2)/sqrt(2*pi)*slope

    def price(self,low,high):
        if high<=low:
            raise ValueError('Invalid range')
        prob=self.tail(low)-self.tail(high)
        if not 0<=prob<=1:
            raise ValueError('Invalid probability')
        return float(self.discount*prob)


def fit(center,marks,days,rate=.0434,*,extra=()):
    if len(marks)!=len(WINGS) or not all(isfinite(v) and v>0 for v in marks) or not 1<=days<=7:
        raise ValueError('Missing or invalid SPXW observations')
    discount=exp(-rate*days/365)
    f=center+(marks[0]-marks[1])/discount
    if abs(f-center)>=25:
        raise ValueError('Unreliable near-ATM parity')
    x = []
    w = []
    points=list(zip(WINGS,marks))
    for offset,price in extra:
        if abs(offset) not in (100,125,150) or not isfinite(price) or price<=0:
            raise ValueError('Invalid additional strike')
        points.append((('c' if offset>0 else 'p',offset),price))
    for (side,offset),price in points:
        if offset==0 and side!=('c' if f<=center else 'p'):
            continue
        k=center+offset
        x.append(log(k/f))
        w.append(brentq(lambda z:black(f,k,z,side)-price/discount,1e-7,.5))
    # Fit in log-forward moneyness, centered and scaled internally by Polynomial.fit.
    coef=np.polynomial.Polynomial.fit(x,w,2).convert().coef
    smile = Smile(
        f,
        discount,
        tuple(map(float, coef)),
        min(center + o for (_, o), _ in points),
        max(center + o for (_, o), _ in points),
    )
    tails=np.array([smile.tail(k) for k in np.linspace(smile.lo,smile.hi,601)])
    if not np.all((tails>=0)&(tails<=1)) or (np.diff(tails)>1e-10).any():
        raise ValueError('Smile fails probability or convexity checks')
    return smile


def load_marks(expiry,previous,center,get):
    return [prior_mark(get(quote_url(expiry,side,center+off)),expiry,previous,side,center+off)
            for side,off in WINGS]


def attach(reports,day,previous,center,marks,spot,vix1d,hour,prior_vix,*,get=None,extra=()):
    expiry=date.fromisoformat(day)
    def build(wings):
        prior=fit(center,marks,(expiry-previous).days,extra=wings)
        return opening_smile(prior,spot,vix1d,hour,prior_vix)

    # Extend only the unsupported side, using observed quotes, never extrapolation.
    smile=build(())
    used=[]
    saved=dict(extra)
    for sign in (-1,1):
        for step in (100,125,150):
            if (smile.lo<=7375 if sign<0 else smile.hi>=7425):
                break
            offset=sign*step
            try:
                if get is None:
                    price=saved[offset]
                else:
                    side='p' if sign<0 else 'c'
                    k=center+offset
                    price=prior_mark(get(quote_url(expiry,side,k)),expiry,previous,side,k)
                trial=used+[(offset,price)]
                smile=build(trial)
                used=trial
            except (KeyError,ValueError,OSError,ArithmeticError):
                logging.info('Extra SPXW wing unavailable at %s',center+offset)
                break
    # Keep this separate from the original smile. A rejected fit cannot
    # remove the existing price or replace it with an unlabelled fallback.
    from .range_density import StickyDensity, calibrate
    try:
        prior=fit(center,marks,(expiry-previous).days,extra=used)
        mix=calibrate(prior,center,marks,used)
        surface=StickyDensity(mix,smile.forward,vix1d/prior_vix,smile.lo,smile.hi)
        smile=replace(smile,surface=surface)
    except (ValueError,ArithmeticError,np.linalg.LinAlgError) as exc:
        logging.warning('Mixture fit unavailable (%s)',type(exc).__name__)
    for row in reports:
        code=row['ticker']
        if not code.startswith(f'KXINX-{expiry:%y%b%d}'.upper()):
            raise ValueError('Wrong expiry')
        low=int(code.split('-B')[1])-12
        if low<smile.lo or low+25>smile.hi:
            continue
        row['priorVix']=prior_vix
        row['smileCount']=len(WINGS)+len(used)
        row['smile']=smile.price(low,low+25)
        row['smileDate']=previous.isoformat()
        row['smileForward']=smile.forward
        row['openingSpot']=spot
        row['openingVix']=vix1d
        row['smileSource']=quote_url(expiry,'c',center)
    return smile


OPEN_URL='https://www.investing.com/indices/us-spx-500-historical-data'
VOL_URL='https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX1D_History.csv'


def index_level(table,session,column):
    for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>',table,re.S):
        fields=[' '.join(re.sub('<[^>]*>',' ',v).split())
                for v in re.findall(r'<td\b[^>]*>(.*?)</td>',row,re.S)]
        if len(fields)>=5 and fields[0] in (session.strftime('%b %d, %Y'),
                                          f"{session:%b} {session.day}, {session.year}"):
            level=float(fields[column].replace(',',''))
            if isfinite(level) and level>0:
                return level
    raise ValueError('Missing dated SPX level')


def enrich(reports,day,get):
    """Optional historical forecast. Never infer missing inputs from range trades."""
    import exchange_calendars as xc
    cal=xc.get_calendar('XNYS')
    expiry=date.fromisoformat(day)
    prev=cal.previous_session(day).date()
    hour=cal.session_close(day).tz_convert('America/New_York').hour
    curve=None
    reason='SPX history unavailable'
    try:
        table=get(OPEN_URL).decode('utf8')
        spot=index_level(table,expiry,2)
        center=round(index_level(table,prev,1)/5)*5
        reason='VIX1D open unavailable'
        levels={r['DATE']:r for r in csv.DictReader(get(VOL_URL).decode('utf-8-sig').splitlines())}
        vix=float(levels[expiry.strftime('%m/%d/%Y')]['OPEN'])
        if not isfinite(vix) or vix<=0:
            raise ValueError(reason)
        reason='Prior VIX1D close unavailable'
        prior_vix=float(levels[prev.strftime('%m/%d/%Y')]['CLOSE'])
        if not isfinite(prior_vix) or prior_vix<=0:
            raise ValueError(reason)
        reason='Prior SPXW marks unavailable'
        marks=load_marks(expiry,prev,center,get)
        reason='Smile fit rejected'
        curve=attach(reports,day,prev,center,marks,spot,vix,hour,prior_vix,get=get)
        reason='Outside fitted strikes'
    except Exception as exc:
        logging.warning('%s (%s)',reason,type(exc).__name__)
    for row in reports:
        if 'smile' not in row:
            row['smileIssue']=reason
    return curve


def archived(history,*,minute_get=None):
    import json
    from pathlib import Path
    observations=json.loads(Path(__file__).with_name('spx_marks.json').read_text())
    for session in history:
        day=session['day']
        x=observations.get(day)
        if x:
            curve=attach(session['ranges'],day,date.fromisoformat(x['previous']),x['center'],
                   x['marks'],x['spot'],x['vix1d'],13 if day=='2026-12-24' else 16,
                   x['prior_vix'],extra=x.get('extra',()))
            if minute_get is not None:
                from .spx_minutes import price_fills
                price_fills(day,session['ranges'],curve,minute_get)


def opening_smile(prior,spot,vix1d,hour,prior_vix,rate=.0434,yield_=.015):
    """Keep the actual same-expiry ATM / index basis at standardized moneyness.

    At the prior session's end VIX1D has rolled into today's expiry. The
    close and open share the same remaining business minutes. Use only the
    index return as a proxy for the overnight change in total deviation.
    Calendar time still enters forward carry and discounting.
    """
    if not all(isfinite(x) and x>0 for x in (spot,vix1d,prior_vix)) or hour not in (13,16):
        raise ValueError('Invalid opening inputs')
    minutes=(hour-9.5)*60
    years=minutes/(365*1440)
    f=spot*exp((rate-yield_)*years)
    scale=vix1d/prior_vix
    a,b,c=prior.coef
    updated=Smile(f,exp(-rate*years),(scale*a,b,c/scale),
                  f*(prior.lo/prior.forward)**scale,f*(prior.hi/prior.forward)**scale)
    # Avoid floating-point extrapolation at endpoints.
    tails=np.array([updated.tail(k) for k in np.linspace(updated.lo,updated.hi,601)])
    if not np.all((tails>=0)&(tails<=1)) or (np.diff(tails)>1e-10).any():
        raise ValueError('Invalid opening smile')
    return updated
