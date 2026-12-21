"""Analyst estimates and EPS history from Nasdaq's public quote pages, kept for later use, plus Nasdaq statements as the
backup for fundamentals.py. update() is no longer part of the daily run: no score uses estimates since VS-3.0.

state/value_eps.json       {ticker: {"at", "fwd": next 4 quarters' consensus EPS, "ttm": last 4 reported quarters,
                           "sur": [[consensus, actual], ...] last 4 quarters}}
state/value_eps_hist.json  {ticker: {date: fwd}}: a weekly record of the consensus, kept so estimate revisions over
                           30 and 90 days can be measured from our own history as it builds up.
state/value_fund.json      {ticker: {"at": {job: date}, "q": last 4 quarters' statements, "a": last 4 fiscal years,
                           "fc": yearly consensus and 4-week revisions, "rev": quarterly revenue and EPS history
                           (about 3 fiscal years), "qend": {quarter-end date: close} for about 3 years}}

Work is time-boxed so a slow day never delays the holdings update; what is not done is picked up on the next run.
A failed download is retried the next day and keeps the last good numbers; "no data" answers wait a week. After
STOP failed downloads in a row the source is taken to be down and the rest waits for the next run. Errors never stop
the pipeline.
"""
import datetime
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pipeline as P
from ics import cal

REFRESH = {"eps": 7, "fin": 7, "fc": 7, "rev": 14, "hist": 3650}   # days between refreshes per job
KEEP = 300            # trading days of daily prices kept per stock
THREADS = 8
STOP = 16             # failed downloads in a row before giving up for this run
API = "https://api.nasdaq.com/api"


def _sym(k):
    return k.replace("/", ".")


def _num(s):
    """'$1,234' -> 1234.0; '-$5' or '($5)' -> -5.0; '--', 'N/A', '' -> None. Percent strings drop the %."""
    if s is None:
        return None
    s = str(s).strip()
    if s in ("", "--", "N/A", "NA", "-"):
        return None
    neg = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    t = re.sub(r"[^0-9.]", "", s)
    if not t or t == ".":
        return None
    v = float(t)
    return -v if neg else v


def _get(path):
    """Nasdaq JSON 'data'. An empty answer (no data for this stock) is 'no data', not a failed download."""
    for i in range(3):
        r = subprocess.run(["curl", "-s", "-L", "-m", "60", "-A", P.UA, "-H", "Accept: */*", API + path], capture_output=True)
        if r.returncode == 0 and r.stdout:
            try:
                d = json.loads(r.stdout)
            except ValueError:
                d = None
            if isinstance(d, dict) and "data" in d:
                if not d["data"]:
                    raise ValueError("no data")
                return d["data"]
        time.sleep(2 + 2 * i)
    raise RuntimeError("fetch failed: " + path[:60])


# ---- one job per call -----------------------------------------------------------------------------------------------
def j_eps(k):
    rows = _get("/quote/%s/eps" % _sym(k))["earningsPerShare"]
    prev = [r for r in rows if r["type"] == "PreviousQuarter"]
    nxt = [r["consensus"] for r in rows if r["type"] == "UpcomingQuarter"]
    pa = [r["earnings"] for r in prev]
    ttm = round(sum(pa[-4:]), 4) if len(pa) >= 4 and any(pa[-4:]) else None
    fwd = round(sum(nxt[:4]), 4) if len(nxt) >= 4 and any(nxt) else None
    if fwd is None and ttm is None:
        raise ValueError("no estimates")
    sur = [[r["consensus"], r["earnings"]] for r in prev[-4:] if r.get("consensus") not in (None, 0)]
    return {"fwd": fwd, "ttm": ttm, "sur": sur}


def _table(tab):
    """Statement table -> ([period end dates newest first], {row label: [values newest first]})."""
    h = tab.get("headers") or {}
    cols = [c for c in ("value2", "value3", "value4", "value5") if h.get(c)]
    dates = []
    for c in cols:
        try:
            dates.append(datetime.datetime.strptime(h[c].strip(), "%m/%d/%Y").date().isoformat())
        except ValueError:
            dates.append(None)
    rows = {}
    for r in tab.get("rows") or []:
        rows[r["value1"].strip()] = [_num(r.get(c)) for c in cols]
    return dates, rows


INC = {"rev": "Total Revenue", "op": "Operating Income", "ebit": "Earnings Before Interest and Tax",
       "int": "Interest Expense", "ni": "Net Income"}
BAL = {"cash": "Cash and Cash Equivalents", "sti": "Short-Term Investments", "std": "Short-Term Debt / Current Portion of Long-Term Debt",
       "ltd": "Long-Term Debt", "eq": "Total Equity", "ta": "Total Assets"}
CF = {"ocf": "Net Cash Flow-Operating", "capex": "Capital Expenditures", "dep": "Depreciation"}


def _statements(d):
    out = {}
    di, inc = _table(d.get("incomeStatementTable") or {})
    _, bal = _table(d.get("balanceSheetTable") or {})
    _, cf = _table(d.get("cashFlowTable") or {})
    out["d"] = di
    for src, names in ((inc, INC), (bal, BAL), (cf, CF)):
        for key, label in names.items():
            out[key] = src.get(label, [None] * len(di))
    return out


def j_fin(k):
    q = _get("/company/%s/financials?frequency=2" % _sym(k))
    a = _get("/company/%s/financials?frequency=1" % _sym(k))
    if not q or not q.get("incomeStatementTable"):
        raise ValueError("no statements")
    return {"q": _statements(q), "a": _statements(a or {})}


def j_fc(k):
    d = _get("/analyst/%s/earnings-forecast" % _sym(k))
    yr = [[r.get("fiscalEnd"), r.get("consensusEPSForecast"), r.get("noOfEstimates"), r.get("up"), r.get("down")]
          for r in ((d.get("yearlyForecast") or {}).get("rows") or [])]
    qt = [[r.get("fiscalEnd"), r.get("consensusEPSForecast"), r.get("noOfEstimates"), r.get("up"), r.get("down")]
          for r in ((d.get("quarterlyForecast") or {}).get("rows") or [])]
    if not yr and not qt:
        raise ValueError("no estimates")
    return {"yr": yr, "qt": qt}


def j_rev(k):
    t = _get("/company/%s/revenue?limit=1" % _sym(k))["revenueTable"]
    cols = [c for c in ("value2", "value3", "value4") if (t.get("headers") or {}).get(c)]
    out, rev = [], {}
    for r in t.get("rows") or []:
        lab = r["value1"].strip()
        if lab == "Revenue":
            rev = {c: _num((r.get(c) or "").replace("(m)", "")) for c in cols}
        elif lab == "EPS":
            for c in cols:
                m = re.match(r"\s*(-?\$?-?[\d,.]+)\s*\((\d\d/\d\d/\d{4})\)", r.get(c) or "")
                if m:
                    d = datetime.datetime.strptime(m.group(2), "%m/%d/%Y").date().isoformat()
                    out.append([d, _num(m.group(1)), rev.get(c)])
    out.sort()
    if len(out) < 4:
        raise ValueError("no history")
    return out


def j_hist(k):
    """About 3 years of closes, kept only at each calendar quarter end (for the stock's own P/E history)."""
    frm = (datetime.date.today() - datetime.timedelta(days=3 * 366 + 100)).isoformat()
    rows = _get("/quote/%s/historical?assetclass=stocks&fromdate=%s&todate=%s&limit=9999" % (
        _sym(k), frm, datetime.date.today().isoformat()))["tradesTable"]["rows"]
    px = {P.pdate(r["date"]): P.num(r["close"]) for r in rows if P.num(r["close"]) > 0}
    return quarter_ends(px)


def _qkey(d):
    return d[:4] + "Q" + str((int(d[5:7]) - 1) // 3 + 1)


def quarter_ends(px):
    """{date: close} -> {last trading date of each completed calendar quarter: close} (the latest quarter is left out)."""
    out = {}
    for d in sorted(px):
        out[_qkey(d)] = (d, px[d])
    if px:
        out.pop(_qkey(max(px)), None)
    return {d: c for d, c in out.values()}


JOBS = {"eps": j_eps, "fc": j_fc, "rev": j_rev, "hist": j_hist}


def _submit(ex, j):
    f = ex.submit(JOBS[j[0]], j[1])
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
    hist = P.load(D + "/value_eps_hist.json", {})
    fund = P.load(D + "/value_fund.json", {})
    today = datetime.date.today()
    tiso = today.isoformat()
    # what is due: never fetched, or older than its refresh period (oldest first), within the time budget
    def due(k, job):
        at = eps.get(k, {}).get("at") if job == "eps" else (fund.get(k, {}).get("at") or {}).get(job)
        return not at or (today - datetime.date.fromisoformat(at)).days >= REFRESH[job]
    order = ["eps", "fc", "rev", "hist"]
    jobs = sorted(((j, k) for j in order for k in keys if due(k, j)),
                  key=lambda jk: ((eps.get(jk[1], {}).get("at") if jk[0] == "eps" else (fund.get(jk[1], {}).get("at") or {}).get(jk[0])) or ""))
    done = fails = streak = 0
    with ThreadPoolExecutor(THREADS) as ex:
        it = iter(jobs)
        pending = {_submit(ex, j) for j in (next(it, None) for _ in range(THREADS)) if j}
        while pending:
            fut = next(as_completed(pending))
            pending.discard(fut)
            kind, k = fut.job
            try:
                res = fut.result()
                if kind == "eps":
                    eps[k] = dict(res, at=tiso)
                    if res.get("fwd") is not None:
                        hist.setdefault(k, {})[tiso] = res["fwd"]
                else:
                    f = fund.setdefault(k, {})
                    f.setdefault("at", {})[kind] = tiso
                    if kind == "hist":
                        f["qend"] = res
                    else:
                        f[kind] = res
                done += 1
                streak = 0
            except Exception as e:
                fails += 1
                soft = any(w in str(e) for w in ("no estimates", "no statements", "no history", "no prices", "no data"))
                streak = 0 if soft else streak + 1
                wait = (today if soft else today - datetime.timedelta(days=max(1, REFRESH.get(kind, 7)) - 1)).isoformat()
                if kind == "eps":
                    eps[k] = dict({"fwd": None} if soft else eps.get(k) or {"fwd": None}, at=wait, err=str(e)[:60])
                else:
                    fund.setdefault(k, {}).setdefault("at", {})[kind] = wait
                    fund[k].setdefault("err", {})[kind] = str(e)[:60]
            if time.time() - t0 < budget and streak < STOP:
                j = next(it, None)
                if j:
                    pending.add(_submit(ex, j))
    for k, h in px.items():                              # extend quarter-end closes from the daily prices
        if (fund.get(k) or {}).get("qend") is not None:
            fund[k]["qend"].update(quarter_ends(h))
    P.save(D + "/value_eps.json", eps)
    P.save(D + "/value_eps_hist.json", hist)
    P.save(D + "/value_fund.json", fund)
    left = len(jobs) - done - fails
    print("analyst estimates (optional): %d updated, %d failed, %d left for the next run (%ds)" % (done, fails, max(0, left), time.time() - t0))
