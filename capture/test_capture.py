import json
import unittest

import djx as m


class Capture(unittest.TestCase):
    day='2026-12-31'
    t=m.clock(day,'15:00')
    sym=list(m.TARGETS)[1]

    def test_join(self):
        t=self.t
        trade=(t,self.sym,3)
        levels=[(t-60,'Dow',50000),(t-5,'DIA',500)]
        quotes=[(t-3,'chain',500,s,3,4,t-5,t-3) for s in 'CP']
        self.assertEqual(m.match(trade,levels+quotes)[0],'time matched')
        for bad in [t-61,t+1]:
            self.assertEqual(m.match(trade,levels[:1]+[(bad,'DIA',500)]+quotes)[0],'missing level')
            stale_or_future = (max(t-3,bad),'chain',500,'P',3,4,bad,t-3)
            result = m.match(trade, levels + quotes[:1] + [stale_or_future])
            self.assertEqual(result[0], 'missing bracket')

    def test_timestamp_and_strike(self):
        ts='2026-12-31T19:59:35Z'
        row=dict(symbol='DIA270115P00500000-OPTION',strikePrice='500',
                 buy=dict(price='3',timestamp=ts),sell=dict(price='2',timestamp=ts))
        data=json.dumps(dict(calls=[],puts=[row]),separators=(',',':'))
        self.assertEqual(list(m.parse('chain',data,self.day,self.t))[0][2:6],(500,'P',2,3))
        self.assertFalse(list(m.parse('chain',data,self.day,self.t-45)))

    def test_sales_and_bars(self):
        sale = dict(contract_symbol=self.sym, last_price=2, last_trade_timestamp=self.t)
        body = 'var option_obj = ' + json.dumps(sale)
        self.assertFalse(list(m.parse(self.sym,body,'2027-01-04',self.t+86400*5)))
        self.assertEqual(list(m.parse(self.sym,body,self.day,self.t)),[(self.t,self.sym,2)])
        bars=json.dumps(self.day+',09:30:00,0,0,50000,1;14:59:00,0,0,50100;15:00:00,0,0,50150')
        self.assertEqual(list(m.parse('Dow',bars,self.day,self.t))[-1],(self.t,'Dow',50100))

    def test_dates(self):
        self.assertEqual(len(m.DATES),5)
        self.assertNotIn('2027-01-01',m.DATES)
        self.assertNotIn('2027-12-31',m.DATES)
