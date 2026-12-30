"""Historical repricing. Never use a bar still forming at the execution time."""
import json
import logging
from datetime import datetime
from math import exp, isfinite, sqrt
from zoneinfo import ZoneInfo

from .range_density import replay as density_replay
from .smile_dynamics import FIVE_MINUTE, compare, profile
from .spx_smile import Smile

NY = ZoneInfo('America/New_York')
SOURCE = ('https://stock.finance.sina.com.cn/usstock/api/json.php/'
          'US_MinlineNService.getMinline?symbol=.INX&day=5')


def levels(body, day):
    """Sina .INX minute records are start-labelled in New York local time.

    The first record has a date prefix and ends in yesterday's index level.
    A 09:34 mark matches the 09:35 five-minute close. Publish at 09:35.
    """
    groups = [s for s in json.loads(body).split() if s.startswith(day+',')]
    if len(groups)!=1:
        raise ValueError('Missing or ambiguous SPX date')
    output = {}
    for i,line in enumerate(groups[0].split(';')):
        fields = line.split(',')
        if not i:
            if len(fields)!=6 or fields[1]!='09:30:00':
                raise ValueError('Unexpected SPX header')
            fields = fields[1:5]
        if len(fields)!=4:
            raise ValueError('Unexpected SPX row')
        if not '09:30:00'<=fields[0]<'10:00:00':
            continue
        dt = datetime.strptime(day+' '+fields[0],'%Y-%m-%d %H:%M:%S').replace(tzinfo=NY)
        end = int(dt.timestamp())+60
        price = float(fields[3])
        if dt.second or end in output or not (isfinite(price) and price>0):
            raise ValueError('Invalid or duplicate SPX minute')
        output[end] = price
    return output


def at_fill(smile, spot, elapsed, duration, low, rate=.0434, yield_=.015):
    """Hold annualized opening volatility fixed at standardized moneyness."""
    if not (0<=elapsed<duration and 0<spot and isfinite(spot)):
        raise ValueError('Invalid SPX observation')
    years = (duration-elapsed)/(365*86400)
    f = spot*exp((rate-yield_)*years)
    scale = sqrt((duration-elapsed)/duration)
    a,b,c = smile.coef
    adjusted = Smile(f,exp(-rate*years),(a*scale,b,c/scale),
                     f*(smile.lo/smile.forward)**scale,
                     f*(smile.hi/smile.forward)**scale)
    return adjusted.price(low,low+25)


def price_fills(day, reports, smile, get):
    """Keep independent model coverage separate from threshold-book coverage."""
    if smile is None:
        return
    try:
        quotes = levels(get(SOURCE),day)
    except (ValueError, OSError, TypeError, AttributeError, KeyError) as exc:
        logging.warning('SPX minute series unavailable (%s)',type(exc).__name__)
        quotes = {}
    try:
        history = profile(get(FIVE_MINUTE),day)
    except (ValueError,OSError,TypeError,KeyError,AttributeError,OverflowError) as exc:
        logging.warning('SPX variance profile unavailable (%s)',type(exc).__name__)
        history = None
    start = datetime.fromisoformat(day+'T09:30').replace(tzinfo=NY)
    for r in reports:
        if 'smile' not in r:
            continue
        event = r['ticker'].split('-')[1]
        if event not in {start.strftime('%y%b%d').upper()+h for h in ('H1300','H1600')}:
            raise ValueError('SPX session mismatch')
        duration = (int(event[-4:-2])-9.5)*3600
        low = int(r['ticker'].split('-B')[1])-12
        units = actual = value = matched_units = matched_value = 0.
        count = matched = first = 0
        inputs = []
        for ts,n,px,has_legs in r.get('_fills',()):
            elapsed = ts-start.timestamp()
            if not 0<=elapsed<1800:
                continue
            spot = r['openingSpot'] if elapsed<60 else quotes.get(int(ts//60)*60)
            if spot is None:
                continue
            try:
                model = at_fill(smile,spot,elapsed,duration,low)
            except ValueError:
                continue
            inputs.append((spot,elapsed,n))
            count+=1
            first+=int(elapsed<60)
            units+=n
            value+=n*model
            actual+=n*px
            if has_legs:
                matched+=1
                matched_units+=n
                matched_value+=n*model
        result = dict(count=count,opens=first)
        if units:
            result.update(model=value/units,market=actual/units)
        if matched and matched==r['matched']:
            result['matchedModel']=matched_value/matched_units
        if history is not None and inputs:
            try:
                result['dynamics']=compare(smile,inputs,low,duration,history)
            except (ValueError,ArithmeticError) as exc:
                logging.warning('Method comparison withheld (%s)',type(exc).__name__)
        if smile.surface and 'dynamics' in result:
            try:
                result['density']=density_replay(smile.surface,inputs,low,duration,
                                                 history[1],start.timestamp(),r.get('_target',{}))
            except (ValueError,ArithmeticError) as exc:
                logging.warning('Density comparison withheld (%s)',type(exc).__name__)
        r['fillReplay']=result
