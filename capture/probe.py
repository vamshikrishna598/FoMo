"""Deployment smoke check. Do not retain or print quotes."""
import djx as m

day=m.datetime.now(m.NY).date().isoformat()
with m.ThreadPoolExecutor(5) as pool:
    for name,received,rows,status in pool.map(lambda n:m.fetch(n,day),m.URLS):
        print(name,status,len(rows))
