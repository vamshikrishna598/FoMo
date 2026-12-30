"""Compare NIFTY last prints with last-print peers and range trades with prior books."""
import json
import logging
from datetime import date, datetime, time
from math import isfinite
from urllib.parse import quote
from zoneinfo import ZoneInfo

from .daily import card
from .pairs import index_pair, record, replicated_range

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


def score_trades(ticker, trades, start, lower, upper, target=None, *, fills=None):
    """One fixed 30-minute window. Use only books completed before each fill."""
    total=matched=inside=0
    amount=value=actual=bid=ask=0.
    observed=0
    target_bid=target_ask=0.
    seen=set()
    for trade in trades:
        if trade['ticker']!=ticker:
            raise ValueError('Wrong range')
        # Python 3.10 needs an explicit UTC offset for Kalshi's Z suffix.
        stamp = trade['created_time']
        if stamp.endswith('Z'):
            stamp = stamp[:-1] + '+00:00'
        t = datetime.fromisoformat(stamp)
        if t.tzinfo is None:
            raise ValueError('No time zone')
        ts=t.timestamp()
        if not start<=ts<start+1800 or trade['trade_id'] in seen:
            continue
        seen.add(trade['trade_id'])
        total+=1
        stamp=int(ts//60)*60
        px=float(trade['yes_price_dollars'])
        units=float(trade['count_fp'])
        if not (0<px<1 and isfinite(units) and units>0):
            continue
        try:
            model,lo,hi=replicated_range(lower[stamp],upper[stamp])
        except (ValueError,KeyError):
            if fills is not None:
                fills.append((ts,units,px,False))
            continue
        if fills is not None:
            fills.append((ts,units,px,True))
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
    return stats


def trades_in_window(get,url):
    result=[]
    cursor=''
    for _ in range(20):
        payload=json.loads(get(url+('&cursor='+quote(cursor,safe='') if cursor else '')))
        result.extend(payload['trades'])
        cursor=payload.get('cursor')
        if not cursor:
            return result
    raise ValueError('Incomplete trade sample')


def opening_ranges(day,get,anchor,*,hour=None,partial=False,collect=False):
    session=date.fromisoformat(day)
    if hour is None:
        import exchange_calendars as xc
        hour=xc.get_calendar('XNYS').session_close(day).tz_convert(NY).hour
    start=int(datetime.combine(session,time(9,30),tzinfo=NY).timestamp())
    event=session.strftime('%y%b%d').upper()+f'H{hour:02d}00'

    def book(series,ticker):
        url=(f'{KAL}/series/{series}/markets/{ticker}/candlesticks?'
             f'start_ts={start-1800}&end_ts={start+1800}&period_interval=1')
        try:
            return minute_books(json.loads(get(url)),ticker),url
        except (TypeError,KeyError,ValueError,OSError,AttributeError):
            if not partial and series=='KXINXU':
                raise
            return {},url

    books={k:book('KXINXU',f'KXINXU-{event}-T{k-1}.9999')
           for k in (anchor-25,anchor,anchor+25)}
    reports=[]
    for low in (anchor-25,anchor):
        ticker=f'KXINX-{event}-B{low+12}'
        url=f'{KAL}/markets/trades?ticker={ticker}&limit=1000&min_ts={start}&max_ts={start+1800}'
        target,quote_url=book('KXINX',ticker)
        try:
            trades=trades_in_window(get,url)
            fills=[] if collect else None
            info=score_trades(ticker,trades,start,books[low][0],books[low+25][0],target,fills=fills)
            if collect:
                info['_fills']=fills
                info['_target']=target
        except (TypeError,KeyError,ValueError,OSError,AttributeError) as exc:
            if not partial:
                raise
            logging.warning('Range trades unavailable for %s (%s)',ticker,type(exc).__name__)
            info=dict(total=None,matched=0,inside=0)
        # Diagnostic only. Keep the closing quotes of the minute ending
        # at 09:30 ET separate from the fill-weighted replication.
        try:
            info['openReplication']=replicated_range(books[low][0][start],books[low+25][0][start])[0]
        except (KeyError,ValueError):
            pass
        info.update(bookSource=quote_url,ticker=ticker,source=url,legs=[books[low][1],books[low+25][1]])
        reports.append(info)
    return reports


SMILE_FIELDS=('smile','smileDate','smileSource','openingSpot','openingVix','priorVix','smileCount')


def range_rows(reports):
    checks=[]
    for r in reports:
        if not r['matched']:
            continue
        row=record(r['ticker'],r['price'],r['market'],'Replication',r['source'])
        row.update({k:r[k] for k in ('total','matched','inside','low','high','legs')})
        row['measure']='VWAP'
        if 'bid' in r:
            row.update(
                bid=r["bid"], ask=r["ask"], timing="Weighted minutes", bookSource=r["bookSource"]
            )
        else:
            row['timing']='Partial book'
        if 'smile' in r:
            row.update({key:r[key] for key in SMILE_FIELDS})
        checks.append(row)
    return checks


RANGE_NOTE=('USD per $1 range. Each trade from 09:30 to 10:00 ET uses two independent '
            'threshold books from the last completed minute. Both averages use matched '
            'trade sizes. The synthetic interval excludes fees and is not the target book.')


def daily_ranges(day,get):
    from .spx_minutes import price_fills
    from .spx_smile import enrich
    reports=opening_ranges(day,get,7400,partial=True,collect=True)
    curve=enrich(reports,day,get)
    price_fills(day,reports,curve,get)
    rows=[]
    for low,r in zip((7375,7400),reports,strict=True):
        n,total=r['matched'],r['total']
        if n:
            row=range_rows([r])[0]
        else:
            row=dict(name=r['ticker'],url=r['source'],price=None,market=None,
                     matched=0,total=total,quality='Replication')
            row['issue']=('Trades unavailable' if total is None else
                          'No trades in window' if total==0 else 'No valid threshold pair')
            if 'smile' in r:
                row.update({k:r[k] for k in SMILE_FIELDS})
        if 'fillReplay' in r:
            row['fillReplay']=r['fillReplay']
        row['openReplication']=r.get('openReplication')
        row.update(opening=True,interval=f'[{low:,}, {low+25:,})',observed=r.get('observed',0))
        if 'smileIssue' in r:
            row['smileIssue']=r['smileIssue']
        rows.append(row)
    return {'digital':opening_card(day,rows)}


def opening_card(day,rows):
    from .spx_smile import OPEN_URL, VOL_URL
    first=next((r for r in rows if r['matched'] and 'smile' in r),
               next((r for r in rows if r['matched']),None))
    from .spx_minutes import FIVE_MINUTE, SOURCE

    sources = {
        "SPX five-minute history": FIVE_MINUTE,
        "Sina SPX minutes": SOURCE,
        "SPX history": OPEN_URL,
        "VIX1D open": VOL_URL,
    }
    inputs=['Fixed $25 ranges · same-day close · 09:30–10:00 ET trades',
            'Prior SPXW smile · re-centred at the opening forward',
            'Assumed rate 4.34% · yield 1.50%']
    forecast=next((r for r in rows if 'smile' in r),None)
    if forecast:
        inputs.append(
            (
                f"{forecast['smileCount']} SPXW marks on {forecast['smileDate']} "
                f"· SPX {forecast['openingSpot']:.2f} · VIX1D "
                f"{forecast['priorVix']:.2f}% close to "
                f"{forecast['openingVix']:.2f}% open"
            )
        )
        sources['SPXW near-ATM call']=forecast['smileSource']
    note = (
        "The prior SPXW smile moves with the VIX1D open divided by its prior close. "
        "Trade-time prices update SPX and time remaining for each fill. "
        "The annualized smile stays fixed."
    )
    fields=dict(opening=True,checks=rows,checkNote=RANGE_NOTE)
    if first is None:
        return dict(kind='digital',date=day,name='No matched Kalshi trades',code='SPX ranges',
                    basis='unavailable',label='Trade VWAP',unit='USD per $1',price=None,
                    market=None,skip=True,inputs=inputs,sources=sources,scenarios={},note=note,**fields)
    sources['Range trades']=first['url']
    model='smile' in first
    return card(day,'digital','SPX opening estimate' if model else 'Kalshi replication',
                first['interval']+' · '+first['name'],first.get('smile',first['price']),
                inputs,note,'USD per $1',sources,first['market'],'Trade VWAP','proxy',**fields)


def retain_opening(old,new):
    """Retry individual feeds without losing same-session matches or a verified fit."""
    if not old.get('opening') or old['date']!=new['date']:
        return new
    if not new.get('opening'):
        return old
    previous={r['name']:r for r in old['checks']}
    rows=[]
    for now in new['checks']:
        prior=previous.get(now['name'],now)
        def coverage(r):
            return r['matched'],r['observed'],r['total'] is not None
        def preference(r):
            return (
                *coverage(r),
                r.get("fillReplay", {}).get("count", 0),
                "dynamics" in r.get("fillReplay", {}),
            )

        row=dict(max((now,prior),key=preference))
        if row.get('openReplication') is None:
            row["openReplication"] = (
                prior.get("openReplication")
                if now.get("openReplication") is None
                else now["openReplication"]
            )
        # A trade-time valuation must travel with its original set of fills and surface.
        forecast = (
            row if row.get("fillReplay", {}).get("count") else (now if "smile" in now else prior)
        )
        if (
            all(k in forecast for k in SMILE_FIELDS)
            and now.get("smileIssue") != "Outside fitted strikes"
        ):
            row.update({k:forecast[k] for k in SMILE_FIELDS})
            row.pop('smileIssue',None)
        else:
            for key in SMILE_FIELDS:
                row.pop(key,None)
            row.pop('fillReplay',None)
            row['smileIssue']=now['smileIssue']
        rows.append(row)
    return opening_card(new['date'],rows)
