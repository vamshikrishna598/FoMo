"""Optional public end-of-day files. Only run in the publisher."""
import csv
import json
import io
import logging
import re
from datetime import date, datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from math import exp
from zipfile import ZipFile
import requests
from scipy.optimize import brentq
from derivpricing.instruments.equity import AsianOption, BarrierOption, EuropeanOption, DigitalOption
from .calibration import smile
from .matched import print_checks, daily_ranges
from .pairs import hongkong_pairs, sg_checks, spy_checks
from .daily import card, strip

NSE='https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{}_F_0000.csv.zip'
HK='https://www.hkex.com.hk/eng/stat/smstat/dayquot/d{}e.htm'
INDEX='https://cdn.cboe.com/api/global/us_indices/daily_prices/{}_History.csv'
SPX='https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500'
KAL='https://external-api-read.kalshi.com/trade-api/v2'


def fetch(url):
    res=requests.get(url,timeout=(8,35))
    res.raise_for_status()
    return res.content


def nifty(day,get,*,strike=None,expiry=None):
    asof=date.fromisoformat(day)
    url=NSE.format(asof.strftime('%Y%m%d'))
    with ZipFile(io.BytesIO(get(url))) as z:
        files=[f for f in z.infolist() if f.filename.lower().endswith('.csv')]
        if len(files)!=1 or files[0].file_size>100_000_000:raise ValueError('Unexpected archive')
        raw=z.read(files[0]).decode('utf-8-sig')
    chains={}
    for row in csv.DictReader(io.StringIO(raw)):
        if row['TckrSymb']!='NIFTY' or row['FinInstrmTp']!='IDO':continue
        if row['TradDt']!=day or row['BizDt']!=day:raise ValueError('Wrong trade date')
        d=(date.fromisoformat(row['FininstrmActlXpryDt'])-asof).days
        if expiry and row['FininstrmActlXpryDt']!=expiry:continue
        if not 10<=d<=55 or int(row['TtlTradgVol'])<=0 or float(row['ClsPric'])<=0:continue
        k=float(row['StrkPric'])
        chains.setdefault(d,{}).setdefault(k,{})[row['OptnTp']]=row
    for d in sorted(chains,key=lambda x:abs(x-30)):
        pairs={k:(float(x['CE']['ClsPric']),float(x['PE']['ClsPric'])) for k,x in chains[d].items()
               if 'CE' in x and 'PE' in x}
        if len(pairs)<5:continue
        spot=float(chains[d][min(pairs)]['CE']['UndrlygPric'])
        if spot<=0:continue
        k=strike if strike is not None else min(sorted(pairs),key=lambda x:abs(x-spot))
        if k not in pairs:continue
        rate=.06
        f,v,legs=smile(k,d,rate,[(s,*marks) for s,marks in pairs.items() if s!=k])
        if max(abs(s/k-1) for s in legs)>.03:continue
        inputs=[f'NIFTY 50 · spot {spot:.2f} · {d} days · assumed INR rate 6%',
                f'Peer parity forward {f:.2f} · interpolated IV {v:.3%}']
        inputs.extend(f'{s:g} call / put closes {pairs[s][0]:.2f} / {pairs[s][1]:.2f}' for s in legs)
        opt=EuropeanOption(k,d,'call')
        p=opt.price_bsm(f,rate,v,q=rate)
        target=chains[d][k]['CE']
        return {'european':card(day,'european',f'NIFTY 50 · {k:g} call',target['FinInstrmNm'],p,inputs,
            'European index option. Both target sides are withheld. Forward and log-strike volatility use the two nearest eligible strikes at the same expiry.',
            'Index points',{'NSE daily file':url},pairs[k][0],'Exchange close','direct',
            checks=print_checks(k,d,rate,chains[d],url),
            checkNote='NIFTY index points. For trade checks both peer sides use last prices, excluding the entire target strike. NSE does not give synchronized trade times. The close check above uses official closes.')}
    raise ValueError('No liquid NIFTY expiry')


def hk_quotes(raw,day):
    body=raw.decode('latin1')
    stamp=date.fromisoformat(day).strftime('%d %b %Y').upper()
    if not re.search(r'DATE:\s*'+stamp,body[:2500]):raise ValueError('Wrong HK session')
    section=body.split('PRV.CLO./',1)[1].split('SALES RECORDS',1)[0]
    def quote(code,name):
        match=re.search(r'^[ *]*'+code+r' +'+re.escape(name)+r' +HKD +([^\r\n]+)\r?\n +([^\r\n]+)',section,re.M)
        if not match:raise ValueError('Missing HK contract')
        top,bottom=[line.split() for line in match.groups()]
        close=float(bottom[0])
        if close<=0 or int(top[3].replace(',',''))<=0:raise ValueError('Inactive HK contract')
        return close
    return quote


def hongkong(day,get):
    asof=date.fromisoformat(day)
    if not date(2026,12,28)<=asof<date(2027,8,27):return {}
    url=HK.format(asof.strftime('%y%m%d'))
    raw=get(url)
    quote=hk_quotes(raw,day)
    out={}
    if asof<date(2027,6,25):
        try:
            spot=quote('700','TENCENT')
            peer=quote('13134','BPTENCT@EC2707A')
            mark=quote('13020','CITENCT@EC2707B')
            def offset(x):return (date.fromisoformat('2027-'+x)-asof).days
            def option(k,end,fixings):
                return AsianOption(k,offset(end),'call',fixing_days=tuple(map(offset,fixings.split())))
            a=option(450,'07-05','06-25 06-28 06-29 06-30 07-02')
            b=option(465,'07-30','07-23 07-26 07-27 07-28 07-29')
            def pv(trade,z):return trade.price(spot,.0384857,z,.01614,paths=30000,seed=42)/500
            v=brentq(lambda z:pv(a,z)-peer,.03,1.5)
            out['asian']=card(day,'asian','Tencent · HK$465 average call','HK 13020',pv(b,v),
                [f'Tencent HKD {spot:.2f} · 500 warrants per share · five closing fixings',
                 f'Peer HK 13134 · close {peer:.4f} · IV {v:.2%} · strike 450 · Jul 5 expiry',
                 'Fixed rate 3.84857% and yield 1.614% assumptions · 30,000 paths'],
                'July 30, 2027 expiry. One different warrant supplies flat volatility. Issuer effects, settlement lag and smile are omitted. Comparison stops before the first peer fixing.',
                'HKD per warrant',{'HKEX close':url,'Target terms':'https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0529/2026052901153.pdf#page=2',
                'Peer terms':'https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0601/2026060102435.pdf#page=2'},mark,'Exchange close','direct')
        except (IndexError,ValueError,ArithmeticError) as e:logging.warning('Tencent unavailable: %s',e)
    try:
        spot=quote('992','LENOVO GROUP')
        mark=quote('56804','SG#LENOVRC2708F')
        if spot>16:
            t=(date(2027,8,27)-asof).days
            p=BarrierOption(15.4,t,'call',16,'down_out').price_analytic(spot,.0384857,.45,q=.02)/100
            out['barrier']=card(day,'barrier','Lenovo · bull CBBC','HK 56804',p,
                [f'Lenovo HKD {spot:.2f} · strike 15.40 · knock-out 16 · 100 units per share',
                 'Illustrative fixed volatility 45%, rate 3.84857%, yield 2% · Aug 27, 2027 last trading day'],
                'Related certificate only. A residual payment is possible. The model assumes zero rebate. Gap withheld.',
                'HKD per unit',{'HKEX close':url,'Terms':'https://hk.warrants.com/tc/cbbc/indicator/code/56804'},mark,'Related close','related')
            out['barrier']['skip']=True
    except (IndexError,ValueError,ArithmeticError) as e:logging.warning('Lenovo unavailable: %s',e)
    out.update(hongkong_pairs(day, raw, quote, url))
    if 'barrier' in out:
        try:
            out['barrier']['checks']=sg_checks(day,raw.decode('latin1'),quote,url)
            out['barrier']['checkNote']='SG Lenovo CBBC quotes. Net funding per share inferred from 58007 and 55246 and interpolated to October. These are certificate estimates, separate from the zero-rebate option.'
        except (ValueError,ArithmeticError):
            logging.info('No usable SG peer pair')
    return out


def close(raw,day):
    for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        if row['DATE']==date.fromisoformat(day).strftime('%m/%d/%Y') and float(row['CLOSE'])>0:
            return float(row['CLOSE'])
    raise ValueError('Index unavailable for snapshot date')


def binary(day,get,rate):
    from .snapshot_math import NY
    import exchange_calendars as xc
    calendar=xc.get_calendar('XNYS')
    try:
        from .intraday import comparison
        return {'digital':comparison(day,get,calendar.session_close(day).tz_convert(NY).hour)}
    except Exception as exc:
        logging.info('No verified intraday comparison (%s)',type(exc).__name__)
    history=list(csv.DictReader(io.StringIO(get(SPX).decode('utf-8-sig'))))
    previous=str(calendar.previous_session(day).date())
    def level(session):
        return next(float(x['SP500']) for x in history if x.get('observation_date',x.get('DATE'))==session)
    try:
        matched=daily_ranges(day,get,level(previous))
        if matched:return matched
    except Exception as exc:
        logging.warning('Range replay unavailable: %s',type(exc).__name__)
    end=calendar.session_close(day)
    expiry=calendar.next_session(day)
    if calendar.session_close(expiry).tz_convert(NY).hour!=16:return {}
    stamp=int(end.timestamp())
    spot=level(day)
    vol=close(get(INDEX.format('VIX9D')),day)/100
    event='KXINX-'+expiry.strftime('%y%b%d').upper()+'H1600'
    listing=json.loads(get(KAL+'/markets?event_ticker='+event))
    for x in listing['markets']:
        if x.get('event_ticker')!=event or not x['ticker'].startswith(event+'-B'):continue
        l,h=float(x['floor_strike']),float(x['cap_strike'])
        if not l<=spot<=h or not 0<h-l<=100:continue
        if int(datetime.fromisoformat(x['close_time'].replace('Z','+00:00')).timestamp())!=int(calendar.session_close(expiry).timestamp()):continue
        ticker=x['ticker']
        if not re.fullmatch('[A-Z0-9.-]+',ticker):continue
        url=f'{KAL}/series/KXINX/markets/{ticker}/candlesticks?start_ts={stamp-120}&end_ts={stamp}&period_interval=1'
        payload=json.loads(get(url))
        if payload.get('ticker')!=ticker:continue
        for candle in payload['candlesticks']:
            if candle['end_period_ts']!=stamp:continue
            bid,ask=[float(candle[k]['close_dollars']) for k in ('yes_bid','yes_ask')]
            if not 0<bid<=ask<1:continue
            d=(int(calendar.session_close(expiry).timestamp())-stamp)/86400
            def leg(k):return DigitalOption(k,d,'call','cash',1).price_bsm(spot,rate,vol,q=.015)
            return {'digital':card(day,'digital','SPX range binary',ticker,leg(l)-leg(round(h+.0001,4)),
                [f'SPX {spot:.2f} · range {l:g} to {h:.4f} · {expiry.date()} close',
                 f'VIX9D {vol:.2%} · rate {rate:.2%} · assumed yield 1.5%'],
                'YES midpoint for the closing minute. End-of-day volatility is a proxy for the next session.',
                'USD per $1',{'Kalshi minute':url,'SPX':SPX,'VIX9D':INDEX.format('VIX9D')},(bid+ask)/2,'Closing mid','direct',bid=bid,ask=ask)}
    return {}


def enrich(rows,day,books,get=fetch):
    spy=books['SPY']
    jobs={'SPY trades':lambda:spy_checks(spy,get),'NSE':lambda:nifty(day,get),'HKEX':lambda:hongkong(day,get),
          'Kalshi':lambda:binary(day,get,float(spy['rates'].get('30',spy['rates'].get(30)))),
          'VIX':lambda:{'variance':strip(spy,close(get(INDEX.format('VIX')),day))}}
    with ThreadPoolExecutor(4) as pool:
        tasks={pool.submit(job):name for name,job in jobs.items()}
        for task in as_completed(tasks):
            try:
                result=task.result()
                if tasks[task]=='SPY trades':
                    if result:
                        rows['american']['checks']=result
                        rows['american']['checkNote']='USD per share. Adjacent American put and call premiums only. Last prices may predate closing inputs.'
                    continue
                rows.update(result)
                print(tasks[task],','.join(result) or 'no matched quote')
            except Exception as e:
                logging.warning('%s unavailable (%s). Retaining same-date fallback.',tasks[task],type(e).__name__)
