"""The data the Value Score cannot do without, for every ranked stock: daily prices, market value and financial
statements. One main source for all stocks (Yahoo Finance), so companies are compared on like-for-like numbers;
Nasdaq is asked for whatever Yahoo does not have; and the last good copy is kept when neither answers.

state/value_px.json    {ticker: {date: close}}, split-adjusted. The whole history is replaced on every run, so a new
                       stock is complete at once and a later split can never leave old prices unadjusted.
state/value_cap.json   {ticker: {"sh": market value / price, "d": date, "cur": reporting currency}}
state/value_fin.json   {ticker: {"at": date, "src": source, "cur", "fx", "q": quarters, "a": fiscal years, "t": last 12
                       months}}, newest first, in thousands of US dollars. Foreign reports are converted at one current
                       rate: today's market value is what they are compared with, and ratios do not depend on it.
"""
import datetime
import json
import os
import subprocess
import tempfile
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import pipeline as P
import quotes as Q
from ics import cal

HOST = "https://query1.finance.yahoo.com"
REFRESH = 3          # days between looks at a company's statements
KEEP = 300           # trading days of prices kept
THREADS = 6
FIELDS = {"rev": ["TotalRevenue"], "op": ["OperatingIncome"], "ebit": ["EBIT"], "pre": ["PretaxIncome"], "int": ["InterestExpense"],
          "ni": ["NetIncome", "NetIncomeCommonStockholders"], "cash": ["CashCashEquivalentsAndShortTermInvestments", "CashAndCashEquivalents"],
          "std": ["CurrentDebt"], "ltd": ["LongTermDebt"], "debt": ["TotalDebt"], "lease": ["CapitalLeaseObligations"], "shares": ["OrdinarySharesNumber"], "eq": ["StockholdersEquity"], "ta": ["TotalAssets"],
          "ocf": ["OperatingCashFlow", "CashFlowFromContinuingOperatingActivities"], "fcf": ["FreeCashFlow"],
          "capex": ["CapitalExpenditure"], "dep": ["ReconciledDepreciation", "DepreciationAndAmortization"]}


def sym(k):
    return k.replace("/", "-")


def _curl(url, *extra):
    r = subprocess.run(["curl", "-s", "-m", "25", "-A", Q.UA, *extra, url], capture_output=True)
    return json.loads(r.stdout)


# ---- prices ------------------------------------------------------------------------------------------------------------
def prices(keys):
    """{ticker: {date: close}} for about 14 months, 20 stocks per request. A stock that got no answer is left out."""
    last = P.session_date() or cal.prev_td(P.et_now().date().isoformat())

    def one(b):
        url = Q.URL.replace("range=1d", "range=2y") + ",".join(urllib.parse.quote(sym(k)) for k in b)
        for i in range(3):
            try:
                return {k: {d: v[0] for d, v in sorted(h.items())[-KEEP:]} for k, h in Q.parse_closes(_curl(url), b, last).items()}
            except Exception:
                time.sleep(1 + i)
        return {}
    out = {}
    with ThreadPoolExecutor(THREADS) as ex:
        for g in ex.map(one, [keys[i:i + Q.SIZE] for i in range(0, len(keys), Q.SIZE)]):
            out.update(g)
    return out


# ---- market value ------------------------------------------------------------------------------------------------------
def caps(keys, size=100):
    """{ticker: {"cap", "px", "cur"}} from the quote feed, which wants a session cookie and its matching code."""
    back = {sym(k): k for k in keys}
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        jar = tmp + "/c"
        for i in range(3):
            subprocess.run(["curl", "-s", "-m", "20", "-c", jar, "-A", Q.UA, "-o", "/dev/null", "https://fc.yahoo.com/"], capture_output=True)
            code = subprocess.run(["curl", "-s", "-m", "20", "-b", jar, "-A", Q.UA, HOST + "/v1/test/getcrumb"], capture_output=True).stdout.decode()
            if code and len(code) < 40 and " " not in code:
                break
            time.sleep(2 + i)
        else:
            return out
        for i in range(0, len(keys), size):
            url = HOST + "/v7/finance/quote?crumb=%s&symbols=%s" % (
                urllib.parse.quote(code, safe=""), ",".join(urllib.parse.quote(sym(k)) for k in keys[i:i + size]))
            for t in range(3):
                try:
                    for x in _curl(url, "-b", jar)["quoteResponse"]["result"]:
                        k = back.get(x.get("symbol"))
                        if k and x.get("marketCap") and x.get("regularMarketPrice"):
                            out[k] = {"cap": x["marketCap"], "px": x["regularMarketPrice"], "cur": x.get("financialCurrency")}
                    break
                except Exception:
                    time.sleep(1 + t)
    return out


# ---- statements --------------------------------------------------------------------------------------------------------
def parse_statements(doc, rate):
    """Yahoo time series -> {"q", "a", "t", "cur", "fx"}; rate(currency) gives dollars per unit. None without any report."""
    raw, cur = {}, None
    for x in (doc.get("timeseries") or {}).get("result") or []:
        t = x["meta"]["type"][0]
        for z in x.get(t) or []:
            if z and (z.get("reportedValue") or {}).get("raw") is not None:
                raw.setdefault(t, {})[z["asOfDate"]] = (float(z["reportedValue"]["raw"]), z.get("currencyCode") or "USD")
    dates = [(d, c) for s in raw.values() for d, (_, c) in s.items()]
    if not dates:
        return None
    cur = max(dates)[1]
    fx = rate(cur)
    out = {"cur": cur, "fx": fx}
    for part, prefix, n in (("q", "quarterly", 5), ("a", "annual", 4), ("t", "trailing", 1)):
        get = lambda key, d: next((raw[prefix + f][d][0] for f in FIELDS[key]
                                   if d in raw.get(prefix + f, {}) and raw[prefix + f][d][1] == cur), None)
        ds = sorted({d for f in ("NetIncome", "OperatingCashFlow", "TotalRevenue", "FreeCashFlow") for d in raw.get(prefix + f, {})}, reverse=True)[:n]
        rows = []
        for d in ds:
            r = {key: get(key, d) for key in FIELDS}
            if r["ocf"] is not None:                        # spending can only lower it, whatever sign it was filed with
                r["fcf"] = r["ocf"] + min(r["capex"] or 0, 0)
            if r["ebit"] is None:
                r["ebit"] = r["pre"] + (r["int"] or 0) if r["pre"] is not None else r["op"]
            if r["std"] is None and r["ltd"] is None and r["debt"] is not None:
                r["ltd"] = max(0.0, r["debt"] - (r["lease"] or 0))    # rent commitments are not borrowing
            rows.append(r)
        keep = [k for k in FIELDS if k not in ("pre", "debt", "lease", "shares")]
        out[part] = dict({"d": ds}, **{k: [None if r[k] is None else round(r[k] * fx / 1000, 1) for r in rows] for k in keep})
        if part == "q":
            out["shares"] = next((r["shares"] for r in rows if r["shares"]), None)
    return out if out["q"]["d"] or out["a"]["d"] else None


_fx = {"USD": 1.0}


def rate(cur):
    """Dollars for one unit of a currency."""
    if cur not in _fx:                                  # quoted as units per dollar, which keeps small currencies precise
        per = _curl(HOST + "/v8/finance/chart/%s=X?range=5d&interval=1d" % cur)["chart"]["result"][0]["meta"]["regularMarketPrice"]
        if not per or per <= 0:
            raise RuntimeError("no exchange rate for " + cur)
        _fx[cur] = 1 / per
    return _fx[cur]


def statements(k):
    now = int(time.time())
    types = ",".join(p + f for p in ("quarterly", "annual", "trailing") for fs in FIELDS.values() for f in fs)
    url = HOST + "/ws/fundamentals-timeseries/v1/finance/timeseries/%s?type=%s&period1=%d&period2=%d" % (
        urllib.parse.quote(sym(k)), types, now - 5 * 366 * 86400, now)
    err = None
    for i in range(3):
        try:
            return parse_statements(_curl(url), rate)
        except Exception as e:
            err = e
            time.sleep(1 + 2 * i)
    raise RuntimeError("fetch failed: %s" % str(err)[:40])


def usable(f):
    """Enough to score: a full year of cash flow, or of profit (all that banks report)."""
    from ics import value
    return bool(f) and (value.year_total(f, "fcf") is not None or value.year_total(f, "ni") is not None)


# ---- the update --------------------------------------------------------------------------------------------------------
def ranked(root):
    return [r["k"] for r in json.load(open(os.path.join(root, "data", "ics", "rankings.json")))["rows"]]


def missing(D, root):
    """Ranked stocks never looked up."""
    fin = P.load(D + "/value_fin.json", {})
    return [k for k in ranked(root) if k not in fin and k not in (P.load(D + "/value_none.json", {}))]


def update(D, root, budget=240, only=None):
    t0 = time.time()
    keys = only or ranked(root)
    today = datetime.date.today()
    px, cap, fin = (P.load("%s/value_%s.json" % (D, n), {}) for n in ("px", "cap", "fin"))
    got = prices(keys)
    for k, h in got.items():
        if len(h) >= min(len(px.get(k, {})), 5):
            px[k] = h
    P.save(D + "/value_px.json", px)
    c = caps(keys)
    for k, x in c.items():
        cap[k] = {"sh": round(x["cap"] / x["px"], 1), "d": today.isoformat(), "cur": x["cur"]}
    P.save(D + "/value_cap.json", cap)
    # statements: companies with nothing usable first, then the oldest copies, inside the time budget
    age = lambda k: (today - datetime.date.fromisoformat(fin[k]["at"])).days if fin.get(k, {}).get("at") else 9999
    todo = sorted((k for k in keys if age(k) >= REFRESH or (not usable(fin.get(k)) and age(k) >= 1)), key=lambda k: (usable(fin.get(k)), -age(k)))
    done, failed, left = 0, [], 0
    none = P.load(D + "/value_none.json", {})            # nobody publishes these: asked again every REFRESH days
    todo = [k for k in todo if k not in none or (today - datetime.date.fromisoformat(none[k])).days >= REFRESH]

    def one(k):
        if time.time() - t0 > budget:
            return k, None, "left"
        try:
            f = statements(k)
            if usable(f):
                return k, dict(f, src="Yahoo Finance"), None
        except Exception:
            f = None
        try:
            import valuedata as V
            n = V.j_fin(k)
            for p in (n["q"], n["a"]):
                p["fcf"] = [None if o is None else o + (c or 0) for o, c in zip(p["ocf"], p["capex"])]
            if usable(n):
                return k, dict(n, src="Nasdaq"), None
        except Exception:
            pass
        return k, f and dict(f, src="Yahoo Finance"), "no full year of statements" if f else "no answer"
    with ThreadPoolExecutor(THREADS) as ex:
        for k, f, err in ex.map(one, todo):
            if err == "left":
                left += 1
            elif f and (not err or not usable(fin.get(k))):
                fin[k] = dict(f, at=today.isoformat())
                done += 1
            if err and err != "left" and not usable(fin.get(k)):
                failed.append(k)
                none[k] = today.isoformat()
            elif not err:
                none.pop(k, None)
    P.save(D + "/value_fin.json", fin)
    P.save(D + "/value_none.json", none)
    n = len(keys)
    print("value data: prices %d/%d, market values %d/%d, statements %d/%d usable (%d refreshed, %d left for the next run) in %ds" % (
        sum(bool(px.get(k)) for k in keys), n, sum(k in cap for k in keys), n, sum(usable(fin.get(k)) for k in keys), n, done, left, time.time() - t0))
    if len(got) < .9 * n or len(c) < .9 * n:
        print("  FAIL value data: only %d prices and %d market values answered today; saved copies used for the rest" % (len(got), len(c)))
    if failed:
        print("  no usable statements:", " ".join(failed))
