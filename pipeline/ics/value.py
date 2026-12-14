"""Value Score: is this a good price to buy right now, from a value investor's point of view?

Three plain parts, each ranked 0..100 against the other stocks in the Stock Rankings (100 = best value):

  Price vs earnings  50%  forward P/E (price / next 4 quarters' expected earnings per share), ranked against the
                          same sector. No expected profit scores 0. With no estimates, the last 4 reported quarters.
  Off the high       25%  how far the price is below its 52-week high. Farther below ranks higher.
  Recent run-up      25%  price change over the last month (21 trading days). A bigger jump ranks lower.

Value Score = weighted average of the parts the stock has data for. No score without earnings data.
Labels: 70 and up "Good value", 40 to 70 "Fair", under 40 "Expensive".
This is not part of the Conviction Score or the tracked strategy.
"""
import json
import os

WEIGHTS = {"pe": 0.50, "off": 0.25, "run": 0.25}
MONTH = 21                 # trading days in a month
YEAR = 252                 # trading days in a year
MIN_SECTOR = 8             # fewer profitable sector peers than this: rank P/E against all stocks instead
LABELS = ((70, "Good value"), (40, "Fair"), (0, "Expensive"))


def label(v):
    for lim, lab in LABELS:
        if v >= lim:
            return lab
    return "Expensive"


def pct_rank(vals, better_low=True):
    """{k: x} -> {k: 0..100} where 100 is the best value. Ties share the average rank."""
    items = sorted(vals.items(), key=lambda kv: kv[1], reverse=better_low)   # worst first
    n = len(items)
    if n == 1:
        return {items[0][0]: 50.0}
    out, i = {}, 0
    while i < n:
        j = i
        while j + 1 < n and items[j + 1][1] == items[i][1]:
            j += 1
        r = (i + j) / 2 / (n - 1) * 100
        for t in range(i, j + 1):
            out[items[t][0]] = r
        i = j + 1
    return out


def metrics(px, eps):
    """px: {date: close}; eps: {"fwd": next-4-quarter EPS estimate} or None. Raw numbers for one stock."""
    days = sorted(px)
    if not days:
        return None
    last = px[days[-1]]
    yr = [px[d] for d in days[-YEAR:]]
    hi = max(yr)
    m = {"px": last, "asof": days[-1], "hi": hi, "off": last / hi - 1 if hi else None, "hist": len(days),
         "run": last / px[days[-1 - MONTH]] - 1 if len(days) > MONTH and px[days[-1 - MONTH]] else None,
         "fwd": None, "pe": None}
    if eps:                                  # next 4 quarters' estimate; last 4 reported quarters when there is none
        e = eps.get("fwd") if eps.get("fwd") is not None else eps.get("ttm")
        if e is not None:
            m["fwd"] = e
            m["trail"] = eps.get("fwd") is None
            m["pe"] = last / e if e > 0 else None
    return m


def scores(M, sector):
    """M: {k: metrics}; sector: function k -> sector name. Returns {k: row} for stocks with earnings data."""
    has_eps = {k: m for k, m in M.items() if m and m["fwd"] is not None}
    pos = {k: m["pe"] for k, m in has_eps.items() if m["pe"]}
    by_sec = {}
    for k in pos:
        by_sec.setdefault(sector(k), {})[k] = pos[k]
    all_rank = pct_rank(pos)
    pe_rank, med = {}, {}
    for s, vals in by_sec.items():
        r = pct_rank(vals) if len(vals) >= MIN_SECTOR else {k: all_rank[k] for k in vals}
        pe_rank.update(r)
        v = sorted(vals.values())
        med[s] = v[len(v) // 2]
    off = pct_rank({k: m["off"] for k, m in has_eps.items() if m["off"] is not None}, better_low=True)
    run = pct_rank({k: m["run"] for k, m in has_eps.items() if m["run"] is not None}, better_low=True)
    out = {}
    for k, m in has_eps.items():
        parts = {"pe": pe_rank.get(k, 0.0), "off": off.get(k), "run": run.get(k)}
        w = {p: WEIGHTS[p] for p, v in parts.items() if v is not None}
        v = sum(WEIGHTS[p] * parts[p] for p in w) / sum(w.values())
        out[k] = {"vs": round(v, 1), "vl": label(v), "vp": {p: (round(x) if x is not None else None) for p, x in parts.items()},
                  "pe": round(m["pe"], 1) if m["pe"] else None, "pe_sec": round(med[sector(k)], 1) if sector(k) in med else None,
                  "off": round(m["off"], 4) if m["off"] is not None else None,
                  "run": round(m["run"], 4) if m["run"] is not None else None, "vasof": m["asof"]}
        if m.get("trail"):
            out[k]["pe_t"] = True
    return out


def load_and_score(D, keys, sector):
    """Read state/value_px.json and state/value_eps.json and score the given tickers."""
    px = json.load(open(D + "/value_px.json")) if os.path.exists(D + "/value_px.json") else {}
    eps = json.load(open(D + "/value_eps.json")) if os.path.exists(D + "/value_eps.json") else {}
    M = {k: metrics(px.get(k, {}), eps.get(k)) for k in keys if k in px}
    return scores(M, sector)
