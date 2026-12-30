"""Reproduce the December audit with public files. Run python -m hosted.replay_matched."""
import json
from functools import lru_cache

from .matched import opening_ranges
from .public_sources import fetch, nifty
from .spx_smile import archived


def replay(get=fetch):
    output=[]
    for d in (21,22,23,24,28,29,30):
        day=f'2026-12-{d}'
        n=nifty(day,get,strike=25400,expiry='2027-01-25')['european']
        ranges=opening_ranges(day,get,7400,hour=13 if d==24 else 16,collect=True)
        output.append(dict(day=day,nifty=n['checks'],ranges=ranges))
    archived(output,minute_get=lru_cache(maxsize=2)(get))
    for session in output:
        for row in session['ranges']:
            row.pop('_fills',None)
            row.pop('_target',None)
    return output


if __name__=='__main__':
    print(json.dumps(replay(),indent=2,allow_nan=False))
