"""Consensus Accumulation (CA-1.1): which stocks are most of the tracked ETFs holding and still adding to?

For one period of N trading days, every tracked ETF votes (single-theme ETFs never do; see data.py):

  * Each ETF's net trading in the stock over the period is compared with the position it had before its first trade in the
    period. It is an adder if it raised the position by at least 5% (or opened it), a trimmer if it cut it by at least 5%
    (or sold all of it). Smaller changes are housekeeping and do not count. Price moves and investor money are already
    taken out (data.py).
  * Recent decisions count more: a vote is worth 0.5 ** (age / half_life), where age is how many trading days ago the ETF
    last traded in that direction and half_life is half the period (1 day: every trade counts 1; 5 days: a trade 4 days
    ago counts 0.33; 15 and 30 days: the oldest trades count about 0.25).
  * Score = 100 x (weighted adders - weighted trimmers) / all tracked ETFs with a recent file.
    That equals ownership (share of ETFs that hold it) x net share of those holders adding, so a stock most ETFs
    own and keep buying ranks first, and one bought by a few rarely does.

The Value Score is shown beside it and never changes it.
"""
from . import cal
from .data import MAX_GAP

VERSION = "CA-1.1"
WINDOWS = (1, 5, 15, 30)
RANK_WINDOW = 15          # the Consensus 10 uses the 15-day score
MIN_CHANGE = 0.05         # a position must change by at least 5% to count as adding or trimming


def half_life(n):
    return max(1.0, n / 2.0)


def voters(U, E):
    """Every tracked ETF with a file at most MAX_GAP trading days before E (discretionary, quant and factor alike)."""
    out = []
    for f in U.teams:
        e = U.at(f, E)
        if e and cal.count_between(e.date, E) <= MAX_GAP:
            out.append(f)
    return out


def window(U, by_date, E, n, funds=None):
    """{ticker: {"s": score, "own": holders now, "add": adders, "cut": trimmers, "wa": weighted adders,
    "wc": weighted trimmers, "nf": voting ETFs, "v": [[etf, +1/-1, weight, age], ...]}} for stocks any voter traded."""
    funds = set(voters(U, E) if funds is None else funds)
    nf = len(funds)
    days = cal.back(E, n)
    dayset = set(days)
    H = half_life(n)
    per = {}                                                  # (fund, ticker) -> moves in the period, oldest first
    for d in days:
        for m in by_date.get(d, []):
            if m["f"] in funds and not m["ca"] and d in dayset:
                per.setdefault((m["f"], m["k"]), []).append(m)
    out = {}
    for (f, k), ms in per.items():
        ms.sort(key=lambda m: m["d"])
        w0 = ms[0]["w0"]
        net = sum(m["pct"] for m in ms)
        opened = any(m["kind"] == "new" for m in ms) and net > 0
        closed = any(m["kind"] == "exit" for m in ms) and net < 0
        rel = net / w0 if w0 > 0 else (1.0 if net > 0 else -1.0 if net < 0 else 0.0)
        sign = 1 if (opened or rel >= MIN_CHANGE) else -1 if (closed or rel <= -MIN_CHANGE) else 0
        if not sign:
            continue
        last = max(m["d"] for m in ms if m["pct"] * sign > 0 or m["kind"] in (("new",) if sign > 0 else ("exit",)))
        age = cal.count_between(last, E)
        wt = 0.5 ** (age / H)
        r = out.setdefault(k, {"add": 0, "cut": 0, "wa": 0.0, "wc": 0.0, "v": []})
        if sign > 0:
            r["add"] += 1; r["wa"] += wt
        else:
            r["cut"] += 1; r["wc"] += wt
        r["v"].append([f, sign, round(wt, 3), age])
    for k, r in out.items():
        own = 0
        for f in funds:
            e = U.at(f, E)
            if e and k in e.us and e.us[k][0] > 0:
                own += 1
        r["own"] = own
        r["nf"] = nf
        r["s"] = round(100.0 * (r["wa"] - r["wc"]) / nf, 2) if nf else 0.0
        r["wa"], r["wc"] = round(r["wa"], 3), round(r["wc"], 3)
        r["v"].sort(key=lambda v: (-v[1], v[3], v[0]))
    return out


def all_windows(U, by_date, E, windows=WINDOWS):
    funds = voters(U, E)
    return {n: window(U, by_date, E, n, funds) for n in windows}


def order(W, k, win=RANK_WINDOW):
    """Sort key of the ranking: highest score first, ties to more holders, then ticker. No votes in the period = 0."""
    r = W[win].get(k) or {"s": 0.0, "own": 0}
    return -r["s"], -r["own"], k


def explain(r, win=RANK_WINDOW):
    return "%d of %d ETFs hold it; %d added and %d trimmed over %d trading days." % (r["own"], r["nf"], r["add"], r["cut"], win)


def top(W, n=10, win=RANK_WINDOW):
    """The n highest scores for the ranking period; ties go to more holders, then ticker."""
    w = W[win]
    keys = [k for k, r in w.items() if r["s"] > 0]
    return sorted(keys, key=lambda k: order(W, k, win))[:n]
