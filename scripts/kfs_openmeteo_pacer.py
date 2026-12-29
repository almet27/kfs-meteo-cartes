"""Conservative pacing for forecast API requests, no additional provider calls.
Each invocation independently spreads equivalent calls; this is not a global quota meter.
"""
import time
from urllib.parse import parse_qs,urlsplit

# Leave half the published 600-equivalent-calls/minute allowance available
# for other KFS consumers. No retries or alternate hosts are introduced.
RATE_PER_MINUTE=300.0
_next=0.0

def forecast_cost(url):
    q=parse_qs(urlsplit(url).query)
    n=max(1,len(q.get("latitude",[""])[0].split(",")))
    fields=sum(len(v.split(",")) for name in ("hourly","daily","minutely_15","current") for v in q.get(name,[]))
    return n*max(1.0,fields/10.0)

def pace_openmeteo(url):
    global _next
    cost=forecast_cost(url)
    now=time.monotonic()
    wait=max(0.0,_next-now)
    if wait:time.sleep(wait)
    _next=time.monotonic()+cost*60.0/RATE_PER_MINUTE
    return cost
