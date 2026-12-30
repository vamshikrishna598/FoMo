"""Five-session delayed data sampler. No brokerage credentials or web server."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from math import isfinite
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
import gzip
import json
import os
import re
import subprocess
import time

NY = ZoneInfo('America/New_York')
DATES = ('2026-12-31','2027-01-04','2027-01-05','2027-01-06','2027-01-07')
TARGETS = {'DJX270115C00505000':505,'DJX270115P00500000':500}
SINA = 'https://stock.finance.sina.com.cn/usstock/api/json.php/US_MinlineNService.getMinline?symbol='
URLS = {'chain':'https://public.com/stocks/dia/options-chain?expiration=2027-01-15',
        'Dow':SINA+'.DJI&day=5','DIA':SINA+'DIA&day=5'}
for sym in TARGETS:
    URLS[sym]='https://optioncharts.io/async/option_contract_history?contract_symbol='+sym+'&period=1m'


def clock(day,hm):
    return int(datetime.fromisoformat(day+'T'+hm).replace(tzinfo=NY).timestamp())


def stamp(value):
    dt=datetime.fromisoformat(value.replace('Z','+00:00'))
    if dt.utcoffset() is None:
        raise ValueError('missing timezone')
    return dt.timestamp()


def parse(name,body,day,received):
    start,end=clock(day,'09:30'),min(received,clock(day,'16:00'))
    if name in TARGETS:
        row=json.JSONDecoder().raw_decode(body.split('var option_obj = ',1)[1])[0]
        if row['contract_symbol']!=name:
            raise ValueError('wrong contract')
        t=float(row['last_trade_timestamp'])
        price=float(row['last_price'])
        if start<=t<=end and 0<price<1000:
            yield (t,name,price)
    elif name=='chain':
        for side,kind in [('C','calls'),('P','puts')]:
            rows=json.JSONDecoder().raw_decode(body.split('"'+kind+'":',1)[1])[0]
            for row in rows:
                if not re.fullmatch('DIA270115'+side+r'\d{8}-OPTION',row['symbol']):
                    continue
                try:
                    k=float(row['strikePrice'])
                    bid,ask=row['sell'],row['buy']
                    bt,at=stamp(bid['timestamp']),stamp(ask['timestamp'])
                    b,a=float(bid['price']),float(ask['price'])
                    if (start<=min(bt,at)<=max(bt,at)<=end and
                            0<=b<=a<5000 and a>0 and int(row['symbol'][10:18])==round(k*1000)):
                        yield (max(bt,at),name,k,side,b,a,bt,at)
                except (KeyError,TypeError,ValueError):
                    continue
    else:
        for group in json.loads(body).split():
            if not group.startswith(day+','):
                continue
            for i,line in enumerate(group.split(';')):
                fields=line.split(',')[int(i==0):]
                if len(fields)<4 or not fields[0].endswith(':00'):
                    continue
                # The vendor labels a bar by its start. Never use a forming bar.
                t=clock(day,fields[0])+60
                price=float(fields[3])
                if start<t<=end and isfinite(price) and price>0:
                    yield (t,name,price)


def fetch(name,day):
    try:
        req=Request(URLS[name],headers={'User-Agent':'FoMo-research/1.0','Accept-Encoding':'gzip'})
        with urlopen(req,timeout=14) as res:
            data=res.read(5000000)
            if res.headers.get('Content-Encoding')=='gzip':
                data=gzip.decompress(data)
        received=time.time()
        rows=list(parse(name,data.decode(),day,received))
        return name,received,rows,'ok' if rows else 'no current observations'
    except Exception as exc:
        return name,time.time(),[],type(exc).__name__+str(getattr(exc,'code',''))


def match(trade,events):
    t,symbol,_=trade
    levels={}
    quotes={}
    for row in sorted(events):
        when,feed,*values=row
        if not t-60<=when<=t:
            continue
        if feed in ('DIA','Dow'):
            levels[feed]=row
        if feed=='chain':
            k,side,b,a,bt,at=values
            quotes[k,side]=row
    if len(levels)!=2:
        return 'missing level',[]
    points={k for k,side in quotes if all((k,s) in quotes and
            min(quotes[k,s][-2:])>=t-60 and quotes[k,s][4]>0 for s in 'CP')}
    # Only a coverage check. The pricing engine chooses precise dividend-adjusted strikes.
    x=TARGETS[symbol]*levels['DIA'][2]*100/levels['Dow'][2]
    lo=max((k for k in points if k<=x),default=None)
    hi=min((k for k in points if k>=x),default=None)
    if lo is None or hi is None or hi-lo>levels['DIA'][2]*.02:
        return 'missing bracket',list(levels.values())
    return 'time matched',list(levels.values())+[quotes[k,s] for k in sorted({lo,hi}) for s in 'CP']


def report(events):
    rows=[]
    for row in sorted(events):
        if row[1] in TARGETS:
            status,observations=match(row,events)
            rows.append(dict(trade=row,status=status,observations=observations))
    return rows


def seal(payload,path):
    temp=path.with_suffix('.tmp')
    subprocess.run(['openssl','cms','-encrypt','-aes-256-gcm','-binary','-outform','DER',
                    '-out',str(temp),str(Path(__file__).with_name('recipient.pem'))],
                   input=gzip.compress(json.dumps(payload,allow_nan=False).encode()),check=True)
    temp.replace(path)


def run():
    day=datetime.now(NY).date().isoformat()
    if day not in DATES:
        print('Outside the five study dates')
        return
    schedule=os.getenv('WINDOW','')
    early=schedule.startswith('17 14') or (not schedule and time.time()<clock(day,'12:30'))
    label='am' if early else 'pm'
    start=clock(day,'09:30' if early else '12:38')
    stop=clock(day,'13:22' if early else '16:43')
    if time.time()<start-1800 or time.time()>=stop:
        return
    time.sleep(max(0,start-time.time()))
    out=Path('sealed')
    out.mkdir(exist_ok=True)
    path=out/f'{day}-{label}.cms'
    events={}
    audit=[]
    counts=Counter()
    cycle=0
    with ThreadPoolExecutor(5) as pool:
        while time.time()<stop:
            before=time.time()
            names=['chain']
            if cycle%2==0:
                names+=list(TARGETS)
            if cycle%4==0:
                names+=['Dow','DIA']
            for name,received,rows,status in pool.map(lambda n:fetch(n,day),names):
                audit.append([name,received,len(rows),status])
                counts[name,status]+=1
                for row in rows:
                    events.setdefault(row,received)
            if cycle%12==0:
                print('Feed checks',dict(counts),flush=True)
                seal(dict(day=day,audit=audit,records=list(events.items())),path)
            cycle+=1
            time.sleep(max(0,min(stop,before+52)-time.time()))
    matches=report(events)
    seal(dict(day=day,audit=audit,records=list(events.items()),matches=matches),path)
    for name in URLS:
        print(name,'unique observations',sum(row[1]==name for row in events))
    for sym in TARGETS:
        print(sym,'coverage',dict(Counter(r['status'] for r in matches if r['trade'][1]==sym)))
    if not all(any(r[1]==name for r in events) for name in ('chain','Dow','DIA')):
        raise SystemExit('Incomplete market coverage. Encrypted partial data retained.')


if __name__=='__main__':
    run()
