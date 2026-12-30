"""Independent contract replays for the existing EOD publisher. No web-worker I/O."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from functools import lru_cache
from html import unescape
import json
import logging
from math import exp, isfinite, log1p, sqrt
from pathlib import Path
import re
from zoneinfo import ZoneInfo

import numpy as np
from scipy.optimize import brentq

from derivpricing.instruments.equity import AmericanOption, Autocallable, BasketOption
from .public_sources import fetch

BORSA = 'https://www.borsaitaliana.it/borsa/'
MILAN = BORSA+'azioni/contratti.html?isin=NL00150001Q9&mic=MTAA&lang=it'
TLX = BORSA+'cw-e-certificates/eurotlx/scheda/{}-ETLX.html?lang=it'
EUR = 'https://www.euribor-rates.eu/en/current-euribor-rates/4/euribor-rate-12-months/'
CX = 'https://chartexchange.com/symbol/opra-{}{:%Y%m%d}{}{}/historical/'
STOCK = 'https://stockanalysis.com/'
FRED = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=DJIA'
DIA = 'https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-dow-jones-industrial-average-etf-trust-dia'
OPTIONS = 'https://www.dolthub.com/repositories/post-no-preference/options'
DOW = 'GS CAT AMGN MSFT V TRV UNH SHW AAPL HD JPM AXP MCD GOOGL IBM AMZN JNJ HON CVX MMM PG BA CRM NVDA MRK DIS CSCO WMT KO NKE'.split()
NOTES = [('IT0005742439', .5, .0165), ('IT0005742488', .6, .02)]
DATES = [date(2027,i,d) for i,d in enumerate([21,18,18,15,20,17,15,19,16,21,18,16],1)]
ARCHIVE = Path(__file__).with_name('trade_examples.json')


def require(ok, message='Missing or inconsistent market data'):
    if not ok:
        raise ValueError(message)


def plain(raw):
    text = re.sub(r'<(script|style)\b.*?</\1>', '', raw.decode(), flags=re.I|re.S)
    return ' '.join(unescape(re.sub('<[^>]+>', ' ', text)).split())


def number(s):
    return float(s.replace('.', '').replace(',', '.'))


def history(raw):
    marker = '"t","o","h","l","c","a","v"],v:'
    text=raw.decode()
    if marker not in text:
        marker=marker.replace('\"a\",','')
    cols=json.JSONDecoder().raw_decode(text.split(marker,1)[1])[0]
    return {date.fromisoformat(d):(float(s),float(a)) for d,s,a in zip(cols[0],cols[4],cols[5] if len(cols)==7 else cols[4],strict=True)
            if s and a and s>0 and a>0}


def opra(get, root, expiry, side, k, day):
    url = CX.format(root,expiry,side,k)
    text = get(url).decode().replace('<!-- -->','')
    require(f'{root.upper()}{expiry:%y%m%d}{side.upper()}{k*1000:08d}' in text)
    def field(key):
        return re.search(key+r'>([^<]+)<',text)[1].replace(',','')
    require(datetime.strptime(field('class="cx-pb-time"'),'%b %d %Y').date()==day,'No trade for session')
    px = float(field('title="Last Price"'))
    volume = int(field('title="Volume"'))
    require(0<px<1e6 and volume>0)
    return dict(market=px,volume=volume,url=url)


def implied(day, spot, quotes, rate, q=0., steps=250):
    values=[]
    for expiry,k,side,b,a in quotes:
        require(0<b<=a and 0<k and expiry>day)
        opt=AmericanOption(k,(expiry-day).days,side)
        values.append(brentq(lambda v:opt.price_binomial(spot,rate,v,steps,q=q)-(b+a)/2,.03,3))
    require(len(values)==2)
    return float(np.mean(values))


def tlx(raw,isin,day):
    s=plain(raw)
    require(isin in s and 'Stellantis' in s)
    stamp=re.search(r'Ultimo Contratto: (\d+/\d+/\d+) (\d\d\.\d\d\.\d\d)',s)
    require(stamp and stamp[1]==day.strftime('%d/%m/%y'),'No same-day EuroTLX trade')
    p=re.search(r'Prezzo ultimo contratto ([\d.,]+) Quantità ultimo contratto ([\d.]+)',s)
    require(p and number(p[1])>0 and number(p[2])>0)
    return dict(market=number(p[1]),volume=int(number(p[2])),time=stamp[2].replace('.',':'),url=TLX.format(isin))


def spot_at(get,day,stamp):
    hh,mm,ss=map(int,stamp.split(':'))
    end=3600*hh+60*mm+ss
    # A five-minute search is newest-first. Require the last strictly prior print.
    for offset in (0,300):
        start=end//300*300-offset
        base=MILAN+f'&HH={start//3600:02d}&MM={start//60%60:02d}'
        for page in range(18):
            url=base+(f'&page={page}' if page else '')
            raw=get(url)
            s=plain(raw)
            require(day.strftime('%d/%m/%y') in s and 'Stellantis' in s)
            for h,m,t,p in re.findall(r'(\d\d)\.(\d\d)\.(\d\d) ([\d,]+) [+-]?[\d,]+ ',s):
                time=int(h)*3600+int(m)*60+int(t)
                if start<=time<end and end-time<=300 and number(p)>0:
                    return number(p),end-time,url
            if not re.search(rb'page='+str(page+1).encode()+rb'["&]',raw):
                break
        else:
            raise ValueError('Spot search incomplete')
    raise ValueError('No earlier Milan spot within five minutes')


def note_vol(get,asof,rates):
    spot=history(get(STOCK+'stocks/stla/history/'))[asof][0]
    k=max(1,round(spot))
    t=(DATES[-1]-asof).days
    terms=[]
    for expiry,tenor in [(date(2027,6,17),180),(date(2028,1,21),365)]:
        if expiry<=asof:
            continue
        rows=[]
        for side in ('call','put'):
            px=opra(get,'stla',expiry,side[0],k,asof)['market']
            rows.append((expiry,k,side,px,px))
        rate=float(rates.get(str(tenor),rates.get(tenor,rates.get("365",rates.get(365)))))
        terms.append(((expiry-asof).days,implied(asof,spot,rows,rate,steps=700)))
    require(terms and t>0)
    if t<=terms[0][0]:
        return terms[0][1]
    return sqrt(np.interp(t,[n for n,v in terms],[n*v*v for n,v in terms])/t)


def note_value(day,history_,spot,rate,vol,barrier,coupon):
    missed=0
    for i,d in enumerate(DATES):
        if d>=day:
            break
        ratio=history_[d][0]/2.991
        require(i<2 or ratio<.95,'Potential early redemption')
        missed=0 if ratio>=barrier else missed+1
    require(day not in DATES and day<DATES[-1],'Observation day or matured')
    obs=tuple((d-day).days for d in DATES if d>day)
    note=Autocallable((2.991,),obs,coupon,coupon_barrier=barrier,knock_in=barrier,
        first_call=max(1,3-len(DATES)+len(obs)),call_barrier=.95,memory=True,
        notional=100,missed_coupons=missed)
    result=note.price_mc([spot],rate,[vol],paths=250000,seed=42)
    return result.price*exp(-rate*7/365),result.standard_error


def collect_notes(get,day,asof,rates):
    require(0<(day-asof).days<=5)
    markets={}
    for isin,_,_ in NOTES:
        try:
            markets[isin]=tlx(get(TLX.format(isin)),isin,day)
        except Exception as exc:
            logging.warning('%s trade unavailable (%s)',isin,type(exc).__name__)
    if not markets:
        return []
    daily=history(get(STOCK+'quote/bit/STLAM/history/'))
    days=sorted(d for d in daily if d<day)
    require(len(days)>=61 and (day-days[-1]).days<=6)
    hv=float(np.std(np.diff(np.log([daily[d][1] for d in days[-61:]])),ddof=1)*sqrt(252))
    fixings={datetime.strptime(d,'%d/%m/%Y').date():float(v) for d,v in
             re.findall(r'(\d\d/\d\d/\d{4}) (-?[\d.]+) %',plain(get(EUR)).split('By month')[0])}
    fixing=max(d for d in fixings if d<day)
    require((day-fixing).days<=7 and -.5<fixings[fixing]<15)
    rate=log1p(fixings[fixing]*.01*365/360)
    try:
        vol=note_vol(get,asof,rates)
        source=f'STLA USD option IV · {asof}'
    except Exception:
        vol=hv
        source=f'Fallback · 60-session Milan realized volatility to {days[-1]}'
    result=[]
    for isin,b,c in NOTES:
        if isin not in markets:
            continue
        trade=markets[isin]
        try:
            spot,lag,url=spot_at(get,day,trade['time'])
            price,se=note_value(day,daily,spot,rate,vol,b,c)
            result.append(dict(**trade,slot=isin,day=str(day),name=f'Stellantis {b:.0%} · {isin}',
                price=price,se=se,quality=f'{lag}s earlier spot · '+source,
                inputs=f'Spot €{spot:g} · vol {vol:.2%} · Euribor {fixings[fixing]:g}% ({fixing}) · monthly {c:.2%}',
                inputUrl=url))
        except Exception as exc:
            logging.warning('%s pricing unavailable (%s)',isin,type(exc).__name__)
    return result


def option_pairs(day,expiry,spots,books,query,*,dia_chain=None):
    def group(symbols):
        names=','.join(repr(s) for s in symbols)
        # Bound strike and expiry coverage to the publisher's 999-row limit.
        clauses=' OR '.join(f"(act_symbol='{s}' AND strike BETWEEN {spots[s]*.87:.3f} AND {spots[s]*1.13:.3f})" for s in symbols)
        return query('options',
            "SELECT date,act_symbol,expiration,strike,call_put,bid,ask FROM option_chain "
            f"WHERE date='{day}' AND act_symbol IN ({names}) AND expiration BETWEEN "
            f"'{expiry-timedelta(days=5)}' AND '{expiry+timedelta(days=4)}' AND bid>0 AND ({clauses}) LIMIT 999")
    chains={s:[] for s in spots}
    def safe_group(symbols):
        try:
            return group(symbols)
        except (ValueError,OSError) as exc:
            logging.warning('Partial chain coverage for %s (%s)',symbols,type(exc).__name__)
            return []
    names=list(spots)
    with ThreadPoolExecutor(3) as pool:
        for rows in pool.map(safe_group,[names[i:i+5] for i in range(0,len(names),5)]):
            for row in rows:
                require(row['date']==str(day))
                k,b,a=map(float,(row['strike'],row['bid'],row['ask']))
                d=date.fromisoformat(row['expiration'])
                if a>=b>0 and d>day and abs((d-expiry).days)<=5:
                    chains[row['act_symbol']].append((d,k,row['call_put'].lower(),b,a))
    pairs={}
    for sym,chain in chains.items():
        if not chain and sym in books and books[sym]["asof"]==str(day):
            chain=[(date.fromisoformat(r['expiry']),r['strike'],r['option_type'],r['bid'],r['ask'])
                   for r in books[sym]['rows'] if abs((date.fromisoformat(r['expiry'])-expiry).days)<=5]
        if sym=='DIA' and dia_chain is not None:
            dia_chain.extend(row for row in chain if row[0]==expiry)
        for d in sorted({r[0] for r in chain},key=lambda d:(abs((d-expiry).days),d)):
            sides=[[r for r in chain if r[0]==d and r[2]==side and abs(r[1]/spots[sym]-1)<.13]
                   for side in ('call','put')]
            if all(sides):
                pairs[sym]=[min(side,key=lambda r:(abs(r[1]-spots[sym]),r[1])) for side in sides]
                break
    require('DIA' in pairs and len(pairs)>=26,'DIA or too many component pairs missing')
    return pairs


def dia_skew(day,expiry,spot,level,rate,q,chain,targets,*,cash=None,ratio=None,extra_days=0):
    """Transfer DIA American midpoint IVs at equal forward moneyness.

    The optional ratio is ETF forward divided by index forward. DIA closes 6.5 hours after DJX
    settlement. Never interpolate across expiry or extrapolate a wing.
    """
    by_strike={}
    for row in chain:
        d,k,side,b,a=row
        if d==expiry and 0<b<=a and side in ('call','put'):
            by_strike.setdefault(k,{})[side]=row
    grid=sorted(k for k,v in by_strike.items() if len(v)==2)
    @lru_cache(None)
    def node(k):
        quotes=list(by_strike[k].values())
        wide=any(2*(a-b)/(a+b)>.10 for _,_,_,b,a in quotes)
        # A wide ITM call can distort the put wing. Weight by inverse
        # squared IV half-width and require a shared feasible interval.
        bounds=[]
        for _,_,side,b,a in quotes:
            opt=AmericanOption(k,(expiry-day).days,side)
            def invert(px):
                def error(v):
                    if cash is not None:
                        from .djx_cash import american
                        return american(spot,k,side,rate,v,(expiry-day).days+extra_days,cash)-px
                    return opt.price_binomial(spot,rate,v,250,q=q)-px
                return .03 if error(.03)>=0 else brentq(error,.03,3)
            bounds.append((invert(b),invert((a+b)/2),invert(a)))
        low,mid,high=np.array(bounds).T
        require(low.max()<high.min(),'Inconsistent DIA call/put spreads')
        precision=1/np.maximum(high-low,.0001)**2
        iv=np.clip(np.average(mid,weights=precision),low.max(),high.min())
        return iv,wide
    result=[]
    for strike,_ in targets:
        x=strike*(ratio if ratio is not None else spot/level*exp((rate-q)*6.5/(24*365)))
        require(grid and grid[0]<=x<=grid[-1],'Unbracketed DIA strike')
        lo=max(k for k in grid if k<=x)
        hi=min(k for k in grid if k>=x)
        require(hi-lo<=.02*spot,'Sparse DIA strikes')
        left,lwide=node(lo)
        right,rwide=node(hi)
        weight=0 if lo==hi else np.log(x/lo)/np.log(hi/lo)
        result.append((float(left+weight*(right-left)),lwide or rwide))
    return result


def match_correlation(weights,vols,corr,years,iv):
    """Match terminal relative variance on a PSD path, report effective rho."""
    cross=np.outer(vols,vols)*years
    def residual(matrix):
        return weights@np.expm1(cross*matrix)@weights-np.expm1(iv*iv*years)
    anchor=np.eye(len(vols)) if residual(corr)>0 else np.ones_like(corr)
    def matrix(x):
        return (1-x)*corr+x*anchor
    require(residual(corr)*residual(anchor)<=0,'Unattainable DIA variance')
    blend=brentq(lambda x:residual(matrix(x)),0,1)
    fitted=matrix(blend)
    a=weights*vols
    rho=(a@fitted@a-a@a)/(a.sum()**2-a@a)
    return fitted,float(rho)


def djx_prices(day,expiry,level,rate,q,spots,returns,pairs,targets,chain,*,baseline=False):
    s=np.array([spots[n] for n in DOW])
    require(np.isfinite(s).all() and np.all(s>0) and returns.shape==(30,60))
    # Guard against index changes, splits, stale components and malformed histories.
    require(abs(s.sum()/level/100-.16824818)<.00025,'Check Dow composition/divisor')
    require(np.isfinite(returns).all() and np.max(abs(returns))<.50)
    weights=s/s.sum()
    vols=np.array([implied(day,spots[n],pairs[n],rate,q) if n in pairs else np.std(x,ddof=1)*sqrt(252)
                   for n,x in zip(DOW,returns,strict=True)])
    corr=np.corrcoef(returns)
    days=(expiry-day).days-6.5/24
    curve=dia_skew(day,expiry,spots['DIA'],level,rate,q,chain,targets)
    flat=implied(day,spots['DIA'],pairs['DIA'],rate,q) if baseline else None
    return simulate_djx(level,rate,q,weights,vols,corr,days,targets,curve,flat)


def simulate_djx(level,rate,q,weights,vols,corr,days,targets,curve,flat=None):
    """Price with frozen inputs. Optional legacy run uses identical random draws."""
    def estimate(k,side,iv,wide,legacy=False):
        if legacy:
            a=weights*vols
            original=a@corr@a
            anchor=np.eye(30) if iv**2<original else np.ones((30,30))
            alpha=(iv**2-original)/(a@anchor@a-original)
            require(0<=alpha<1,'Inconsistent implied correlation')
            matrix=(1-alpha)*corr+alpha*anchor
            rho=(a@matrix@a-a@a)/(a.sum()**2-a@a)
        else:
            matrix,rho=match_correlation(weights,vols,corr,days/365,iv)
        opt=BasketOption(k,days,side,(1/30,)*30)
        runs=[opt.price_mc(30*weights*level,rate,vols,matrix,q=q,paths=40000,seed=seed)
              for seed in range(42,74)]
        return float(np.mean([p.price for p in runs])),float(np.linalg.norm([p.standard_error for p in runs])/len(runs)),iv,float(rho),wide
    prices=[estimate(k,side,*point) for (k,side),point in zip(targets,curve,strict=True)]
    if flat is not None:
        return prices,[estimate(k,side,flat,False,True) for k,side in targets]
    return prices


def collect_djx(get,day,books,query):
    import exchange_calendars as xc
    cal=xc.get_calendar('XNYS')
    expiry=next(d for i in range(10,46) if (d:=day+timedelta(days=i)).weekday()==4 and 15<=d.day<=21)
    expiry=cal.date_to_session(expiry,direction='previous').date()
    level=float(next(line.split(',')[1] for line in get(FRED).decode().splitlines()
                     if line.startswith(str(day)+',')))/100
    require(100<level<3000)
    k=round(level/5)*5
    targets=[(k,'call'),(k-5,'put')]
    marks=[]
    for strike,side in targets:
        try:
            marks.append(opra(get,'djx',expiry,side[0],strike,day))
        except Exception as exc:
            logging.warning('DJX %s unavailable (%s)',side,type(exc).__name__)
            marks.append(None)
    if not any(marks):
        return []
    def load(sym):
        path='etf/dia' if sym=='DIA' else 'stocks/'+sym.lower()
        return history(get(STOCK+path+'/history/'))
    with ThreadPoolExecutor(3) as pool:
        series=dict(zip(DOW+['DIA'],pool.map(load,DOW+['DIA']),strict=True))
    spots={s:h[day][0] for s,h in series.items()}
    dates=[d.date() for d in cal.sessions_in_range(day-timedelta(days=110),day)[-61:]]
    returns=np.array([np.diff(np.log([series[s][d][1] for d in dates])) for s in DOW])
    chain=[]
    pairs=option_pairs(day,expiry,spots,books,query,dia_chain=chain)
    rate=float(books['SPY']['rates']['30'])
    page=plain(get(DIA))
    y=re.search(r'Index Dividend Yield.{0,260}?([\d.]+)%',page)
    q=float(y[1])/100
    require(0<=q<.1 and day.strftime('%b %d %Y').replace(' 0',' ') in page.replace(' 0',' '),'Dated yield required')
    values=djx_prices(day,expiry,level,rate,q,spots,returns,pairs,targets,chain)
    nearby=sum(pairs[n][0][0]!=expiry for n in DOW if n in pairs)
    result=[]
    for (strike,side),trade,(price,se,vol,rho,wide) in zip(targets,marks,values,strict=True):
        if not trade:
            continue
        flags=['EOD · trade time unknown · ETF proxy · continuous yield']
        if wide: flags.append('wide DIA quotes')
        if trade['volume']<10: flags.append('thin volume')
        if nearby: flags.append(f'{nearby} nearby expiries')
        if len(pairs)<31: flags.append(f'{31-len(pairs)} realized vols')
        result.append(dict(**trade,slot=side,day=str(day),price=price,se=se,
            name=f'DJX {strike} {side} · {expiry}',quality=' · '.join(flags),
            inputs=f'Index {level:.4f} · {len(pairs)-1}/30 component IVs · DIA skew IV {vol:.2%} · effective correlation {rho:.1%} · yield {q:.2%} · rate {rate:.2%}',
            inputUrl=OPTIONS))
    return result


def checked(row):
    date.fromisoformat(row['day'])
    require(all(isfinite(row[f]) and row[f]>0 for f in ('price','market','volume','se')))
    require(all(isinstance(row[k],str) and row[k] for k in ('slot','name','quality','inputs')))
    require(all(row[k].startswith('https://') for k in ('url','inputUrl')))
    return row


def merge(key,session,rows,prior):
    slots=['call','put'] if key=='basket' else [n[0] for n in NOTES]
    latest={r['slot']:r for r in prior if r['day']<=session}
    for r in rows:
        require(checked(r)['day']==session and r['slot'] in slots)
        old=latest.get(r['slot'])
        if old and (old['day'],old.get('time',''))>(session,r.get('time','')):
            continue
        if old and old['day']==session and old.get('time')==r.get('time') and 'Fallback' in r['quality'] and 'Fallback' not in old['quality']:
            continue
        latest[r['slot']]=r
    return dict(session=session,rows=[latest[n] for n in slots if n in latest])


def update(snapshot,prior):
    """Bound optional collection time in the Actions runner, outside the Render service."""
    import subprocess
    import sys
    archive=json.loads(ARCHIVE.read_text())
    for key,session in [('autocallable',str(datetime.now(ZoneInfo('Europe/Rome')).date())),
                        ('basket',snapshot['date'])]:
        prev=(prior or {}).get('comparisons',{}).get(key,{}).get('tradeStudy',{})
        saved=prev.get('rows',archive[key])
        fresh=[]
        try:
            if key!='basket' or sum(r['day']==session and 'DIA skew IV' in r['inputs'] and 'realized vols' not in r['quality'] for r in saved)<2 or not prev:
                proc=subprocess.run([sys.executable,'-m','hosted.traded',key,session],
                    input=json.dumps(snapshot),text=True,capture_output=True,
                    timeout=150 if key=='autocallable' else 460)
                if proc.returncode:
                    logging.warning('Trade collector %s failed: %s',key,proc.stderr[-320:])
                else:
                    fresh=json.loads(proc.stdout)
            study=merge(key,session,fresh,saved)
        except Exception as exc:
            logging.warning('Optional %s update failed (%s)',key,type(exc).__name__)
            study=merge(key,session,[],saved)
        snapshot['comparisons'][key]['tradeStudy']=study
        print(key,session,'dated matches',sum(x['day']==session for x in study['rows']))


if __name__=='__main__':
    import sys
    from .eod import _query
    key,session=sys.argv[1:]
    snap=json.load(sys.stdin)
    books=snap['books']
    day=date.fromisoformat(session)
    get=lru_cache(maxsize=70)(fetch)
    if key=='basket':
        rows=collect_djx(get,day,books,_query)
    else:
        rows=collect_notes(get,day,date.fromisoformat(snap['date']),books['SPY']['rates'])
    print(json.dumps(rows,allow_nan=False))
