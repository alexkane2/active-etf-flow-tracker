"""Price and 1-day price change for every stock in the Stock Rankings, saved with each daily update.

Writes data/ics/quotes.json: {"q": {ticker: [price, change as a fraction, time of last trade (unix seconds)] or null}}.
The site's live feed (api/quotes.js) uses the same source and takes its stock list from this file; the saved prices are
shown when the live feed is not available. Display only: never read by any score, ranking or recorded trade price.
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pipeline as P                                    # noqa: E402

URL = "https://query1.finance.yahoo.com/v7/finance/spark?range=1d&interval=1d&symbols="
UA = "Mozilla/5.0 (compatible; active-etf-flow-tracker/1.0)"   # the source refuses the pipeline's usual browser name
SIZE = 20                                               # the most symbols the source accepts in one request


def parse(doc, keys):
    """{ticker: [price, change, time]} from one answer; stocks without a usable quote are left out."""
    back = {k.replace("/", "-"): k for k in keys}
    out = {}
    for x in doc["spark"].get("result") or []:
        m = ((x.get("response") or [{}])[0] or {}).get("meta") or {}
        p, c, t = m.get("regularMarketPrice"), m.get("regularMarketChangePercent"), m.get("regularMarketTime")
        if x.get("symbol") in back and p and c is not None and t:
            out[back[x["symbol"]]] = [p, round(c / 100, 5), t]
    return out


def batch(keys):
    url = URL + ",".join(urllib.parse.quote(k.replace("/", "-")) for k in keys)
    for i in range(2):
        try:
            return parse(json.loads(subprocess.run(["curl", "-s", "-m", "20", "-A", UA, url], capture_output=True).stdout), keys)
        except Exception:
            time.sleep(1 - i)
    return {}


def update(root):
    ics = os.path.join(root, "data", "ics")
    keys = [r["k"] for r in P.load(ics + "/rankings.json", {"rows": []})["rows"]]
    q = {k: None for k in keys}
    with ThreadPoolExecutor(6) as ex:
        for got in ex.map(batch, [keys[i:i + SIZE] for i in range(0, len(keys), SIZE)]):
            q.update(got)
    P.save(ics + "/quotes.json", {"q": q})              # always rewritten, so the list matches the rankings
    print("stock prices: %d of %d" % (sum(v is not None for v in q.values()), len(keys)))


if __name__ == "__main__":
    update(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
