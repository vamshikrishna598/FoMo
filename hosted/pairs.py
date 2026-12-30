"""Two contract checks. Quotes are attached only after pricing."""
import logging
import re
from datetime import date
from math import exp, isfinite, log, sqrt

from scipy.integrate import quad
from scipy.optimize import brentq
from scipy.special import ndtr

from derivpricing.instruments.equity import (
    AmericanOption,
    AsianOption,
    BarrierOption,
    DigitalOption,
    EuropeanOption,
)

from .calibration import smile
from .daily import card


def record(name, price, trade=None, quality="Trade", url=""):
    if not isfinite(price) or price < 0 or (trade is not None and
                                           (not isfinite(trade) or trade <= 0)):
        raise ValueError("Invalid observation")
    return dict(name=name, price=float(price), market=trade, quality=quality, url=url)


def attach_book(row, bid, ask, timing, source):
    """Attach the target book after pricing. Missing or invalid books never imply a pass."""
    if not all(isinstance(n,(float,int)) and isfinite(n) for n in (bid,ask)) or not 0 < bid <= ask:
        row['bookIssue']='Invalid quote'
    else:
        row.update(bid=bid,ask=ask,timing=timing,bookSource=source)
    return row


def hk_book(row, body, code, name, url):
    section = body.split('PRV.CLO./',1)[-1].split('SALES RECORDS',1)[0]
    m = re.search(r'^[ *]*'+re.escape(code)+' +'+re.escape(name)+
                  r' +HKD +\S+ +(\S+)[^\n]*\n +\S+ +(\S+)',section,re.M)
    if m and '-' not in m.groups():
        try:
            return attach_book(row,float(m[2]),float(m[1]),'Close',url)
        except ValueError:
            row['bookIssue']='Invalid quote'
    return row


def index_pair(k, d, rate, pairs, chain, url):
    f, v, _ = smile(k, d, rate, [(s,*m) for s,m in pairs.items() if s != k])
    result = []
    for code, side in [('CE','call'),('PE','put')]:
        row = chain[k][code]
        p = EuropeanOption(k,d,side).price_bsm(f,rate,v,q=rate)
        last = float(row.get('LastPric') or 0)
        if last > 0 and int(row['TtlTradgVol']) > 0:
            result.append(record(row['FinInstrmNm'],p,last,url=url))
    return result


def american_pair(s, d, rate, q, k, low, high):
    """Neighbor tuples are (strike, side, midpoint). Both target sides withheld."""
    if not low[0] < k < high[0]:
        raise ValueError("Need strict brackets")
    def iv(peer):
        strike, side, mid = peer
        opt = AmericanOption(strike,d,side)
        return brentq(lambda v:opt.price_binomial(s,rate,v,q=q)-mid,.01,2)
    a,b = iv(low),iv(high)
    vol = a+(b-a)*log(k/low[0])/log(high[0]/low[0])
    return [AmericanOption(k,d,t).price_binomial(s,rate,vol,q=q) for t in ('put','call')]


def hk_last(body, code, name):
    # Do not run across the next security, even with HTML breaks inside a sale.
    start = re.search(r'^ *'+re.escape(code)+' +'+re.escape(name)+r' +<',body,re.M)
    if not start:
        raise ValueError("Missing sales block")
    block = re.split(r'\n *\d{1,6} +[A-Z]|SALES RECORDS OVER',
                     body[start.start():start.start()+500000],maxsplit=1)[0]
    block = re.sub(r'</?(?:font|pre)[^>]*>','',block,flags=re.I)
    if not re.search(r'\]\s*<',block):
        raise ValueError("Incomplete sales block")
    trades = re.findall(r'[\d,]+-(\d+\.\d+)',block)
    if not trades:
        raise ValueError("No executions")
    return float(trades[-1])


def tencent(asof, spot, same_mid, near_mid):
    """Same issuer and expiry for CITIC. Blend term and strike peers for Huatai."""
    def offset(md):
        return (date.fromisoformat('2027-'+md)-asof).days
    def pv(k, vol, ratio=500, short=False):
        end,fix,lag = ('07-05','06-25 06-28 06-29 06-30 07-02',3) if short else (
            '07-30','07-23 07-26 07-27 07-28 07-29',5)
        trade = AsianOption(k,offset(end),'call',fixing_days=tuple(map(offset,fix.split())))
        return (
            trade.price_mc(spot, 0.0384857, vol, paths=100000, seed=42, q=0.01614).price
            * exp(-0.0384857 * lag / 365)
            / ratio
        )

    a = brentq(lambda v:pv(308,v)-same_mid,.03,1.5)
    b = brentq(lambda v:pv(460,v,short=True)-near_mid,.03,1.5)
    return pv(465,a),pv(418,(a+b)/2,100),a,b


def residual_call(spot, strike, barrier, days, vol, window=.75):
    """Continuous barrier with a short post-hit low, approximating the HK session rule."""
    if not 0 < strike < barrier < spot or min(vol,days,window)<=0:
        raise ValueError("Check barrier status or dates")
    r,q = .0384857,.02
    mu = r-q-vol**2/2
    def hit(x,t):
        z = vol*sqrt(t)
        return ndtr((-x-mu*t)/z)+exp(-2*mu*x/vol**2)*ndtr((-x+mu*t)/z)
    x = log(spot/barrier)
    # Discounted first-passage probability via drift shift.
    drift = sqrt(mu*mu+2*r*vol**2)
    z = vol*sqrt(days/365)
    weight = exp((drift-mu)*x/vol**2)*(ndtr((-x-drift*days/365)/z)
        +exp(-2*drift*x/vol**2)*ndtr((-x+drift*days/365)/z))
    residual = quad(lambda y:1-hit(log(barrier/y),window/252),strike,barrier)[0]
    zero = BarrierOption(strike,days,'call',barrier,'down_out').price_analytic(spot,r,vol,q=q)
    return zero/100,(zero+weight*residual)/100


def hongkong_pairs(day, raw, quote, url):
    asof = date.fromisoformat(day)
    body = raw.decode('latin1')
    def midpoint(code, name):
        row = re.search(
            r"^ *" + code + " +" + re.escape(name) + r" +HKD +\S+ +(\S+)[^\n]*\n +\S+ +(\S+)",
            body,
            re.M,
        )
        if not row:
            raise ValueError("Absent peer")
        ask,bid = map(float,row.groups())
        if not 0 < bid <= ask <= 1.5*bid:
            raise ValueError("Invalid peer spread")
        return (bid+ask)/2
    out = {}
    if asof < date(2027,6,25):
        try:
            spot = quote('700','TENCENT')
            x,y,a,b = tencent(asof,spot,midpoint('20160','CITENCT@EC2707C'),
                              midpoint('13249','BITENCT@EC2707B'))
            checks = []
            for code, name, k, p in [
                ("13020", "CITENCT@EC2707B", 465, x),
                ("20540", "HUTENCT@EC2707A", 418, y),
            ]:
                try:
                    quote(code,name)
                    row = record(f'HK {code} · {k} call',p,hk_last(body,code,name),url=url)
                    checks.append(hk_book(row,body,code,name,url))
                except ValueError:
                    continue
            if checks:
                row = checks[0]
                out["asian"] = card(
                    day,
                    "asian",
                    "Tencent · average call",
                    row["name"],
                    row["price"],
                    [
                        f"Tencent {spot:.2f} · July 30, 2027 · five business-day closes",
                        f"20160 IV {a:.2%} · 13249 IV {b:.2%} · 100,000 paths",
                        "Assumed rate 3.84857% and yield 1.614% · three settlement business days",
                    ],
                    (
                        "13020 uses same-issuer 20160. 20540 averages the two "
                        "peer IVs. Strike mismatch remains. Last sales and "
                        "closing inputs can differ in time."
                    ),
                    "HKD per warrant",
                    {"HKEX sales": url},
                    row["market"],
                    "Last sale",
                    "direct",
                    checks=checks,
                )
        except (ValueError, ArithmeticError) as e:
            logging.warning("Warrant peers unavailable: %s", e)
    return out


def range_price(spot, vix1d, seconds):
    # Opening VIX1D runs on a business-minute clock. Carry uses ACT/365.
    t = (390*60-seconds)/86400
    vol = vix1d/100*sqrt(365*1440/(405*252))
    def leg(k):
        return DigitalOption(k,t,'call').price_bsm(spot,.0436,vol,q=.015)
    return leg(7400)-leg(7425)


def variance_future(accrued, elapsed, remaining, days, short, long):
    """Interpolate total implied variance, not volatility, between quoted tenors."""
    t1,v1 = short
    t2,v2 = long
    if not 0 < t1 <= days <= t2 or t1 == t2:
        raise ValueError("Missing term bracket")
    w = (days-t1)/(t2-t1)
    projected = ((1-w)*t1*v1*v1+w*t2*v2*v2)/days
    return (accrued+remaining*projected)/(elapsed+remaining)


def issuer_bulls(spot, aug, dec):
    # Estimate total net carry per underlying share, including issuer adjustments.
    # SG 58007 and 55246 have different entitlement ratios. Never use either target.
    aug_cost = aug*50-(spot-13.9)
    dec_cost = dec*100-(spot-11.4)
    oct_cost = aug_cost+(dec_cost-aug_cost)*59/122
    return (spot-15.4+aug_cost)/100,(spot-12.9+oct_cost)/100


def sg_checks(day, body, quote, url):
    spot = quote('992','LENOVO GROUP')
    if spot<=16:
        return []
    def mid(code,name):
        quote(code,name)
        match = re.search(
            r"^ *" + code + " +" + re.escape(name) + r" +HKD +\S+ +(\S+)[^\n]*\n +\S+ +(\S+)",
            body,
            re.M,
        )
        if not match:
            raise ValueError('Missing certificate')
        ask,bid = map(float,match.groups())
        if not 0 < bid <= ask <= bid*1.2:
            raise ValueError('Wide certificate spread')
        return (ask+bid)/2
    prices = issuer_bulls(spot,mid('58007','SG#LENOVRC2708G'),mid('55246','SG#LENOVRC2712A'))
    checks = []
    for (code,name),p in zip([('56804','SG#LENOVRC2708F'),('61232','SG#LENOVRC2710D')],prices):
        quote(code,name)
        row = record('HK '+code,p,hk_last(body,code,name),'Issuer estimate',url)
        checks.append(hk_book(row,body,code,name,url))
    return checks


def replicated_range(lower, upper):
    """YES >= lower minus YES >= upper. No price from the range itself."""
    lb,la = lower
    ub,ua = upper
    if not (0 < lb <= la < 1 and 0 < ub <= ua < 1 and lb > ua):
        raise ValueError('Invalid or overlapping thresholds')
    return (lb+la-ub-ua)/2,lb-ua,la-ub


def spy_checks(book, get):
    from .daily import select
    from .market_validation import mid, valid_quote
    target,_,_ = select(book,'put')
    k = target['strike']
    neighbors = [r for r in book['rows'] if r['expiry']==target['expiry'] and valid_quote(r)]
    left = max((r for r in neighbors if r['strike']<k),key=lambda r:r['strike'])
    right = min((r for r in neighbors if r['strike']>k),key=lambda r:r['strike'])
    knots = [(x['strike'],x['option_type'],mid(x)) for x in [left,right]]
    prices = american_pair(book['spot'],target['days'],target['rate'],book['dividend'],k,*knots)
    expiry = target['expiry'].replace('-','')
    day = date.fromisoformat(book['asof'])
    stamp = f"{day:%b} {day.day}, {day.year}"
    result = []
    for side,price in zip(['put','call'],prices):
        url = f'https://chartexchange.com/symbol/opra-spy{expiry}{side[0]}{k:g}/historical/'
        try:
            body = get(url).decode('utf8')
            occ = f'SPY{expiry[2:]}{side[0].upper()}{round(k*1000):08d}'
            if occ not in body:
                continue
            match = re.search(
                r'class="cx-pb-time">'
                + re.escape(stamp)
                + r'</span>.{0,220}?title="Last Price">([\d.]+)<',
                body,
                re.S,
            )
            if match:
                row = record(f'SPY {k:g} {side} · {target["expiry"]}',price,float(match[1]),url=url)
                mark = target if side==target['option_type'] else target.get('opposite')
                if mark:
                    attach_book(row,mark.get('bid'),mark.get('ask'),'EOD',
                                'https://www.dolthub.com/repositories/post-no-preference/options')
                result.append(row)
        except Exception as exc:
            logging.info('SPY trade unavailable: %s',type(exc).__name__)
    return result
