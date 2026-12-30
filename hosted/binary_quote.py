"""Optional lookup of one completed minute. No external calls at startup."""
from functools import lru_cache
from math import isfinite

import requests

TICKER='KXINX-26DEC29H1600-B7387'
END=1798491600  # 28 Dec 2026 16:00 ET, end of 15:59 minute


def matched(payload):
    if not isinstance(payload,dict) or payload.get('ticker',TICKER)!=TICKER:
        return
    for row in payload.get('candlesticks') or []:
        if not isinstance(row,dict) or row.get('end_period_ts')!=END:
            continue
        try:
            bid,ask=[float(row[k]['close_dollars']) for k in ('yes_bid','yes_ask')]
            if 0 < bid <= ask < 1 and all(map(isfinite,(bid,ask))):
                return dict(bid=bid,ask=ask,ticker=TICKER,end=END)
        except (KeyError,TypeError,ValueError):
            continue


@lru_cache(maxsize=1)
def lookup():
    for prefix in ('series/KXINX','historical'):
        url=f'https://external-api-read.kalshi.com/trade-api/v2/{prefix}/markets/{TICKER}/candlesticks'
        try:
            response=requests.get(url,params=dict(start_ts=END-120,end_ts=END,period_interval=1),timeout=(2,4))
            response.raise_for_status()
            quote=matched(response.json())
            if quote:
                return dict(**quote,source=response.url)
        except (requests.RequestException,ValueError,TypeError):
            pass
    raise LookupError('No matched quote')
