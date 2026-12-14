"""Value Score: is this a good time to buy this stock? Each part looks only at the stock itself, on a fixed scale,
not at how it compares with other stocks (100 = best value):

  Price vs earnings  50%  forward P/E (price / next 4 quarters' expected earnings per share; the last 4 reported
                          quarters when there are no estimates). 10x or less = 100, 25x = 50, 40x or more = 0.
                          No expected profit = 0.
  52-week range      25%  where the price sits between its own 52-week low (100) and high (0).
  Recent run-up      25%  its own price change over the last month (21 trading days). Down 20% or more = 100,
                          flat = 50, up 20% or more = 0.

Value Score = weighted average of the parts the stock has data for. No score without earnings data.
Labels: 70 and up "Good value", 40 to 70 "Fair", under 40 "Expensive".
This is not part of the Conviction Score or the tracked strategy.
"""
import json
import os

WEIGHTS = {"pe": 0.50, "off": 0.25, "run": 0.25}
MONTH = 21                 # trading days in a month
YEAR = 252                 # trading days in a year
PE_CHEAP, PE_DEAR = 10.0, 40.0
RUN_FULL = 0.20            # a 20% move in a month takes the run-up part to 0 or 100
LABELS = ((70, "Good value"), (40, "Fair"), (0, "Expensive"))


def clamp(x, a=0.0, b=100.0):
    return a if x < a else b if x > b else x


def label(v):
    for lim, lab in LABELS:
        if v >= lim:
            return lab
    return "Expensive"


def pe_part(pe):
    """Forward P/E on a fixed scale; None (no expected profit) scores 0."""
    if pe is None:
        return 0.0
    return clamp((PE_DEAR - pe) / (PE_DEAR - PE_CHEAP) * 100)


def range_part(px, lo, hi):
    return 50.0 if hi <= lo else clamp((hi - px) / (hi - lo) * 100)


def run_part(run):
    return clamp(50 - run / RUN_FULL * 50)


def metrics(px, eps):
    """px: {date: close}; eps: {"fwd": next-4-quarter EPS estimate} or None. Raw numbers for one stock."""
    days = sorted(px)
    if not days:
        return None
    last = px[days[-1]]
    yr = [px[d] for d in days[-YEAR:]]
    hi, lo = max(yr), min(yr)
    m = {"px": last, "asof": days[-1], "hi": hi, "lo": lo, "off": last / hi - 1 if hi else None, "hist": len(days),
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
    """M: {k: metrics}; sector: function k -> sector name (for the sector median shown beside the P/E).
    Returns {k: row} for stocks with earnings data. Each stock is scored on its own numbers only."""
    has_eps = {k: m for k, m in M.items() if m and m["fwd"] is not None}
    by_sec = {}
    for k, m in has_eps.items():
        if m["pe"]:
            by_sec.setdefault(sector(k), []).append(m["pe"])
    med = {s: sorted(v)[len(v) // 2] for s, v in by_sec.items() if len(v) >= 3}
    out = {}
    for k, m in has_eps.items():
        parts = {"pe": pe_part(m["pe"]), "off": range_part(m["px"], m["lo"], m["hi"]),
                 "run": run_part(m["run"]) if m["run"] is not None else None}
        w = {p: WEIGHTS[p] for p, v in parts.items() if v is not None}
        v = sum(WEIGHTS[p] * parts[p] for p in w) / sum(w.values())
        out[k] = {"vs": round(v, 1), "vl": label(v), "vp": {p: (round(x) if x is not None else None) for p, x in parts.items()},
                  "pe": round(m["pe"], 1) if m["pe"] else None, "pe_sec": round(med[sector(k)], 1) if sector(k) in med else None,
                  "off": round(m["off"], 4) if m["off"] is not None else None, "hi": round(m["hi"], 2), "lo": round(m["lo"], 2),
                  "px": round(m["px"], 2), "run": round(m["run"], 4) if m["run"] is not None else None, "vasof": m["asof"]}
        if m.get("trail"):
            out[k]["pe_t"] = True
    return out


def load_and_score(D, keys, sector):
    """Read state/value_px.json and state/value_eps.json and score the given tickers."""
    px = json.load(open(D + "/value_px.json")) if os.path.exists(D + "/value_px.json") else {}
    eps = json.load(open(D + "/value_eps.json")) if os.path.exists(D + "/value_eps.json") else {}
    M = {k: metrics(px.get(k, {}), eps.get(k)) for k in keys if k in px}
    return scores(M, sector)
