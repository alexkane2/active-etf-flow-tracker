"""Manager quality: did a team's past discretionary buys and sells beat the market afterwards, and how have its
funds done against suitable benchmarks?

Everything is point-in-time: a forward return only counts once its full horizon has passed by the scoring date.
"""
import math
from statistics import mean, median, pstdev

from . import cal

HORIZONS = (5, 10, 20, 30, 60, 90)
OBS_MIN = 2e-4            # a "meaningful" trade: at least 2 bp of the team's assets on one day
EPISODE_GAP = 20          # repeated buys of one stock by one team within 20 trading days are one observation
MIN_OBS = 20              # below this a team keeps the neutral 1.00x multiplier
SHRINK_N = 50             # predictive t-stat is shrunk by n / (n + 50)
PRIMARY_H = 20
MULTIPLIERS = ((0.5, "Exceptional", 1.5), (0.2, "Above average", 1.25), (-0.2, "Average", 1.0),
               (-0.5, "Below average", 0.75), (-9, "Poor", 0.5))

SECTOR_ETF = {"Information Technology": "XLK", "Technology": "XLK", "Health Care": "XLV", "Financials": "XLF",
              "Consumer Discretionary": "XLY", "Consumer Staples": "XLP", "Energy": "XLE", "Industrials": "XLI",
              "Materials": "XLB", "Utilities": "XLU", "Real Estate": "XLRE", "Communication Services": "XLC",
              "Communication": "XLC"}


def bench_px(bench, sym, d, back=5):
    byd = bench.get(sym, {})
    for _ in range(back + 1):
        if d in byd:
            return byd[d]
        d = cal.prev_td(d)
    return None


def observations(U, by_date):
    """Meaningful team-level discretionary buys and sells, de-duplicated into episodes."""
    daily = {}
    for d in sorted(by_date):
        for m in by_date[d]:
            if m["usd"]:
                key = (m["t"], m["k"], d)
                daily[key] = daily.get(key, 0.0) + m["usd"]
    last = {}
    obs = []
    for (t, k, d) in sorted(daily, key=lambda x: x[2]):
        A = U.team_assets(t, d) or 1.0
        pct = daily[(t, k, d)] / A
        side = 1 if pct >= OBS_MIN else -1 if pct <= -OBS_MIN else 0
        if not side:
            continue
        prev = last.get((t, k, side))
        last[(t, k, side)] = d
        if prev and cal.count_between(prev, d) <= EPISODE_GAP:
            continue
        obs.append({"t": t, "k": k, "d": d, "side": side, "pct": pct, "entry": cal.next_td(d)})
    return obs


def forward(U, bench, o, h, asof):
    """Excess return of the stock over SPY (and its sector ETF) for h trading days after the entry close.
    None if the horizon has not finished by `asof` or a price is missing."""
    exit_ = cal.add(o["entry"], h)
    if exit_ > asof:
        return None
    p0, p1 = U.price(o["k"], o["entry"], 2), U.price(o["k"], exit_, 2)
    s0, s1 = bench_px(bench, "SPY", o["entry"]), bench_px(bench, "SPY", exit_)
    if not (p0 and p1 and s0 and s1):
        return None
    r = p1 / p0 - 1
    ex = r - (s1 / s0 - 1)
    sec = U.sec.get(o["k"], {}).get("s", "")
    etf = SECTOR_ETF.get(sec)
    exs = None
    if etf:
        b0, b1 = bench_px(bench, etf, o["entry"]), bench_px(bench, etf, exit_)
        if b0 and b1:
            exs = r - (b1 / b0 - 1)
    return {"r": r, "ex": ex, "exs": exs}


def team_stats(U, bench, obs, asof):
    """Forward-return statistics per team and horizon, using only horizons complete by `asof`."""
    out = {}
    for o in obs:
        if o["d"] > asof:
            continue
        for h in HORIZONS:
            f = forward(U, bench, o, h, asof)
            if f is None:
                continue
            side = "buy" if o["side"] > 0 else "sell"
            out.setdefault(o["t"], {}).setdefault(side, {}).setdefault(h, []).append(f["ex"])
    stats = {}
    for t, sides in out.items():
        st = {}
        for side, byh in sides.items():
            for h, xs in byh.items():
                n = len(xs)
                sd = pstdev(xs) if n > 1 else None
                st.setdefault(side, {})[h] = {"n": n, "mean": mean(xs), "median": median(xs),
                                              "win": sum(1 for x in xs if (x > 0 if side == "buy" else x < 0)) / n,
                                              "t": (mean(xs) / (sd / math.sqrt(n))) if sd else None}
        stats[t] = st
    return stats


def classify(q):
    for lim, lab, mult in MULTIPLIERS:
        if q >= lim:
            return lab, mult
    return "Poor", 0.5


def team_quality(U, stats, fundperf):
    """Manager Quality Score per team (-1..+1) and its multiplier.

    30% historical benchmark-adjusted fund returns, 20% consistency of beating the benchmark, 50% predictive success of
    past discretionary buys (20-day excess over SPY). Teams with fewer than MIN_OBS completed buy observations keep 1.00x.
    """
    res = {}
    for t, team in U.teams.items():
        # historical performance (asset-weighted across the team's funds)
        hx = hw = cx = cw = 0.0
        yrs = 0.0
        for f in team["funds"]:
            p = (fundperf or {}).get(f)
            if not p or p.get("years", 0) < 1:
                continue
            e = U.at(f, U.dates[-1]) if U.dates else None
            w = e.aum if e else 1.0
            ex = p.get("excess_ann")
            if ex is not None:
                hx += w * ex; hw += w
            if p.get("consistency") is not None:
                cx += w * p["consistency"]; cw += w
            yrs = max(yrs, p.get("years", 0))
        H = math.tanh((hx / hw) / 0.03) * yrs / (yrs + 2) if hw else 0.0
        C = (2 * (cx / cw) - 1) * yrs / (yrs + 2) if cw else 0.0
        b = stats.get(t, {}).get("buy", {}).get(PRIMARY_H)
        n = b["n"] if b else 0
        P = math.tanh((b["t"] or 0) * n / (n + SHRINK_N) / 2) if b and b["t"] is not None and n >= MIN_OBS else 0.0
        Q = 0.3 * H + 0.2 * C + 0.5 * P
        lab, mult = classify(Q)
        if n < MIN_OBS:
            lab, mult = "Insufficient history", 1.0
        res[t] = {"q": round(Q, 3), "H": round(H, 3), "C": round(C, 3), "P": round(P, 3), "n": n, "label": lab, "mult": mult}
    return res


# ---- historical fund performance (refreshed weekly; price returns from daily closes) -----------------------------
def fund_benchmark(name):
    n = name.lower()
    rules = [("china", "MCHI"), ("emerging", "EEM"), ("developing", "EEM"), ("new geography", "EEM"),
             ("international", "EFA"), ("world ex", "EFA"), ("global", "ACWI"), ("all country", "ACWI"),
             ("small cap value", "IWN"), ("small-cap value", "IWN"), ("small cap", "IWM"), ("small-cap", "IWM"),
             ("small & mid", "IWR"), ("small and mid", "IWR"), ("small-mid", "IWR"), ("smid", "IWR"), ("mid cap", "IWR"),
             ("realty", "VNQ"), ("real estate", "VNQ"), ("health", "XLV"), ("genomic", "XLV"), ("financ", "XLF"),
             ("fintech", "XLF"), ("defense", "ITA"), ("space", "ITA"), ("infrastructure", "XLI"), ("nasdaq", "QQQ"),
             ("technology", "XLK"), ("tech", "XLK"), ("a.i.", "XLK"), ("robotics", "XLK"), ("innovation", "QQQ"),
             ("next generation", "QQQ"), ("autonomous", "QQQ"), ("blockchain", "QQQ"), ("value", "IWD"), ("growth", "IWF")]
    for kw, b in rules:
        if kw in n:
            return b
    return "SPY"


def perf_stats(fund, bench):
    """fund, bench: {date: close}. Annualized price returns over 1/3/5/10 years, excess, drawdown, Sharpe, consistency."""
    ds = sorted(d for d in fund if d in bench)
    if len(ds) < 60:
        return None
    last = ds[-1]
    out = {"since": ds[0], "asof": last, "years": round(len(ds) / 252, 2)}
    exs = []
    for y in (1, 3, 5, 10):
        n = 252 * y
        if len(ds) <= n:
            continue
        d0 = ds[-n - 1]
        fr = (fund[last] / fund[d0]) ** (1 / y) - 1
        br = (bench[last] / bench[d0]) ** (1 / y) - 1
        out["r%d" % y], out["b%d" % y], out["x%d" % y] = round(fr, 4), round(br, 4), round(fr - br, 4)
        exs.append((y, fr - br))
    if exs:
        wts = {1: 0.1, 3: 0.3, 5: 0.3, 10: 0.3}
        out["excess_ann"] = round(sum(wts[y] * x for y, x in exs) / sum(wts[y] for y, x in exs), 4)
    else:
        n = len(ds) - 1
        fr = (fund[last] / fund[ds[0]]) ** (252 / n) - 1
        br = (bench[last] / bench[ds[0]]) ** (252 / n) - 1
        out["excess_ann"] = round(fr - br, 4)
    rets = [fund[b] / fund[a] - 1 for a, b in zip(ds, ds[1:])]
    sd = pstdev(rets)
    out["sharpe"] = round(mean(rets) / sd * math.sqrt(252), 2) if sd else None
    peak, mdd = 0.0, 0.0
    for d in ds:
        peak = max(peak, fund[d])
        mdd = min(mdd, fund[d] / peak - 1)
    out["maxdd"] = round(mdd, 4)
    tail = ds[-252 * 5:]
    wins = tot = 0
    for i in range(0, len(tail) - 63, 21):
        a, b = tail[i], tail[i + 63]
        tot += 1
        wins += (fund[b] / fund[a]) > (bench[b] / bench[a])
    out["consistency"] = round(wins / tot, 3) if tot else None
    return out
