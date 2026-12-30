"""Delayed SPXW and Kalshi replay. Only derived daily aggregates leave the runner."""
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from math import isfinite
from pathlib import Path

import requests

from .matched import NY, opening_ranges
from .spx_smile import WINGS, fit

ANCHOR = 7400
LOWS = (ANCHOR-25, ANCHOR)
CHAIN = 'https://sandbox.tradier.com/v1/markets/options/chains'
DOC = 'https://docs.tradier.com/brokerage-api/markets/get-options-chains'
DELAY = 900


def get_chain(day, token):
    res = requests.get(CHAIN, params={'symbol':'SPX','expiration':day,'greeks':'false'},
                       headers={'Authorization':'Bearer '+token,'Accept':'application/json'},
                       timeout=(4,10), allow_redirects=False)
    res.raise_for_status()
    return res.json()['options']['option']


def sample(rows, start, close, received):
    """Select near-forward SPXW mids using only same-expiry, timestamped quotes."""
    prefix = datetime.fromtimestamp(start,NY).strftime('SPXW%y%m%d')
    quotes = {}
    for row in rows:
        try:
            side = {'call':'c','put':'p'}[row['option_type']]
            k = int(row['strike'])
            if row['symbol'] != f'{prefix}{side.upper()}{k*1000:08d}':
                continue
            b,a = float(row['bid']),float(row['ask'])
            t,u = float(row['bid_date'])/1000,float(row['ask_date'])/1000
            if not (0<b<=a and isfinite(a) and a-b<=max(.15,.25*b)):
                continue
            if not all(max(start,received-DELAY-60)<=x<=min(received-DELAY+5,start+1800)
                       for x in (t,u)):
                continue
        except (KeyError,ValueError,TypeError,OverflowError):
            continue
        if (side,k) in quotes:
            raise ValueError('Duplicate contract')
        quotes[side,k] = ((a+b)/2,min(t,u),max(t,u))
    candidates = [k for side,k in quotes if side=='c' and ('p',k) in quotes
                  and abs(k-ANCHOR)<=50]
    center = min(candidates,key=lambda k:abs(quotes['c',k][0]-quotes['p',k][0]))
    strip = [quotes[s,center+d] for s,d in WINGS]
    first,last = min(q[1] for q in strip),max(q[2] for q in strip)
    if last-first>30:
        raise ValueError('Asynchronous option legs')
    smile = fit(center,[q[0] for q in strip],(close-last)/86400)
    return {k:dict(first=first,last=last,model=smile.price(k,k+25)) for k in LOWS}


def capture(start, close, token, fetch=get_chain, clock=time.time, wait=time.sleep):
    day = datetime.fromtimestamp(start,NY).date().isoformat()
    forecasts = {k:[] for k in LOWS}
    for due in range(start+DELAY+15,start+DELAY+1800,30):
        if clock()>due+10:
            continue
        wait(max(0,due-clock()))
        try:
            rows = fetch(day,token)
            prices = sample(rows,start,close,clock())
        except (requests.RequestException,ValueError,TypeError,KeyError,ArithmeticError) as exc:
            logging.warning('SPXW sample rejected (%s)',type(exc).__name__)
            continue
        for k in LOWS:
            forecasts[k].append(prices[k])
    return forecasts


def kalshi(url):
    for attempt in range(3):
        try:
            response = requests.get(url,timeout=(4,10))
            response.raise_for_status()
            return response.content
        except requests.RequestException:
            if attempt==2:
                raise
            time.sleep(2**attempt)


def run():
    import exchange_calendars as xc
    day = datetime.now(NY).date().isoformat()
    cal = xc.get_calendar('XNYS')
    if not cal.is_session(day):
        return
    start,close = int(cal.session_open(day).timestamp()),int(cal.session_close(day).timestamp())
    hour = datetime.fromtimestamp(close,NY).hour
    if not start-2700<=time.time()<start+DELAY+1800:
        raise RuntimeError('Outside capture window')
    token = os.environ.get('TRADIER_SANDBOX_TOKEN')
    if not token:
        raise RuntimeError('Configure TRADIER_SANDBOX_TOKEN in GitHub Actions')
    # Kalshi has historical minute books. Fetch the completed window while
    # Tradier is still delivering the delayed second half of that same window.
    cache = {}
    def read(url):
        if url not in cache:
            cache[url] = kalshi(url)
        return cache[url]
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(capture,start,close,token)
        time.sleep(max(0,start+1860-time.time()))
        try:
            opening_ranges(day,read,ANCHOR,hour=hour,forecasts={k:[] for k in LOWS})
        except (requests.RequestException,ValueError,KeyError,TypeError):
            logging.warning('Retrying incomplete Kalshi window')
            cache.clear()
        forecasts = future.result()
    reports = opening_ranges(day,read,ANCHOR,hour=hour,forecasts=forecasts)
    count = len(forecasts[ANCHOR])
    result = dict(day=day,samples=count,ranges=reports)
    print(day,count,'accepted SPXW samples',[(r['ticker'],r['matched'],r['total']) for r in reports])
    if not count:
        raise RuntimeError('No valid SPXW samples. Check sandbox access, timestamps and strike coverage.')
    Path('binary.json').write_text(json.dumps(result,allow_nan=False)+'\n')


def comparison(day,get,hour):
    """Read only the requested session. Rebuild source URLs from verified IDs."""
    from .daily import card
    from .feed import repository
    from .matched import KAL
    source = f'https://raw.githubusercontent.com/{repository}/binary-data/{day}.json'
    data = json.loads(get(source))
    count = data['samples']
    if data['day']!=day or type(count)!=int or not 1<=count<=60:
        raise ValueError('Missing or mixed capture')
    event = date.fromisoformat(day).strftime('%y%b%d').upper()+f'H{hour:02d}00'
    checks,coverage = [],[]
    for k,r in zip(LOWS,data['ranges'],strict=True):
        ticker = f'KXINX-{event}-B{k+12}'
        n,total = r['matched'],r['total']
        if (r['ticker']!=ticker or type(n)!=int or type(total)!=int or
                not 0<=n<=total<=1000):
            raise ValueError('Invalid range or coverage')
        coverage.append(f'{k}–{k+25} · {n}/{total} trades matched')
        row = dict(name=ticker,url=f'{KAL}/markets/trades?ticker={ticker}&limit=1000',
                   quality='Replication',intraday=True,total=total,matched=n,
                   price=None,market=None,smile=None)
        if n:
            if not (0<r['market']<1 and 0<=r['smile']<=1 and
                    0<r['low']<=r['price']<=r['high']<=1 and 0<=r['maxAge']<=60
                    and 0<=r['inside']<=n):
                raise ValueError('Invalid synchronized prices')
            row.update({key:r[key] for key in ('smile','market','price','inside','maxAge')})
            row.update(smileSource=DOC,measure='VWAP',timing='Partial book')
            for key in ('bookSource','legs'):
                urls = [r[key]] if key=='bookSource' else r[key]
                if not all(x.startswith(KAL+'/series/') for x in urls):
                    raise ValueError('Invalid source')
                row[key] = r[key]
            if 'bid' in r and 0<r['bid']<=r['ask']<1:
                row.update(bid=r['bid'],ask=r['ask'],timing='Weighted minutes')
        checks.append(row)
    note = ('Intraday SPXW smile · 09:30–10:00 ET. Delayed replay by exchange time. '
            'Both estimates use identical trade weights and quotes up to 60 seconds old. '
            'Replication uses the preceding completed minute. '+ ' · '.join(coverage))
    first = next((x for x in checks if x['matched']),None)
    inputs = [f'{count}/60 accepted chain samples','Same-day SPXW · eight two-sided quotes per fit',
              'Forward from call–put parity · fixed 4.34% annual discount rate']
    sources = {'Daily comparison':source,'SPXW feed':DOC}
    if not first:
        return dict(kind='digital',date=day,name='No synchronized trades',code='SPX ranges',
                    basis='unavailable',label='Trade VWAP',unit='USD per $1',price=None,
                    market=None,skip=True,inputs=inputs,sources=sources,scenarios={},note=note,
                    intraday=True,checks=checks,checkNote=note)
    sources['Kalshi trades'] = first['url']
    return card(day,'digital','Intraday SPXW smile',first['name'],first['smile'],inputs,
                note,'USD per $1',sources,first['market'],'Trade VWAP','direct',
                intraday=True,checks=checks,checkNote=note)


if __name__=='__main__':
    run()
