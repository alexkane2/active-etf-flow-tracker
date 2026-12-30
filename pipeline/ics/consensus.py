"""Consensus ranking (CR-2.0): prepares every ETF's trades for the ranking engine and runs it.

This file turns the detected trades (data.py) into one compact table, data/ics/signals.json: for every ETF and stock, the weight
now and before each period, and the net trade in each period. The scoring itself is src/lib/consensusRanking.ts. The page runs
that code in the browser and this file runs the same code with node, so the page and the locked Tuesday list always agree.
"""
import json
import os
import subprocess

from . import cal, data

VERSION = "CR-3.0"
WINDOWS = (5, 15, 30, 60) # rolling periods, trading days; RULES.blend in the engine says how much each counts
RANK_WINDOW = 5           # the period behind the buyer, weight and cash columns
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MANDATES = {f: m for m, fs in json.load(open(os.path.join(ROOT, "pipeline", "mandates.json"))).items() if m != "_about" for f in fs}


def voters(U, E):
    """Every tracked ETF with a file at most MAX_GAP trading days before E."""
    es = ((f, U.at(f, E)) for f in U.teams)
    return [f for f, e in es if e and cal.count_between(e.date, E) <= data.MAX_GAP]


def weight(e, k):
    """Share of an ETF's assets in one stock in one holdings file (0.06 = 6%)."""
    return e.us[k][1] / e.aum if e and e.aum and k in e.us else 0.0


def common(U, k):
    """US-listed common stock or ADR: units, preferreds, notes and funds are left out."""
    return k in U.us and U.us[k][2] == "c"


def signals(U, by_date, E, prev_top=None):
    """The engine's input for signal date E (see the Signals type in src/lib/consensusRanking.ts).

    prev_top: the previous trading day's top 10; a stock in it stays while still eligible and near the top (pickTop)."""
    ids = voters(U, E)
    ix = {f: i for i, f in enumerate(ids)}
    days = {n: set(cal.back(E, n)) for n in WINDOWS}
    # the last file before each period; the ETF's first file when its history is shorter than the period
    old = {(f, n): U.at(f, cal.prev_td(min(days[n]))) or U.series[f][0] for f in ids for n in WINDOWS}
    moves = {}
    for d in sorted(days[max(WINDOWS)]):
        for m in by_date.get(d, []):
            if m["f"] in ix and not m["ca"] and m["pct"] and common(U, m["k"]):
                moves.setdefault((m["k"], m["f"]), []).append(m)
    pairs = {}
    for (k, f), ms in moves.items():
        trades = []
        for n in WINDOWS:
            w = [m for m in ms if m["d"] in days[n]]
            if not w:
                trades.append(0)
                continue
            net, w0 = sum(m["pct"] for m in w), w[0]["w0"]
            last = max((m["d"] for m in w if m["pct"] * net > 0), default=w[-1]["d"])
            trades.append([round(net, 6), round(max(net / w0, -1.0), 3) if w0 > 0 else None, round(sum(m["usd"] for m in w)),
                           round(sum(m["sh"] for m in w)), cal.count_between(last, E)])
        pairs.setdefault(k, []).append([ix[f], round(weight(U.at(f, E), k), 5), [round(weight(old[f, n], k), 5) for n in WINDOWS], trades])
    hold, raw = {}, {}
    for f, i in ix.items():
        for k, v in U.at(f, E).us.items():
            if k in pairs and v[0] > 0:
                hold.setdefault(k, []).append(i)
        # unadjusted dollars: every share change, including the part caused by investors joining or leaving the ETF
        for e0, e1 in zip(U.series[f], U.series[f][1:]):
            if e1.date not in days[max(WINDOWS)] or cal.count_between(e0.date, e1.date) > data.MAX_GAP:
                continue
            for k in set(e0.us) | set(e1.us):
                if k not in pairs:
                    continue
                (s0, m0), (s1, m1) = (e.us.get(k, (0.0, 0.0, True))[:2] for e in (e0, e1))
                ds = s1 - s0 * data.split_factor(s0, m0, s1, m1)
                px = m1 / s1 if s1 > 0 else m0 / s0 if s0 > 0 else 0
                for j, n in enumerate(WINDOWS):
                    if ds and e1.date in days[n]:
                        r = raw.setdefault(k, [{} for _ in WINDOWS])[j]
                        r[i] = r.get(i, 0) + ds * px
    return {"asOf": E, "windows": list(WINDOWS), "default": RANK_WINDOW,
            "funds": [{"id": f, "name": U.teams[f]["name"], "co": U.teams[f]["company"], "mandate": MANDATES.get(f, "Other"),
                       "style": U.teams[f]["style"], "aum": round(U.at(f, E).aum), "asOf": U.at(f, E).date} for f in ids],
            "pairs": pairs, "hold": hold, "prevTop": list(prev_top or []),
            "raw": {k: [[[i, round(v)] for i, v in r.items() if round(v)] for r in rs] for k, rs in raw.items()}}


def rank(sig, **options):
    """Run the engine: ranked rows, best first. The blended score, or one period with window=n."""
    p = subprocess.run(["node", os.path.join(ROOT, "tools", "rank.mjs")], input=json.dumps({"signals": sig, "options": options}),
                       capture_output=True, text=True, timeout=120)
    if p.returncode:
        raise RuntimeError("ranking engine failed: " + p.stderr[-400:])
    return json.loads(p.stdout)


def scores(U, by_date, E, prev_top=None):
    """{ticker: engine row} in ranking order for signal date E, default view."""
    return {r["k"]: r for r in rank(signals(U, by_date, E, prev_top))}


def explain(r):
    return "%d ETFs bought and %d sold over %d trading days, out of %d that hold or traded it. Score by period: %s." % (
        r["buyers"], r["sellers"], RANK_WINDOW, r["covered"], ", ".join("%s days %.0f" % (n, x) for n, x in r["parts"].items()))


def top(C, n=10):
    """The top 10 chosen by the engine (pickTop): broad buying, score above 50, earlier picks kept while near the top."""
    return [k for k, r in C.items() if r.get("top")][:n]


def prev_top(D, E):
    """The top 10 saved for the last trading day before E under the current rules, or [] when there is none."""
    ddir = os.path.join(D, "daily")
    days = sorted(x[:10] for x in os.listdir(ddir) if x[:10] < E) if os.path.isdir(ddir) else []
    if not days:
        return []
    with open(os.path.join(ddir, days[-1] + ".json")) as f:
        rec = json.load(f)
    return rec.get("picks", []) if VERSION in rec.get("universe", "") else []
