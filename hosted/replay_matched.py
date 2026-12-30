"""Reproduce the December audit with public files. Run python -m hosted.replay_matched."""
import json
from .spx_smile import archived
from .public_sources import nifty, fetch
from .matched import opening_ranges


def replay(get=fetch):
    output=[]
    for d in (21,22,23,24,28,29,30):
        day=f'2026-12-{d}'
        n=nifty(day,get,strike=25400,expiry='2027-01-25')['european']
        ranges=opening_ranges(day,get,7400,hour=13 if d==24 else 16)
        output.append(dict(day=day,nifty=n['checks'],ranges=ranges))
    archived(output)
    return output


if __name__=='__main__':
    print(json.dumps(replay(),indent=2,allow_nan=False))
