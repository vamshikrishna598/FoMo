"""Compare NIFTY last prints with last-print peers and range trades with prior books."""
from datetime import date, datetime, time
from math import isfinite
import json
from zoneinfo import ZoneInfo

from .pairs import record, replicated_range, index_pair
from .daily import card

NY = ZoneInfo('America/New_York')
KAL = 'https://external-api-read.kalshi.com/trade-api/v2'


def print_checks(k, days, rate, chain, url):
    # The close-only desk uses a separate fit. Do not substitute closes for missing trades.
    peers = {}
    for strike, sides in chain.items():
        if strike == k or not {'CE','PE'} <= sides.keys():
            continue
        try:
            values = tuple(float(sides[side]['LastPric']) for side in ('CE','PE'))
            if all(v>0 and isfinite(v) for v in values) and all(
                    int(sides[side]['TtlTradgVol'])>0 for side in ('CE','PE')):
                peers[strike] = values
        except (TypeError,KeyError,ValueError):
            continue
    left = max((s for s in peers if s<k),default=None)
    right = min((s for s in peers if s>k),default=None)
    if left is None or right is None or max(k-left,right-k)>.03*k:
        return []
    checks = index_pair(k, days, rate, peers, chain, url)
    for row in checks:
        row['peerStrikes']=[left,right]
    return checks


def minute_books(payload,ticker):
    if payload.get('ticker')!=ticker:
        raise ValueError('Unexpected market')
    result={}
    for candle in payload['candlesticks']:
        try:
            stamp=int(candle['end_period_ts'])
            bid,ask=(float(candle[s]['close_dollars']) for s in ('yes_bid','yes_ask'))
        except (TypeError,KeyError,ValueError):
            continue
        if stamp in result:
            raise ValueError('Duplicate candle')
        if 0<bid<=ask<1:
            result[stamp]=(bid,ask)
    return result


def score_trades(ticker, trades, start, lower, upper, target=None, *, forecasts=None):
    """One fixed 30-minute window. Use only books completed before each fill."""
    total=matched=inside=0
    estimate=max_age=0.
    amount=value=actual=bid=ask=0.
    observed=0
    target_bid=target_ask=0.
    seen=set()
    for trade in trades:
        if trade['ticker']!=ticker:
            raise ValueError('Wrong range')
        t=datetime.fromisoformat(trade['created_time'])
        if t.tzinfo is None:
            raise ValueError('No time zone')
        ts=t.timestamp()
        if not start<=ts<start+1800 or trade['trade_id'] in seen:
            continue
        seen.add(trade['trade_id'])
        total+=1
        stamp=int(ts//60)*60
        if stamp not in lower or stamp not in upper:
            continue
        try:
            model,lo,hi=replicated_range(lower[stamp],upper[stamp])
        except ValueError:
            continue
        px=float(trade['yes_price_dollars'])
        units=float(trade['count_fp'])
        if not (0<px<1 and isfinite(units) and units>0):
            continue
        if forecasts is not None:
            # All three columns must share the exact same fills and weights.
            eligible=[q for q in forecasts if q['last']<ts and ts-q['first']<=60]
            if not eligible:
                continue
            q=max(eligible,key=lambda x:x['last'])
            estimate+=units*q['model']
            max_age=max(max_age,ts-q['first'])
        amount+=units
        matched+=1
        inside+=int(lo-1e-10<=px<=hi+1e-10)
        if target and stamp in target:
            observed+=1
            target_bid+=units*target[stamp][0]
            target_ask+=units*target[stamp][1]
        value+=units*model
        actual+=units*px
        bid+=units*lo
        ask+=units*hi
    stats=dict(total=total,matched=matched,inside=inside)
    if matched:
        stats.update(price=value/amount,market=actual/amount,low=bid/amount,high=ask/amount)
        if observed==matched:
            stats.update(bid=target_bid/amount,ask=target_ask/amount)
        stats['observed']=observed
        if forecasts is not None:
            stats.update(smile=estimate/amount,maxAge=round(max_age,3))
    return stats


def opening_ranges(day,get,anchor,*,hour=None,forecasts=None):
    """Two adjacent $25 intervals. Anchor is fixed before observing range prices."""
    session=date.fromisoformat(day)
    if hour is None:
        import exchange_calendars as xc
        hour=xc.get_calendar('XNYS').session_close(day).tz_convert(NY).hour
    start=int(datetime.combine(session,time(9,30),tzinfo=NY).timestamp())
    event=session.strftime('%y%b%d').upper()+f'H{hour:02d}00'
    books={}
    for strike in (anchor-25,anchor,anchor+25):
        ticker=f'KXINXU-{event}-T{strike-1}.9999'
        url=(f'{KAL}/series/KXINXU/markets/{ticker}/candlesticks?'
             f'start_ts={start-1800}&end_ts={start+1800}&period_interval=1')
        books[strike]=(minute_books(json.loads(get(url)),ticker),url)
    reports=[]
    for low in (anchor-25,anchor):
        ticker=f'KXINX-{event}-B{low+12}'
        url=f'{KAL}/markets/trades?ticker={ticker}&limit=1000'
        if forecasts is not None:
            url+=f'&min_ts={start}&max_ts={start+1800}'
        payload=json.loads(get(url))
        if payload.get('cursor'):
            raise ValueError('Incomplete trade sample')
        quote_url=(f'{KAL}/series/KXINX/markets/{ticker}/candlesticks?'
                   f'start_ts={start-1800}&end_ts={start+1800}&period_interval=1')
        try:
            target=minute_books(json.loads(get(quote_url)),ticker)
        except (KeyError,ValueError,OSError):
            target={}
        info=score_trades(ticker,payload['trades'],start,books[low][0],books[low+25][0],target,
                          forecasts=None if forecasts is None else forecasts[low])
        info['bookSource']=quote_url
        info.update(ticker=ticker,source=url,legs=[books[low][1],books[low+25][1]])
        reports.append(info)
    return reports


def range_rows(reports):
    checks=[]
    for r in reports:
        if not r['matched']:
            continue
        row=record(r['ticker'],r['price'],r['market'],'Replication',r['source'])
        row.update({k:r[k] for k in ('total','matched','inside','low','high','legs')})
        row['measure']='VWAP'
        if 'bid' in r:
            row.update(bid=r['bid'],ask=r['ask'],timing='Weighted minutes',bookSource=r['bookSource'])
        else:
            row['timing']='Partial book'
        if 'smile' in r:
            row.update({key:r[key] for key in ('smile','smileDate','smileSource','openingSpot','openingVix')})
        checks.append(row)
    return checks


RANGE_NOTE=('USD per $1 range. Each trade from 09:30 to 10:00 ET uses two independent '
            'threshold books from the last completed minute. Both averages use matched '
            'trade sizes. The synthetic interval excludes fees and is not the target book.')


def daily_ranges(day,get,previous_close):
    reports=opening_ranges(day,get,25*round(previous_close/25))
    from .spx_smile import enrich, OPEN_URL, VOL_URL
    enrich(reports,day,previous_close,get)
    checks=range_rows(reports)
    if not checks:
        return {}
    row=checks[0]
    sources={'Range trades':row['url'],'Lower threshold':row['legs'][0],'Upper threshold':row['legs'][1]}
    if 'smile' in row:
        sources.update({'SPXW near-ATM call':row['smileSource'],'SPX open':OPEN_URL,'VIX1D open':VOL_URL})
    result=card(day,'digital','SPX range replication',row['name'],row['price'],
                [f"Prior SPX close {previous_close:.2f}",f"{row['matched']} of {row['total']} prints matched"],
                RANGE_NOTE,'USD per $1',sources,row['market'],'Trade VWAP','proxy',
                checks=checks,checkNote=RANGE_NOTE)
    return {'digital':result}
