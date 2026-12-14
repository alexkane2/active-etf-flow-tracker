"""Data for the Value Score (see ics/value.py), refreshed by run_daily.py.

state/value_px.json   {ticker: {date: close}}, about one year. Backfilled once per stock from Nasdaq's price history,
                      then extended each day from the closing prices the main fetch already saves in state/market/.
state/value_eps.json  {ticker: {"at": date fetched, "fwd": next 4 quarters' consensus EPS, "ttm": last 4 quarters'
                      reported EPS}} from Nasdaq, refreshed weekly per stock.

Tickers are the ones in the last Stock Rankings (data/ics/rankings.json). Work is time-boxed so a slow day never
delays the holdings update; whatever is not done is picked up on the next run. Errors never stop the pipeline.
"""
import datetime
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pipeline as P
from ics import cal

EPS_DAYS = 7          # refresh earnings estimates once a week per stock
KEEP = 300            # trading days of prices kept per stock
THREADS = 8


def _eps(k):
    rows = json.loads(P.get("https://api.nasdaq.com/api/quote/%s/eps" % k.replace("/", ".")))["data"]["earningsPerShare"]
    prev = [r["earnings"] for r in rows if r["type"] == "PreviousQuarter"]
    nxt = [r["consensus"] for r in rows if r["type"] == "UpcomingQuarter"]
    ttm = round(sum(prev[-4:]), 4) if len(prev) >= 4 and any(prev[-4:]) else None
    fwd = round(sum(nxt[:4]), 4) if len(nxt) >= 4 and any(nxt) else None
    if fwd is None and ttm is None:
        raise ValueError("no estimates")
    return {"at": datetime.date.today().isoformat(), "fwd": fwd, "ttm": ttm}


def _history(k):
    frm = (datetime.date.today() - datetime.timedelta(days=430)).isoformat()
    url = "https://api.nasdaq.com/api/quote/%s/historical?assetclass=stocks&fromdate=%s&todate=%s&limit=9999" % (
        k.replace("/", "."), frm, datetime.date.today().isoformat())
    rows = json.loads(P.get(url))["data"]["tradesTable"]["rows"]
    last = P.session_date() or cal.prev_td(datetime.date.today().isoformat())   # never keep a partial day
    out = {P.pdate(r["date"]): P.num(r["close"]) for r in rows if P.num(r["close"]) > 0}
    return {d: c for d, c in out.items() if d <= last}


def _submit(ex, j):
    f = ex.submit(_history if j[0] == "px" else _eps, j[1])
    f.job = j
    return f


def update(D, root, budget=180):
    t0 = time.time()
    try:
        keys = [r["k"] for r in json.load(open(os.path.join(root, "data", "ics", "rankings.json")))["rows"]]
    except Exception as e:
        print("value data: no rankings yet (%s)" % str(e)[:40])
        return
    us = P.load(D + "/us.json", {})
    keys = [k for k in keys if k in us]
    px = P.load(D + "/value_px.json", {})
    eps = P.load(D + "/value_eps.json", {})
    # 1. daily closes from the market files the main fetch saves (free, no extra requests)
    mdir = D + "/market"
    mfiles = sorted(x[:10] for x in os.listdir(mdir)) if os.path.isdir(mdir) else []
    for d in mfiles:
        mk = None
        for k in keys:
            h = px.get(k)
            if h and d > max(h):
                mk = mk if mk is not None else P.load("%s/%s.json" % (mdir, d), {})
                if k in mk and mk[k][0] > 0:
                    h[d] = mk[k][0]
    # 2. backfill missing histories, then refresh the oldest earnings estimates, within the time budget
    today = datetime.date.today()
    nopx = eps.setdefault("_nopx", {})                     # tickers with no price history: retried after a week
    recent = lambda d: d and (today - datetime.date.fromisoformat(d)).days < EPS_DAYS
    need_px = [k for k in keys if not px.get(k) and not recent(nopx.get(k))]
    old = lambda k: eps.get(k, {}).get("at", "")
    need_eps = sorted((k for k in keys if not old(k) or (today - datetime.date.fromisoformat(old(k))).days >= EPS_DAYS), key=old)
    jobs = [("px", k) for k in need_px] + [("eps", k) for k in need_eps]
    done = fails = 0
    with ThreadPoolExecutor(THREADS) as ex:
        pending = set()
        it = iter(jobs)
        for _ in range(THREADS):
            j = next(it, None)
            if j:
                pending.add(_submit(ex, j))
        while pending:
            fut = next(as_completed(pending))
            pending.discard(fut)
            kind, k = fut.job
            try:
                res = fut.result()
                if kind == "px":
                    if res:
                        px[k] = res
                        nopx.pop(k, None)
                    else:
                        nopx[k] = today.isoformat()
                else:
                    eps[k] = res
                done += 1
            except Exception as e:
                fails += 1
                # "no estimates" waits a week; a failed download is retried on the next day's runs
                wait = today if "no estimates" in str(e) else today - datetime.timedelta(days=EPS_DAYS - 1)
                if kind == "px":
                    nopx[k] = wait.isoformat()
                else:
                    eps[k] = {"at": wait.isoformat(), "fwd": None, "err": str(e)[:60]}
            if time.time() - t0 < budget:
                j = next(it, None)
                if j:
                    pending.add(_submit(ex, j))
    for k, h in px.items():
        if len(h) > KEEP:
            px[k] = {d: h[d] for d in sorted(h)[-KEEP:]}
    P.save(D + "/value_px.json", px)
    P.save(D + "/value_eps.json", eps)
    left = len(jobs) - done - fails
    print("value data: %d updated, %d failed, %d left for the next run (%ds)" % (done, fails, max(0, left), time.time() - t0))
