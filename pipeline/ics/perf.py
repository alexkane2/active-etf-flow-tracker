"""Strategy performance engine: hypothetical $10,000 portfolios rebalanced weekly from the stored, immutable weekly
recommendations, compared with SPY.

Execution assumptions: the signal is available on the morning of the rebalance day; trades fill at that day's close
(the first close after the signal; opening prices are not collected). Equal weight, 10 bp cost per side on traded value.
Returns are price returns for every portfolio and for SPY alike (dividends are not yet collected for either side).
"""
import math
from statistics import mean, pstdev

from . import cal
from .quality import bench_px

COST = 0.001
START = 10000.0


def simulate(U, bench, weeks, sid, last_day, fills=None):
    """weeks: list of weekly records (dicts with R and strategies). Returns daily values and trade log.

    fills: {R: {"prices": {ticker: price}}}: prices captured at 9:00 AM Central on buy day R. Trades on R use them;
    without them (or for a missing ticker) the close of R is used. fills[R]["switch"] = {picks, prices, local}: a second change
    of list later that day (state/switch/R.json). Each day is then valued at its close.
    """
    reb = {w["R"]: w for w in weeks}
    fills = fills or {}
    if not weeks:
        return None
    first = weeks[0]["R"]
    days, d = [], first
    while d <= last_day:
        days.append(d)
        d = cal.next_td(d)
    cash, sh = START, {}
    lastpx = {}
    vals, log = [], []
    costs = 0.0

    def px(k, d):
        p = U.price(k, d, 5) if k != "SPY" else bench_px(bench, "SPY", d)
        if p:
            lastpx[k] = p
        return p or lastpx.get(k)

    for d in days:
        if d in reb:
            w = reb[d]
            picks = w["strategies"].get(sid)
            if picks is not None:
                todo = [(picks, fills.get(d) or {})]
                extra = (fills.get(d) or {}).get("switch")
                if extra and sid == "C":                     # a second change of list later the same day
                    todo.append((extra["picks"], extra))
                for n_trade, (picks, fill) in enumerate(todo):
                    fp = fill.get("prices", {})

                    def tp(k):
                        return fp.get(k) or px(k, d)
                    val = cash + sum(n * (tp(k) or 0) for k, n in sh.items())
                    if log:                                  # what the list being replaced is worth at this trade
                        log[-1].update(out={k: round(tp(k), 4) for k in sh if tp(k)}, out_day=d, out_at=fill.get("local") or "close")
                    before = val
                    cur = {k: n * (tp(k) or 0) / val for k, n in sh.items()} if val else {}
                    good = [k for k in picks if tp(k)]
                    tgt = {k: 1.0 / (len(picks) if sid == "SPY" else 10) for k in good}
                    turn = sum(abs(tgt.get(k, 0) - cur.get(k, 0)) for k in set(tgt) | set(cur)) / 2
                    c = COST * turn * 2 * val
                    costs += c
                    val -= c
                    sh = {k: tgt[k] * val / tp(k) for k in good}
                    cash = val - sum(n * tp(k) for k, n in sh.items())
                    log.append({"R": d, "picks": good, "missing": [k for k in picks if k not in good], "turnover": round(turn, 3),
                                "cost": round(c, 2), "recon": w.get("reconstructed", False),
                                **({"one_off": True} if w.get("one_off") or n_trade else {}),
                                "at": fill.get("local") or "close",
                                "value": round(before, 2), "prices": {k: round(tp(k), 4) for k in good}})
        v = cash + sum(n * (px(k, d) or 0) for k, n in sh.items())
        vals.append([d, round(v, 2)])
    if log:                                                  # the current list, at the last close
        log[-1].update(out={k: round(px(k, days[-1]), 4) for k in sh if px(k, days[-1])}, out_day=days[-1], out_at="close")
    return {"values": vals, "log": log, "costs": round(costs, 2)}


def weekly(sim, spy, name=lambda k: k):
    """Week by week, from one weekly buy to the next (normally Tuesday 9:00 AM to Tuesday 9:00 AM, 5 trading days); the latest
    week runs to the last close. Portfolio returns are measured just before each trade, so a week carries its own trading
    costs and the weeks compound to the total return. Each stock runs from the price it was bought at to the price when
    its list was replaced. A list changed during the week (one-off or switch) gives that week a second list."""
    if not sim or not spy or not sim["log"]:
        return []
    starts = [i for i, L in enumerate(sim["log"]) if not L.get("one_off")]
    spy_at = {L["R"]: L["value"] for L in reversed(spy["log"])}
    out = []
    for i, j in zip(starts, starts[1:] + [None]):
        a, b = sim["log"][i], sim["log"][j] if j is not None else None
        end = b["R"] if b else sim["values"][-1][0]
        v1, s1 = (b["value"], spy_at[end]) if b else (sim["values"][-1][1], spy["values"][-1][1])
        lists = []
        for L in sim["log"][i:j]:
            rows = [{"k": k, "n": name(k), "rank": n + 1, "in": L["prices"][k], "out": L["out"].get(k),
                     "ret": round(L["out"][k] / L["prices"][k] - 1, 5) if L["out"].get(k) else None} for n, k in enumerate(L["picks"])]
            lists.append({"from": L["R"], "at": L["at"], "to": L["out_day"], "to_at": L["out_at"], "rows": rows})
        out.append({"R": a["R"], "end": end, "open": b is None, "days": cal.count_between(a["R"], end) + (b is None),
                    "C": round(v1 / a["value"] - 1, 5), "SPY": round(s1 / spy_at[a["R"]] - 1, 5), "lists": lists})
    return out


def stats(sim, spy, U, bench):
    if not sim or len(sim["values"]) < 2:
        return {}
    v = [START] + [x[1] for x in sim["values"]]           # from the $10,000 put in at 9:00 AM on the first buy day
    rets = [b / a - 1 for a, b in zip(v, v[1:])]
    n = len(rets)
    tot = v[-1] / v[0] - 1
    spy_tot = spy["values"][-1][1] / START - 1
    peak, mdd = v[0], 0.0
    for x in v:
        peak = max(peak, x)
        mdd = min(mdd, x / peak - 1)
    sd = pstdev(rets) if n > 1 else 0.0
    dn = [r for r in rets if r < 0]
    sdd = math.sqrt(sum(r * r for r in dn) / n) if dn else 0.0
    enough = n >= 60
    out = {"value": round(v[-1], 2), "total": round(tot, 4), "excess": round(tot - spy_tot, 4), "maxdd": round(mdd, 4),
           "days": n, "costs": sim["costs"],
           "ann": round((1 + tot) ** (252 / n) - 1, 4) if enough else None,
           "vol": round(sd * math.sqrt(252), 4) if enough else None,
           "sharpe": round(mean(rets) / sd * math.sqrt(252), 2) if enough and sd else None,
           "sortino": round(mean(rets) / sdd * math.sqrt(252), 2) if enough and sdd else None}
    # weekly results versus SPY, and how often each pick beat SPY over its week
    logs = sim["log"]
    wk = weekly(sim, spy)
    win = sum(w["C"] > w["SPY"] for w in wk)
    lose = len(wk) - win
    beat = tot_picks = 0
    turns = []
    for i, L in enumerate(logs):
        a = L["R"]
        b = logs[i + 1]["R"] if i + 1 < len(logs) else sim["values"][-1][0]
        if b <= a:
            continue
        if i:
            turns.append(L["turnover"])
        s0, s1 = bench_px(bench, "SPY", a), bench_px(bench, "SPY", b)
        for k in L["picks"]:
            p0, p1 = U.price(k, a, 5), U.price(k, b, 5)
            if p0 and p1 and s0 and s1:
                tot_picks += 1
                beat += (p1 / p0) > (s1 / s0)
    out.update(weeks_beat=win, weeks_lag=lose, turnover=round(mean(turns), 3) if turns else None,
               pick_hit=round(beat / tot_picks, 3) if tot_picks else None, picks_scored=tot_picks)
    return out


def ic_table(U, bench, weekly, horizons=(5, 20)):
    """Walk-forward check of each scoring component: rank correlation between the component at each weekly signal
    date and the stocks' later excess return over SPY. First half of weeks = in-sample, second half = out-of-sample."""
    rows = {}
    for w in weekly:
        sig = w.get("signal") or {}
        R = w["R"]
        for h in horizons:
            end = cal.add(R, h)
            if end > (U.dates[-1] if U.dates else R):
                continue
            s0, s1 = bench_px(bench, "SPY", R), bench_px(bench, "SPY", end)
            if not (s0 and s1):
                continue
            xs = {}
            for k, comps in sig.items():
                p0, p1 = U.price(k, R, 3), U.price(k, end, 3)
                if p0 and p1:
                    xs[k] = (p1 / p0) - (s1 / s0)
            if len(xs) < 15:
                continue
            for c in ("comp", "cons", "size", "pers", "conv", "entry", "favor"):
                pairs = [(sig[k].get(c), xs[k]) for k in xs if sig[k].get(c) is not None]
                if len(pairs) < 15:
                    continue
                rows.setdefault((c, h), []).append((R, spearman(pairs)))
    out = []
    for (c, h), lst in sorted(rows.items()):
        ics = [x for _, x in lst]
        half = len(ics) // 2
        out.append({"comp": c, "h": h, "weeks": len(ics), "mean": round(mean(ics), 3),
                    "t": round(mean(ics) / (pstdev(ics) / math.sqrt(len(ics))), 2) if len(ics) > 2 and pstdev(ics) else None,
                    "in": round(mean(ics[:half]), 3) if half else None, "out": round(mean(ics[half:]), 3) if half else None})
    return out


def spearman(pairs):
    def ranks(v):
        o = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(o):
            j = i
            while j + 1 < len(o) and v[o[j + 1]] == v[o[i]]:
                j += 1
            for t in range(i, j + 1):
                r[o[t]] = (i + j) / 2
            i = j + 1
        return r
    a, b = ranks([p[0] for p in pairs]), ranks([p[1] for p in pairs])
    ma, mb = mean(a), mean(b)
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return num / den if den else 0.0
