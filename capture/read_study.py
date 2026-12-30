"""Local reader only. Merge AM/PM archives outside any public checkout."""
from collections import defaultdict
import gzip
import json
from pathlib import Path
import subprocess
import sys

from djx import DATES, TARGETS, report


def main(key,files):
    days=defaultdict(set)
    for f in files:
        raw=subprocess.check_output(['openssl','cms','-decrypt','-binary','-inform','DER',
                                     '-in',str(f),'-inkey',str(key)])
        data=json.loads(gzip.decompress(raw))
        day=data['day']
        if day not in DATES:
            raise ValueError('Unexpected trading date')
        days[day].update(tuple(row) for row,_ in data['records'])
    for day in sorted(days):
        matches=report(days[day])
        for symbol in TARGETS:
            rows=[r for r in matches if r['trade'][1]==symbol]
            print(day,symbol,len(rows),'observed prints,',sum(
                r['status']=='time matched' for r in rows),'time matched')
        with Path(day+'-study.json').open('x') as out:
            json.dump(dict(matches=matches,records=sorted(days[day])),out)


if __name__=='__main__':
    if len(sys.argv)<3:
        raise SystemExit('Pass the private PEM and extracted .cms files')
    main(sys.argv[1],sys.argv[2:])
