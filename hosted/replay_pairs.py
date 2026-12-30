"""Rebuild dated contract examples from frozen peer observations with python -m hosted.replay_pairs."""
import json
from pathlib import Path
from .pairs import (date, attach_book, replicated_range, issuer_bulls, record, tencent, american_pair, residual_call, range_price,
                    variance_future, index_pair, brentq, AmericanOption)
from derivpricing.instruments.equity import BasketOption, LookbackOption, Autocallable

HK = 'https://www.hkex.com.hk/eng/stat/smstat/dayquot/d261229e.htm'
US = 'https://www.dolthub.com/repositories/post-no-preference/options'
NSE = 'https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261229_F_0000.csv.zip'
KAL = 'https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC{}H1600-B7412&limit=1000'
VA = 'https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VA/VA_2027-{}.csv'


def replay():
    cases = {}
    def add(key, note, rows):
        cases[key] = dict(note=note, rows=rows)
    chain = {25400:{side:dict(FinInstrmNm='NIFTY27JAN25400'+side,LastPric=p,TtlTradgVol=1)
                    for side,p in [('CE',345),('PE',330)]}}
    add('european','29 Dec · NIFTY points · 25 Jan expiry. Peer strike closes 25,350 and 25,450. Assumed INR rate 6%.',
        index_pair(25400,27,.06,{25350:(363.8,312.1),25450:(308.6,361.35)},chain,NSE))
    rate = .04343452054794521
    put,call = american_pair(736.27,31,rate,0,736,(729,'put',7.42),(744,'call',7.96))
    add('american','29 Dec · USD per share · SPY 29 Jan expiry. CRR with 1,000 steps and neighboring 729 put and 744 call mids. Both 736 sides withheld.',
        [record('SPY 736 '+side,p,m,url='https://chartexchange.com/symbol/opra-spy20270129'+side[0]+'736/historical/')
         for side,p,m in [('put',put,9.60),('call',call,12.54)]])
    a,b,_,_ = tencent(date(2026,12,29),348.2,.125,.0135)
    add('asian','29 Dec · HKD per Tencent warrant. Same-issuer 20160 for 13020. Equal IV blend of 20160 and 13249 for 20540. Strike risk remains.',
        [record('HK 13020 · 465 call',a,.02,url=HK), record('HK 20540 · 418 call',b,.165,url=HK)])
    # KXINXU threshold bid/asks in the minute ending 14:30 UTC. Targets are KXINX.
    legs = [((.48,.52),(.22,.25)),((.61,.63),(.28,.31))]
    bands = [replicated_range(*pair) for pair in legs]
    base = [range_price(7395,9.78,3.697268),range_price(7406.85,7.71,28.456035)]
    add('digital',f'USD per $1. KXINXU 7,400 minus 7,425 YES quotes at 09:30 ET. Synthetic leg ranges $0.23–0.30 and $0.30–0.35 before fees. VIX1D estimates {base[0]:.4f} and {base[1]:.4f}. Targets traded 4 and 28 seconds later.',
        [record(f'{d} Dec · B7412',band[0],m,'Replication',KAL.format(d))
         for d,band,m in zip([28,29],bands,[.28,.31])])
    aug,october = issuer_bulls(19.71,.120,.085)
    residuals = [residual_call(19.71,k,h,d,.62)[1] for k,h,d in [(15.4,16,241),(12.9,13.5,302)]]
    add('barrier',f'29 Dec · HKD per Lenovo bull certificate. SG funding implied by 58007 and 55246. Separate residual-value scenarios at 62% volatility give {residuals[0]:.5f} and {residuals[1]:.5f}. Neither validates a zero-rebate barrier.',
        [record('HK 56804',aug,.044,'Issuer estimate',HK),record('HK 61232',october,.07,'Issuer estimate',HK)])
    # 252 * 10000 * sum of squared SPX log returns since first listed close,
    # from FRED SP500, July 20 / August 24 through December 28.
    add('variance','28 Dec · Cboe futures in variance points. Realized SPX returns plus total variance interpolated from VIX9D, VIX and VIX3M. Separate from OTC swaps.',
        [record('VA Jan 15',variance_future(36944.091893903045,112,13,18,(9,13.37),(30,15.43)),315,'Future estimate',VA.format('01-15')),
         record('VA Feb 19',variance_future(32900.9446748104,87,36,53,(30,15.43),(93,18.25)),364.50,'Future estimate',VA.format('02-19'))])
    # Snapshot closes and independently observed vanilla quotes. No exotic mark inferred.
    def volatility(s,k,m):
        return brentq(lambda v:AmericanOption(k,31,'call').price_binomial(s,rate,v)-m,.01,2)
    equity = [(name,s,volatility(s,k,m)) for name,s,k,m in
              [('SPY',736.27,744,7.96),('MSFT',461.84,465,19.95),('AAPL',343.4,345,9.10)]]
    def model(name,p):
        return record(name,p,None,'Model only',US)
    text = '29 Dec · 31 days · USD. No matching transaction verified. Links show vanilla calibration sources.'
    add('lookback',text+' Fixed ATM strike, continuous running high.',
        [model(n+' call',LookbackOption(s,31,'call').price_analytic(s,rate,v)) for n,s,v in equity[:2]])
    add('basket',text+' Equal weights, ATM call, assumed 0.50 correlation.',
        [model('SPY + '+n,BasketOption((736.27+s)/2,31,'call',(.5,.5)).price_mc(
            [736.27,s],rate,[equity[0][2],v],[[1,.5],[.5,1]],paths=50000,seed=42).price) for n,s,v in equity[1:]])
    add('autocallable',text+' Per 100 face, days 15 and 31, 1% coupon at 80%, call at par and daily 60% knock-in.',
        [model(n+' note',Autocallable((s,),(15,31),.01,coupon_barrier=.8,knock_in=.6,
            monitoring='daily',notional=100,memory=False).price_mc([s],rate,[v],paths=50000,seed=42).price)
         for n,s,v in equity[:2]])
    # Validation books only. The original trade and the input peer books stay distinct.
    for key, quotes, timing, url in [
        ('american',[(9.57,9.69),(12.54,12.64)],'EOD',US),
        ('asian',[(.019,.020),(.164,.165)],'Close',HK),
        ('barrier',[(.044,.045),(.069,.071)],'Close',HK)]:
        for row,(bid,ask) in zip(cases[key]['rows'],quotes,strict=True):
            attach_book(row,bid,ask,timing,url)
    for row,(day,ts,bid,ask,age) in zip(cases['digital']['rows'],[
            (28,1798468200,.28,.29,0),(29,1798554600,.31,.34,60)],strict=True):
        url = ('https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/'
               f'KXINX-26DEC{day}H1600-B7412/candlesticks?start_ts={ts-600}&end_ts={ts}&period_interval=1')
        attach_book(row,bid,ask,'Earlier by 60s' if age else 'Same minute',url)
    return cases


if __name__ == '__main__':
    cases = replay()
    path = Path(__file__).with_name('comparisons.js')
    marker = '// Frozen contract replay\n'
    source = path.read_text().split(marker)[0]
    path.write_text(source+marker+'const datedChecks = '+json.dumps(cases,allow_nan=False,indent=2)+';\n')
    for key,item in cases.items():
        print(key,[(round(x['price'],6),round((x['price']/x['market']-1)*100,3) if x['market'] else None) for x in item['rows']])
