"""Price and 1-day price change for every stock in the Stock Rankings, saved with each daily update.

Writes data/ics/quotes.json: {"q": {ticker: [price, change as a fraction, time of last trade (unix seconds)] or null}}.
The site's live feed (api/quotes.js) uses the same source and takes its stock list from this file; the saved prices are
shown when the live feed is not available. That file is display only: never read by any score or ranking.
The same source also gives the daily closes (save_market), benchmark and fund histories, and the 9:00 AM buy prices.
"""
import datetime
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


# ---- closing prices of every US-listed stock (state/market/) -----------------------------------------------------------
def parse_closes(doc, keys, last):
    """{ticker: {date: [close, volume]}} through `last`, the last finished trading day. The source gives the volume of
    the latest session only; for earlier days it is 0, which the liquidity average leaves out."""
    back = {k.replace("/", "-"): k for k in keys}
    day = lambda t, m: datetime.datetime.fromtimestamp(t + m.get("gmtoffset", -18000), datetime.timezone.utc).date().isoformat()
    out = {}
    for x in doc["spark"].get("result") or []:
        r = (x.get("response") or [{}])[0] or {}
        m, k = r.get("meta") or {}, back.get(x.get("symbol"))
        closes = ((r.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
        if not k or not closes:
            continue
        latest = day(m["regularMarketTime"], m) if m.get("regularMarketTime") else ""
        for t, c in zip(r.get("timestamp") or [], closes):
            d = day(t, m)
            if c and d <= last:
                out.setdefault(k, {})[d] = [round(c, 4), (m.get("regularMarketVolume") or 0) if d == latest else 0]
    return out


def save_market(D, keys, back=5):
    """Save the last finished session's closes, and fill any of the `back` latest sessions that were never saved.
    A price already saved is kept. Returns the number of stocks priced, or 0 (nothing saved) if most lookups failed."""
    from ics import cal
    last = P.session_date() or cal.prev_td(P.et_now().date().isoformat())

    def one(b):
        url = URL.replace("range=1d", "range=1mo") + ",".join(urllib.parse.quote(k.replace("/", "-")) for k in b)
        for i in range(2):
            try:
                return parse_closes(json.loads(subprocess.run(["curl", "-s", "-m", "20", "-A", UA, url], capture_output=True).stdout), b, last)
            except Exception:
                time.sleep(1 - i)
        return {}
    got = {}
    with ThreadPoolExecutor(6) as ex:
        for g in ex.map(one, [keys[i:i + SIZE] for i in range(0, len(keys), SIZE)]):
            got.update(g)
    n = sum(last in h for h in got.values())
    if n < len(keys) / 2 or not n:
        return 0
    d, added = last, []
    for _ in range(back):
        path = "%s/market/%s.json" % (D, d)
        if d == last or not os.path.exists(path):
            cur = P.load(path, {})
            if not cur:
                added.append(d)
            for k, h in got.items():
                if d in h:
                    old = cur.get(k)
                    cur[k] = [old[0], old[1] or h[d][1]] if old and old[0] > 0 else h[d]
            P.save(path, cur)
        d = cal.prev_td(d)
    print("closing prices: %d of %d stocks for %s; days added %s" % (n, len(keys), last, sorted(added) or "none"))
    return n


# ---- fund price history (Manager Leaderboard returns) ------------------------------------------------------------------
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d"


def parse_history(doc, last):
    """({date: close}, {date: close with dividends added back}) through `last`, the last finished trading day."""
    r = doc["chart"]["result"][0]
    off, ind = r["meta"].get("gmtoffset", -18000), r["indicators"]
    px, adj = {}, {}
    closes = ind["quote"][0]["close"]
    for t, c, a in zip(r["timestamp"], closes, (ind.get("adjclose") or [{}])[0].get("adjclose") or closes):
        d = datetime.datetime.fromtimestamp(t + off, datetime.timezone.utc).date().isoformat()
        if c and a and d <= last:
            px[d], adj[d] = c, a
    return px, adj


def history(sym, rng="10y"):
    last = P.session_date()
    if not last:                                        # market open: today's bar is not a close yet
        from ics import cal
        last = cal.prev_td(P.et_now().date().isoformat())
    for i in range(2):
        try:
            return parse_history(json.loads(subprocess.run(["curl", "-s", "-m", "20", "-A", UA, CHART % (sym, rng)],
                                                           capture_output=True).stdout), last)
        except Exception:
            time.sleep(1 - i)
    raise RuntimeError("no price history for " + sym)


def ytd(adj):
    """Return since the last close of the previous year, dividends included. None for a fund that started this year."""
    if not adj:
        return None
    last = max(adj)
    base = [d for d in adj if d < last[:4] + "-01-01"]
    return {"ytd": round(adj[last] / adj[max(base)] - 1, 5) if base else None, "asof": last, "since": min(adj)}


def fund_ytd(D):
    """Every run: year-to-date return of each tracked ETF -> state/fundytd.json. A failed lookup keeps the last value."""
    cur = P.load(D + "/fundytd.json", {})

    def one(fid):
        try:
            return fid, ytd(history(fid, "2y")[1])
        except Exception:
            return fid, None
    with ThreadPoolExecutor(6) as ex:
        got = {k: v for k, v in ex.map(one, [f["id"] for f in P.CFG["funds"] if not f.get("themed")] + ["SPY"]) if v}
    cur.update(got)
    P.save(D + "/fundytd.json", cur)
    print("fund YTD returns: %d funds" % len(got))


if __name__ == "__main__":
    update(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
