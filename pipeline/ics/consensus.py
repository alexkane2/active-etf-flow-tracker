"""Consensus score (CA-2.0): which stocks are the most tracked ETFs adding to, with recent trades counting more?

1. For each period (1, 5, 15 and 30 trading days) every tracked ETF gets one vote per stock: +1 if its net trading raised the
   position by at least 5% (or opened it), -1 if it cut it by at least 5% (or sold all of it), 0 otherwise. The change is
   measured against the position before the ETF's first trade in the period. Price moves and investor money are already
   taken out (data.py). Single-theme ETFs never vote.
2. Each period's number is ETFs adding minus ETFs trimming.
3. Score = 40% of the 1-day number + 30% of the 5-day + 20% of the 15-day + 10% of the 30-day.

The periods overlap, so this is what makes recent trades count more: a trade on the latest day is in all four and counts 1.0,
one from 2 to 5 days back 0.6, 6 to 15 days back 0.3, and 16 to 30 days back 0.1. The Value Score plays no part.
"""
from . import cal
from .data import MAX_GAP

VERSION = "CA-2.0"
WINDOWS = (1, 5, 15, 30)
BLEND = {1: 0.4, 5: 0.3, 15: 0.2, 30: 0.1}   # share of each period in the score; shorter periods weigh more
MIN_CHANGE = 0.05         # a position must change by at least 5% to count as adding or trimming


def voters(U, E):
    """Every tracked ETF with a file at most MAX_GAP trading days before E (discretionary, quant and factor alike)."""
    out = []
    for f in U.teams:
        e = U.at(f, E)
        if e and cal.count_between(e.date, E) <= MAX_GAP:
            out.append(f)
    return out


def window(U, by_date, E, n, funds=None):
    """One period, as (votes, changes). changes: {(etf, ticker): how much its trades changed the position it held, 0.08 = +8%;
    None if it held nothing before}, for every trade however small. votes: {ticker: {"add": ETFs adding, "cut": ETFs trimming, "v": {etf: (+1 or -1, trading days since its last
    trade in that direction)}}} for every stock with at least one vote."""
    funds = set(voters(U, E) if funds is None else funds)
    per = {}                                                  # (fund, ticker) -> moves in the period, oldest first
    for d in sorted(cal.back(E, n)):
        for m in by_date.get(d, []):
            if m["f"] in funds and not m["ca"]:
                per.setdefault((m["f"], m["k"]), []).append(m)
    out, chg = {}, {}
    for (f, k), ms in per.items():
        w0 = ms[0]["w0"]
        net = sum(m["pct"] for m in ms)
        opened = any(m["kind"] == "new" for m in ms) and net > 0
        closed = any(m["kind"] == "exit" for m in ms) and net < 0
        rel = net / w0 if w0 > 0 else (1.0 if net > 0 else -1.0 if net < 0 else 0.0)
        chg[(f, k)] = max(rel, -1.0) if w0 > 0 else None
        sign = 1 if (opened or rel >= MIN_CHANGE) else -1 if (closed or rel <= -MIN_CHANGE) else 0
        if not sign:
            continue
        last = max(m["d"] for m in ms if m["pct"] * sign > 0)
        r = out.setdefault(k, {"add": 0, "cut": 0, "v": {}})
        r["add" if sign > 0 else "cut"] += 1
        r["v"][f] = (sign, cal.count_between(last, E))
    return out, chg


def weight(e, k):
    """Share of an ETF's assets in one stock in one holdings file (0.06 = 6%)."""
    return e.us[k][1] / e.aum if e and e.aum and k in e.us else 0.0


def before(U, f, E, n):
    """The ETF's last file before the period starts, or its first file when its history is shorter than the period."""
    return U.at(f, cal.prev_td(cal.back(E, n)[0])) or U.series[f][0]


def scores(U, by_date, E):
    """{ticker: {"s": score, "own": ETFs holding it now, "nf": voting ETFs, "w": {period: [adding, trimming]},
    "v": [[etf, its part of the score, days since its last trade, weight now, [weight before each period],
    [position change from trading in each period, None if it did not trade]], ...]}} for every stock with a vote."""
    funds = voters(U, E)
    got = {n: window(U, by_date, E, n, funds) for n in WINDOWS}
    W, chg = {n: g[0] for n, g in got.items()}, {n: g[1] for n, g in got.items()}
    old = {(f, n): before(U, f, E, n) for f in funds for n in WINDOWS}
    out = {}
    for k in set().union(*W.values()):
        part, age = {}, {}
        for n in WINDOWS:
            for f, (sign, a) in W[n].get(k, {"v": {}})["v"].items():
                part[f] = part.get(f, 0.0) + BLEND[n] * sign
                age[f] = min(a, age.get(f, a))
        own = 0
        for f in funds:
            e = U.at(f, E)
            own += bool(e and k in e.us and e.us[k][0] > 0)
        out[k] = {"s": round(sum(part.values()), 2) + 0.0, "own": own, "nf": len(funds),
                  "w": {n: [W[n][k]["add"], W[n][k]["cut"]] if k in W[n] else [0, 0] for n in WINDOWS},
                  "v": sorted(([f, round(p, 2) + 0.0, age[f], round(weight(U.at(f, E), k), 5),
                               [round(weight(old[f, n], k), 5) for n in WINDOWS],
                               [None if chg[n].get((f, k)) is None else round(chg[n][f, k], 3) for n in WINDOWS]]
                              for f, p in part.items()), key=lambda v: (-v[1], v[2], v[0]))}
    return out


def order(C, k):
    """Sort key of the ranking: highest score first, ties to more holders, then ticker."""
    r = C.get(k) or {"s": 0.0, "own": 0}
    return -r["s"], -r["own"], k


def explain(r):
    return "%d of %d ETFs hold it. ETFs adding minus trimming: %s." % (
        r["own"], r["nf"], ", ".join("%+d over %d day%s" % (a - c, n, "" if n == 1 else "s") for n, (a, c) in r["w"].items()))


def top(C, n=10):
    """The n highest scores above zero."""
    return sorted((k for k, r in C.items() if r["s"] > 0), key=lambda k: order(C, k))[:n]
