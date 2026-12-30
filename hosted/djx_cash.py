"""Offline basket replay. All cash times are days from the observation.
No network calls or market target premiums enter calibration.
"""
from math import exp, sqrt
from datetime import timedelta
from zoneinfo import ZoneInfo
import numpy as np
from scipy.optimize import brentq

from .traded import DOW, require, dia_skew, simulate_djx


def align(at, observations, age=60):
    """Backward join by source timestamp. Bars must be labelled by end time.
    observations maps each feed key to a sequence of (aware datetime, value).
    Missing feeds must be passed as empty sequences. Never backfill a late quote.
    """
    require(at.utcoffset() is not None and 0<=age<=60)
    result={}
    for name,rows in observations.items():
        valid=[(dt,v) for dt,v in rows if dt.utcoffset() is not None
               and at-timedelta(seconds=age)<=dt<=at and v is not None]
        if valid:
            result[name]=max(valid,key=lambda r:r[0])
    return result


def prepaid(spot,rate,days,cash):
    value=spot-sum(amount*exp(-rate*t/365) for t,amount in cash if 0<t<=days)
    require(value>0)
    return value


def matched_replay(at,expiry,observations,prior,targets,schedule):
    """observations contains Dow and DIA completed bars and individual
    (expiry,strike,side) -> [(source_time,(bid,ask))] records.
    prior=(asof,stock_spots,rate,component_vols,correlation) must precede the
    trade. Retain prior component weights as an explicit proxy.
    """
    require(at.utcoffset() is not None)
    et=at.astimezone(ZoneInfo('America/New_York'))
    close=et.replace(hour=16,minute=0,second=0,microsecond=0)
    require(close-timedelta(minutes=390)<=et<=close and expiry>et.date())
    stamp,spots,rate,vols,corr=prior
    require(stamp.utcoffset() is not None and at-timedelta(days=5)<=stamp<=at)
    rows=align(at,observations)
    require('Dow' in rows and 'DIA' in rows,'No synchronized Dow and DIA levels')
    quotes=[]
    for key,(_,val) in rows.items():
        if isinstance(key,tuple) and key[0]==expiry:
            b,a=val
            if 0<b<=a:
                quotes.append((*key,b,a))
    require(quotes,'No synchronized DIA option quotes')
    level=rows['Dow'][1]/100
    scale=level*16.824818/sum(spots[n] for n in DOW)
    current={n:spots[n]*scale for n in DOW}
    current['DIA']=rows['DIA'][1]
    minutes=(close-et).total_seconds()/60
    return replay(et.date(),expiry,level,current,rate,None,{'DIA':quotes},targets,
                  schedule,[expiry],minutes,component_prior=(vols,corr))


def american(spot,k,side,r,v,days,cash,steps=250):
    """CRR on prepaid stock. Restore pending cash at early exercise nodes."""
    require(side in ('call','put') and days>0 and v>0)
    sign=1 if side=='call' else -1
    dt=days/(365*steps)
    u=exp(v*sqrt(dt))
    p=(exp(r*dt)-1/u)/(u-1/u)
    require(0<p<1)
    x=prepaid(spot,r,days,cash)
    grid=x*u**np.arange(-steps,steps+1)
    price=np.maximum(sign*(grid[::2]-k),0)
    times=np.arange(steps)*days/steps
    pending=sum((np.where(times<t,amount*np.exp(-r*(t-times)/365),0)
                 for t,amount in cash if 0<t<=days),np.zeros(steps))
    for i in range(steps-1,-1,-1):
        hold=exp(-r*dt)*(p*price[1:]+(1-p)*price[:-1])
        price=np.maximum(hold,sign*(grid[steps-i:steps+i+1:2]+pending[i]-k))
    return float(price[0])


def replay(day,expiry,level,spots,rate,returns,chains,targets,schedule,tenors,
           minutes_before_close=0, frozen=None, component_prior=None):
    """Use ex-date cash drops and 60 prior daily returns. An optional frozen
    calibration is a spot/time sensitivity only, never a synchronized result.
    """
    days=(expiry-day).days-6.5/24+minutes_before_close/1440
    require(days>0 and 0<=minutes_before_close<=390)
    def events(sym):
        return [((ex-day).days-6.5/24+minutes_before_close/1440,amt)
                for ex,amt in schedule.get(sym,[]) if ex>day]
    raw=np.array([spots[n] for n in DOW])
    divisor=raw.sum()/level
    require(abs(divisor/100-.16824818)<.00025 and (component_prior is not None or returns.shape==(30,60)))
    adjusted=np.array([prepaid(spots[n],rate,days,events(n)) for n in DOW])
    net=adjusted.sum()/divisor
    forward=net*exp(rate*days/365)
    if frozen is None:
        require(minutes_before_close==0 or component_prior is not None,'Missing prior calibration')
        def term(values):
            if expiry in values:
                return values[expiry]
            if len(values)==1:
                dt,vol=next(iter(values.items()))
                require(abs((dt-expiry).days)<=7)
                return vol
            lo,hi=sorted(values)
            require(lo<expiry<hi and (hi-lo).days<=14)
            w=(expiry-lo).days/(hi-lo).days
            return sqrt(((1-w)*(lo-day).days*values[lo]**2+
                         w*(hi-day).days*values[hi]**2)/(expiry-day).days)
        def component(n):
            levels={}
            for dt in sorted(set(row[0] for row in chains[n])):
                if abs((dt-expiry).days)>7:
                    continue
                vs=[]
                for side in ('call','put'):
                    rows=[row for row in chains[n] if row[0]==dt and row[2]==side and 0<row[3]<=row[4]]
                    if not rows:
                        break
                    _,k,_,b,a=min(rows,key=lambda row:abs(row[1]-spots[n]))
                    def error(v):
                        return american(spots[n],k,side,rate,v,(dt-day).days,events(n))-(a+b)/2
                    vs.append(brentq(error,.03,3))
                if len(vs)==2:
                    levels[dt]=float(np.mean(vs))
                    if dt==expiry:
                        return levels[dt]
            require(levels,'Missing stock IV')
            return term(levels)
        surfaces={}
        require(tenors==[expiry] or (len(tenors)==2 and tenors[0]<expiry<tenors[1]))
        for dt in tenors:
            t=(dt-day).days+minutes_before_close/1440
            etf=prepaid(spots['DIA'],rate,t,events('DIA'))*exp(rate*t/365)
            surfaces[dt]=dia_skew(day,dt,spots['DIA'],level,rate,0,chains['DIA'],targets,
                                  cash=events('DIA'),ratio=etf/forward,extra_days=minutes_before_close/1440)
        curve=[(term({dt:c[i][0] for dt,c in surfaces.items()}),
                any(c[i][1] for c in surfaces.values())) for i in range(len(targets))]
        if component_prior is None:
            vols=np.array([component(n) for n in DOW])
            corr=np.corrcoef(returns)
        else:
            vols,corr=component_prior
    else:
        vols,corr,curve=frozen
    prices=simulate_djx(net,rate,0,adjusted/adjusted.sum(),vols,corr,days,targets,curve)
    return prices,(vols,corr,curve),level-net
