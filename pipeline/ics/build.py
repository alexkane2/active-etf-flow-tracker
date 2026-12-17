"""Daily build of the Institutional Conviction engine.

  python3 -m ics.build <state_dir> <out_dir>

Reads the snapshot store, writes immutable weekly recommendations and daily scoring history into <state_dir>, and
the dashboard data files into <out_dir> (data/ics/).
"""
import datetime as dt
import json
from zoneinfo import ZoneInfo
import os
import sys

from . import METHOD_VERSION, cal, data, perf, portfolio, quality, score, value

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(p, default):
    return json.load(open(p)) if os.path.exists(p) else default


def save(p, o, pretty=False):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        json.dump(o, fh, indent=1 if pretty else None, separators=None if pretty else (",", ":"))


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def cfg_teams():
    return (json.load(open(os.path.join(HERE, "funds_config.json"))), json.load(open(os.path.join(HERE, "teams.json"))))


def latest_signal_date(U, min_cov=0.5):
    for d in reversed(U.dates):
        if U.coverage(d)[0] >= min_cov:
            return d
    return U.dates[-1] if U.dates else None


def legacy_list(D, before):
    """The original Favor Score Top 10 as recorded on the last day before `before` (raw file dates)."""
    hist = load(D + "/last_run.json", {}).get("top10", [])
    lst = [h for h in hist if h["d"] < before]
    return (lst[-1].get("f") or [])[:10] if lst else []


def legacy_favor(D):
    """Legacy 30-day Favor Score per stock from the legacy build output (for display and the IC table)."""
    agg = load(D + "/agg.json", {})
    return {r["k"]: r["sc"] for r in agg.get("win", {}).get("30D", {}).get("rows", [])}


# ---- weekly recommendations (immutable) ---------------------------------------------------------------------------
def buy_time_utc(R):
    """9:00 AM Central on buy day R, as an ISO UTC time."""
    t = dt.datetime.fromisoformat(R + "T09:00:00").replace(tzinfo=ZoneInfo("America/Chicago"))
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


UNIVERSE = "diversified+dimensional"          # which funds vote (saved with each daily list)


def make_week(D, R, cfg, teams, prev, one_off_at=None):
    """Build the recommendation for rebalance day R from data available before R's open. Never called twice for R.

    one_off_at: UTC time of an extra rebalance the owner asked for outside the Tuesday schedule (rebalance.py --one-off).
    The list is then the top 10 as it stands at that moment."""
    E = cal.prev_td(R)
    cutoff = one_off_at or buy_time_utc(R)                   # 9:00 AM Central on the buy (Tuesday) morning
    U = data.Universe(D, cfg, teams, cutoff=cutoff, max_date=E)
    created = one_off_at or now_iso()
    rec = {"R": R, "signal_date": E, "created": created, "cutoff": cutoff, "method": METHOD_VERSION,
           "reconstructed": created > cutoff, "strategies": {}, "notes": []}
    if one_off_at:
        rec["one_off"] = True
    if not U.dates or U.dates[-1] < E or len(U.dates) < 2:
        rec["withheld"] = "Not enough holdings history before %s to measure trades." % R
        return rec, None
    cov, nf, na = U.coverage(E)
    rec["coverage"] = {"share": round(cov, 3), "fresh": nf, "active": na}
    by, _ = data.build_moves(U)
    bench = load(D + "/bench.json", {})
    obs = quality.observations(U, by)
    q = quality.team_quality(U, quality.team_stats(U, bench, obs, E), load(D + "/fundperf.json", {}))
    qmap = {t: v["mult"] for t, v in q.items()}
    rec["quality"] = {t: v["mult"] for t, v in q.items() if v["mult"] != 1.0}
    ctx_q = portfolio.rank_universe(U, by, E, qmap)
    ctx_0 = portfolio.rank_universe(U, by, E, None)
    disc = {t for t, v in U.teams.items() if v["style"] == "discretionary"}
    ctx_d = portfolio.rank_universe(U, by, E, qmap, teams=disc)
    pv = prev or {}
    ps = pv.get("strategies", {})
    # C is the tracked strategy: the plain top 10 of the Stock Rankings as they stand at the cutoff, whatever the coverage.
    rec["strategies"]["C"] = portfolio.plain_top(ctx_q)
    if cov < portfolio.MIN_COVERAGE:
        rec["notes"] = ["Only %d%% of funds had files for %s when the list was locked." % (round(cov * 100), E)]
        for sid in ("B", "D", "E1", "E2", "E3", "E4", "E5"):
            rec["strategies"][sid] = ps.get(sid, [])
    else:
        st = rec["strategies"]
        st["B"], _ = portfolio.select(U, ctx_0["elig"])
        notes = []
        st["D"], notes_d = portfolio.select(U, ctx_q["elig"], prev=ps.get("D"), buffered=True, info=ctx_q["info"])
        st["E1"], _ = portfolio.select(U, ctx_d["elig"])
        st["E2"], _ = portfolio.select(U, portfolio.component_rank(ctx_q, "cons"))
        st["E3"], _ = portfolio.select(U, portfolio.component_rank(ctx_q, "size"))
        st["E4"], _ = portfolio.select(U, portfolio.component_rank(ctx_q, "pers"))
        st["E5"], _ = portfolio.select(U, sorted(ctx_q["elig"], key=lambda k: -ctx_q["info"][k]["ics5"]))
        rec["notes"] = notes
    rec["strategies"]["SPY"] = ["SPY"]
    rec["strategies"]["A"] = legacy_list(D, R)
    rec["eligible"] = len(ctx_q["elig"])
    # the published Active Conviction 10 (strict = C, buffered = D) with details
    prev_rank = {r["k"]: r["rank"] for r in pv.get("ranking", [])}
    prev_comp = {r["k"]: r["comp"] for r in pv.get("ranking", [])}
    w5 = ctx_q["W"][portfolio.ELIG_WINDOW]
    rec["ranking"] = [{"k": k, "rank": i + 1, "comp": ctx_q["info"][k]["comp"]} for i, k in enumerate(ctx_q["elig"][:50])]
    ranks = {r["k"]: r["rank"] for r in rec["ranking"]}
    sec = U.sec

    def rows(picks, prev_picks):
        out = []
        for k in picks:
            r = w5.get(k) or {"tb": 0, "ts": 0, "fb": 0, "fs": 0, "co": 0, "cb": 0, "cs": 0, "net": 0,
                               "c": {"conv": None}, "cl": None, "conf": None}
            out.append({"k": k, "n": portfolio.name(U, k), "sector": portfolio.sector(U, k), "alloc": 0.10,
                        "rank": ranks.get(k), "prev_rank": prev_rank.get(k), "comp": ctx_q["info"][k]["comp"],
                        "chg": round(ctx_q["info"][k]["comp"] - prev_comp[k], 2) if k in prev_comp else None,
                        "tb": r["tb"], "ts": r["ts"], "fb": r["fb"], "fs": r["fs"], "co": r["co"], "cb": r["cb"], "cs": r["cs"],
                        "net": r["net"], "conv": r["c"]["conv"], "cl": r["cl"], "conf": r["conf"],
                        "status": "Retained" if k in (prev_picks or []) else "New",
                        "why": portfolio.explain(U, k, w5.get(k), ctx_q["info"][k]["comp"], qmap)})
        return out
    rec["ac10"] = {"strict": rows(rec["strategies"]["C"], ps.get("C")), "buffered": rows(rec["strategies"]["D"], ps.get("D"))}
    rec["dropped"] = {"strict": [k for k in (ps.get("C") or []) if k not in rec["strategies"]["C"]],
                      "buffered": [k for k in (ps.get("D") or []) if k not in rec["strategies"]["D"]]}
    near = [k for k in sorted(ctx_q["info"], key=lambda k: -ctx_q["info"][k]["comp"])
            if k not in ctx_q["elig"]][:10]
    rec["near_misses"] = [{"k": k, "comp": ctx_q["info"][k]["comp"], "why": ctx_q["reasons"][k][0]} for k in near]
    # signal snapshot for the walk-forward component check
    fav = legacy_favor(D)
    rec["signal"] = {k: {"comp": ctx_q["info"][k]["comp"], **w5[k]["c"], "favor": fav.get(k)} for k in w5}
    notes = sorted({n for k in ctx_q["elig"] for n in ctx_q["reasons"][k][1]})
    rec["notes"] += notes
    return rec, U


def ensure_weeks(D, cfg, teams, U_now):
    wdir = D + "/weekly"
    os.makedirs(wdir, exist_ok=True)
    have = sorted(x[:10] for x in os.listdir(wdir) if x.endswith(".json"))
    if len(U_now.dates) < 2:
        return []
    first = cal.next_td(U_now.dates[1])
    last_data = U_now.dates[-1]
    made = []
    for R in cal.rebalance_dates(first, cal.next_td(last_data)):
        if R in have:
            continue
        E = cal.prev_td(R)
        if E > last_data:
            continue
        prev = None
        older = sorted(x for x in os.listdir(wdir) if x[:10] < R)
        if older:
            prev = load(os.path.join(wdir, older[-1]), None)
        rec, _ = make_week(D, R, cfg, teams, prev)
        save(os.path.join(wdir, R + ".json"), rec)
        made.append(R)
    return made


# ---- sector ETF flows (State Street Select Sector SPDRs, see pipeline/sectorflows.py) -----------------------------
SECTOR_ETFS = {"XLK": "Information Technology", "XLV": "Health Care", "XLF": "Financials", "XLI": "Industrials",
               "XLC": "Communication Services", "XLY": "Consumer Discretionary", "XLE": "Energy", "XLP": "Consumer Staples",
               "XLB": "Materials", "XLU": "Utilities", "XLRE": "Real Estate"}
KEEP_SERIES = 300
SPLITS = (2, 3, 4, 5, 10, 1 / 2, 1 / 3, 1 / 4, 1 / 5, 1 / 10)


def etf_flow(a, b):
    """Flow on day b: change in shares outstanding x NAV, with the previous count adjusted for a split."""
    k = 1.0
    r = a[0] / b[0] if b[0] else 1.0
    if not 0.8 <= r <= 1.25:
        k = min(SPLITS, key=lambda x: abs(x - r))
    return (b[1] - a[1] * k) * b[0]


def sector_etf_flows(D):
    """Year-to-date daily flows per sector ETF, plus 1, 5 and 30 trading day totals. None if there is no data."""
    raw = load(D + "/sector_flows.json", {})
    if not raw:
        return None
    dates = sorted(set().union(*[set(h) for h in raw.values()]))
    if len(dates) < 2:
        return None
    start = max(1, len(dates) - KEEP_SERIES)            # about 14 months: enough for year to date in any month
    out = {"dates": dates[start:], "source": "State Street Select Sector SPDR ETFs, daily shares outstanding and NAV",
           "sectors": {}}
    for t, sname in SECTOR_ETFS.items():
        h = raw.get(t)
        if not h:
            continue
        flows, aum, prev = [], [], None
        for d in dates:
            if d in h and prev is not None:
                flows.append(etf_flow(h[prev], h[d]))
            else:
                flows.append(0.0)
            if d in h:
                prev = d
            aum.append(h[prev][2] if prev else 0.0)        # net assets at that day's close (carried over a missing day)
        out["sectors"][sname] = {"etf": t, "flow": [round(x) for x in flows[start:]], "aum": [round(x) for x in aum[start - 1:]]}
    return out


# ---- main build --------------------------------------------------------------------------------------------------
def build(D, out):
    cfg, teams = cfg_teams()
    made = ensure_weeks(D, cfg, teams, data.Universe(D, cfg, teams))
    U = data.Universe(D, cfg, teams)
    by, pairs = data.build_moves(U)
    E = latest_signal_date(U)
    bench = load(D + "/bench.json", {})
    fundperf = load(D + "/fundperf.json", {})
    obs = quality.observations(U, by)
    tstats = quality.team_stats(U, bench, obs, U.dates[-1])
    q = quality.team_quality(U, tstats, fundperf)
    qmap = {t: v["mult"] for t, v in q.items()}
    W = score.all_windows(U, by, E, qmap, raw_for=(5,))
    fav = legacy_favor(D)
    cov, nf, na = U.coverage(E)

    # daily scoring history (point-in-time as computed each day; older days are never rewritten)
    sdir = D + "/scores"
    comp = {k: score.composite(W, k) for k in set(W[5]) | set(W[30])}
    save("%s/%s.json" % (sdir, E), {"date": E, "method": METHOD_VERSION, "built": now_iso(), "coverage": round(cov, 3),
                                    "s": {k: [comp[k], W[5].get(k, {}).get("ics", 50),
                                              W[30].get(k, {}).get("ics", 50)] for k in comp}})
    prior = sorted(x[:10] for x in os.listdir(sdir) if x[:10] < E)
    for d in U.dates[1:]:                                   # fill any missing earlier days once (marked reconstructed)
        if d < E and d not in prior:
            Wd = {n: score.window_scores(U, by, d, n, None) for n in (5, 30)}
            cd = {k: score.composite(Wd, k) for k in set(Wd[5]) | set(Wd[30])}
            save("%s/%s.json" % (sdir, d), {"date": d, "method": METHOD_VERSION, "built": now_iso(), "reconstructed": True,
                                            "s": {k: [cd[k], Wd[5].get(k, {}).get("ics", 50),
                                                      Wd[30].get(k, {}).get("ics", 50)] for k in cd}})
    hist = sorted(x[:10] for x in os.listdir(sdir))
    back5 = cal.add(E, -5)
    ref = max((d for d in hist if d <= back5), default=None)
    ref_s = load("%s/%s.json" % (sdir, ref), {}).get("s", {}) if ref else {}

    # ---- stock rankings -----------------------------------------------------------------------------------------
    keys = set().union(*[set(W[n]) for n in W])
    ctx_elig = {}
    for k in keys:
        why, notes = portfolio.eligibility(U, k, E, W[5], comp.get(k, 50))
        ctx_elig[k] = (why, notes)
    rows = []
    for k in keys:
        s = U.sec.get(k, {})
        us = U.us.get(k)
        mc = us[0] if us else s.get("m", 0)
        c = comp.get(k, 50.0)
        old = ref_s.get(k, [50.0])[0] if ref else None
        trend = None if old is None else round(c - old, 1)
        r5 = W[5].get(k)
        rows.append({
            "k": k, "n": portfolio.name(U, k), "sec": portfolio.sector(U, k), "mc": mc,
            "comp": c, "trend": trend, "dir": None if trend is None else ("Rising" if trend >= 5 else "Falling" if trend <= -5 else "Stable"),
            "ics": {str(n): W[n][k]["ics"] for n in W if k in W[n]},
            "hist": {str(n): W[n][k]["hist"] for n in W if k in W[n]},
            "c": r5["c"] if r5 else None,
            "tb": r5["tb"] if r5 else 0, "ts": r5["ts"] if r5 else 0, "fb": r5["fb"] if r5 else 0,
            "fs": r5["fs"] if r5 else 0, "co": r5["co"] if r5 else 0, "cb": r5["cb"] if r5 else 0, "cs": r5["cs"] if r5 else 0, "net": r5["net"] if r5 else 0,
            "imp": round(r5["net"] / mc * 1e4, 3) if r5 and mc else None,
            "pat": r5["pat"] if r5 else "No activity in 5 days", "cl": (r5 or W[30].get(k) or {}).get("cl"),
            "elig": not ctx_elig[k][0], "why": ctx_elig[k][0], "favor": fav.get(k),
        })
    try:                                                    # Value Score (display only, never affects the ranking)
        V = value.load_and_score(D, [r["k"] for r in rows], lambda k: portfolio.sector(U, k),
                                 lambda k: U.sec.get(k, {}).get("i") or "", lambda k: (U.us.get(k) or [0])[0])
        for r in rows:
            r.update(V.get(r["k"], {}))
        save("%s/value_scores/%s.json" % (D, E), {"date": E, "version": value.CFG["version"], "built": now_iso(),
             "s": {k: [v["vs"], *[v["vc"][c]["s"] for c in value.CFG["categories"]], v["vcov"]] for k, v in V.items()}})
    except Exception as e:
        print("value score skipped: %s" % str(e)[:80])
    rows.sort(key=lambda r: (-r["comp"], -r["net"], r["k"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    detail = {}
    for k, r in W[5].items():
        tl = []
        for t in r.get("teams", []):
            tm = U.teams[t["t"]]
            tl.append({"t": t["t"], "team": tm["name"], "co": tm["company"], "style": tm["style"], "pct": round(t["pct"], 6),
                       "usd": round(t["usd"]), "sign": t["sign"], "new": t["new"], "exit": t["exit"], "conv": round(t["conv"], 3),
                       "q": qmap.get(t["t"], 1.0), "funds": t["funds"]})
        detail[k] = sorted(tl, key=lambda x: -x["pct"])

    # ---- sector rotation --------------------------------------------------------------------------------------------
    sectors = {}
    sec_windows = {"1": 1, "5": 5, "21": 21, "63": 63, "ytd": max(1, cal.count_between("%d-12-31" % (int(E[:4]) - 1), E))}
    for key, n in sec_windows.items():
        Wr = score.window_scores(U, by, E, n, qmap, raw=True) if n != 5 else W[5]
        agg = {}
        for k, r in Wr.items():
            sname = portfolio.sector(U, k)
            a = agg.setdefault(sname, {"net": 0, "qnet": 0.0, "bought": 0, "sold": 0, "tb": set(), "ts": set(), "top": [], "bot": []})
            a["net"] += r["net"]
            for t in r.get("teams", []):
                a["qnet"] += qmap.get(t["t"], 1.0) * t["usd"]
                (a["tb"] if t["sign"] > 0 else a["ts"]).add(t["t"]) if t["sign"] else None
            if r["net"] > 0:
                a["bought"] += 1
            elif r["net"] < 0:
                a["sold"] += 1
            a["top"].append((r["net"], k))
        sectors[key] = sorted([{"sector": s, "net": round(a["net"]), "qnet": round(a["qnet"]), "bought": a["bought"],
                                   "sold": a["sold"], "tb": len(a["tb"]), "ts": len(a["ts"]),
                                   "top": [k for v, k in sorted(a["top"], reverse=True)[:3] if v > 0],
                                   "bot": [k for v, k in sorted(a["top"])[:3] if v < 0]} for s, a in agg.items()],
                                 key=lambda x: -x["net"])

    # daily series for the sector chart: net dollars bought per sector each trading day, and what the tracked ETFs
    # held in that sector at that day's close (so sectors of very different size can be compared)
    sdates = [d for d in U.dates[1:] if d <= E]
    s_net, s_hold = {}, {}
    for i, d in enumerate(sdates):
        for m in by.get(d, []):
            s = portfolio.sector(U, m["k"])
            s_net.setdefault(s, [0.0] * len(sdates))[i] += m["usd"]
        for fid in U.cfg:
            e = U.at(fid, d)
            if not e or cal.count_between(e.date, d) > 10:
                continue
            for k, v in e.us.items():
                s = portfolio.sector(U, k)
                s_hold.setdefault(s, [0.0] * len(sdates))[i] += v[1]
    sector_series = {"dates": sdates,
                     "sectors": {s: {"net": [round(x) for x in s_net.get(s, [0.0] * len(sdates))], "hold": [round(x) for x in h]}
                                 for s, h in s_hold.items() if s not in ("Unclassified", "Other") and max(h) > 0}}

    etf_flows = sector_etf_flows(D)

    # ---- weekly recommendations and performance ---------------------------------------------------------
    wdir = D + "/weekly"
    weekly = [load(os.path.join(wdir, x), {}) for x in sorted(os.listdir(wdir))] if os.path.isdir(wdir) else []
    official = [w for w in weekly if w.get("ac10")]
    after = max([E] + [w["R"] for w in weekly])
    next_R = [r for r in cal.rebalance_dates(cal.next_td(after), cal.add(after, 10)) if r > after][0]
    mdir = D + "/market"
    last_px = max([U.dates[-1]] + [x[:10] for x in os.listdir(mdir)] if os.path.isdir(mdir) else [U.dates[-1]])
    last_day = min(last_px, max(bench.get("SPY", {"0": 0})))
    fdir = D + "/fills"
    fills = {x[:10]: load(os.path.join(fdir, x), {}) for x in os.listdir(fdir)} if os.path.isdir(fdir) else {}
    live = [w for w in weekly if not w.get("reconstructed") and not w.get("withheld") and w.get("strategies")]
    first = next((i for i, w in enumerate(live) if w["strategies"].get("C")), None)
    trade_weeks = live[first:] if first is not None else []
    sims, stats = {}, {}
    spy = perf.simulate(U, bench, trade_weeks, "SPY", last_day, fills) if trade_weeks else None
    for sid in ("C", "SPY"):
        sim = perf.simulate(U, bench, trade_weeks, sid, last_day, fills) if trade_weeks else None
        sims[sid] = sim
        stats[sid] = perf.stats(sim, spy, U, bench) if sim and spy and len(sim["values"]) else {}
    live_from = next((w["R"] for w in weekly if not w.get("reconstructed")), None)

    # ---- today's list ------------------------------------------------------------------------------------------------
    ctx = portfolio.rank_universe(U, by, E, qmap)
    picks = portfolio.plain_top(ctx)
    ddir = D + "/daily"
    os.makedirs(ddir, exist_ok=True)
    prev_day = sorted(x[:10] for x in os.listdir(ddir) if x[:10] < E)
    prev_rec = load("%s/%s.json" % (ddir, prev_day[-1]), {}) if prev_day else {}
    prev_picks = prev_rec.get("picks", [])
    if prev_day and prev_rec.get("universe") != UNIVERSE:    # saved under other fund rules: compare like with like
        prev_picks = portfolio.plain_top(portfolio.rank_universe(U, by, prev_day[-1], qmap))
    save("%s/%s.json" % (ddir, E), {"date": E, "method": METHOD_VERSION, "universe": UNIVERSE, "built": now_iso(), "picks": picks,
                                    "ranking": [[k, ctx["info"][k]["comp"]] for k in ctx["elig"][:50]]})
    w5 = ctx["W"][5]
    blank = {"tb": 0, "ts": 0, "fb": 0, "fs": 0, "cb": 0, "net": 0, "c": {"conv": None}, "cl": None}
    today = {"date": E, "eligible": len(ctx["elig"]), "prev": prev_day[-1] if prev_day else None,
             "out": [k for k in prev_picks if k not in picks], "rows": [
        {"k": k, "n": portfolio.name(U, k), "sector": portfolio.sector(U, k), "comp": ctx["info"][k]["comp"],
         "new": bool(prev_day) and k not in prev_picks, "tb": r["tb"], "ts": r["ts"], "fb": r["fb"],
         "fs": r["fs"], "cb": r["cb"], "net": r["net"], "conv": r["c"]["conv"], "cl": r["cl"]}
        for k, r in ((k, w5.get(k) or blank) for k in picks)]}

    # ---- managers ----------------------------------------------------------------------------------------------------
    managers = []
    recent_obs = {}
    for o in sorted(obs, key=lambda o: o["d"], reverse=True):
        lst = recent_obs.setdefault(o["t"], [])
        if len(lst) < 40:
            f = {h: quality.forward(U, bench, o, h, U.dates[-1]) for h in (5, 20)}
            lst.append({"k": o["k"], "d": o["d"], "side": o["side"], "pct": round(o["pct"], 5),
                        "ex": {str(h): (round(v["ex"], 4) if v else None) for h, v in f.items()}})
    fy = {f: v for f, v in load(D + "/fundytd.json", {}).items() if v["asof"][:4] == E[:4]}     # this year's returns only
    for t, tm in U.teams.items():
        st = tstats.get(t, {})
        ys = [fy[f]["ytd"] for f in tm["funds"] if f in fy and fy[f]["ytd"] is not None]
        managers.append({"t": t, "name": tm["name"], "co": tm["company"], "style": tm["style"], "basis": tm["basis"],
                         "note": tm.get("note", ""), "funds": tm["funds"], "quality": q[t],
                         "buy": {str(h): v for h, v in st.get("buy", {}).items()},
                         "sell": {str(h): v for h, v in st.get("sell", {}).items()},
                         "perf": {f: fundperf.get(f) for f in tm["funds"] if fundperf.get(f)},
                         "ytd": {"avg": round(sum(ys) / len(ys), 5), "n": len(ys)} if ys else None,
                         "ytd_f": {f: fy[f]["ytd"] for f in tm["funds"] if f in fy},
                         "ytd_asof": max((fy[f]["asof"] for f in tm["funds"] if f in fy), default=None),
                         "obs": sum(1 for o in obs if o["t"] == t), "recent": recent_obs.get(t, [])})

    # ---- ETF universe -----------------------------------------------------------------------------------------------
    health = load(D + "/health.json", {"funds": {}, "runs": []})
    meth = {}
    for (fid, d), p in pairs.items():
        if d > cal.add(E, -20):
            meth.setdefault(fid, []).append(p.get("method", "skipped"))
    funds_out = []
    for fid, fc in U.cfg.items():
        e = U.at(fid, E)
        h = health.get("funds", {}).get(fid, {})
        ms = meth.get(fid, [])
        so_share = sum(1 for m in ms if m == "shares outstanding") / len(ms) if ms else 0
        tm = U.teams[U.team_of[fid]]
        funds_out.append({"id": fid, "name": load(D + "/funds.json", {}).get(fid, {}).get("name") or fc.get("name", fid),
                          "issuer": fc["issuer"], "team": tm["name"], "style": tm["style"], "conv": fc.get("conv", "close"),
                          "last": e.date if e else None, "fresh": bool(e and e.date == E), "aum": round(e.aum) if e else None,
                          "n": len(e.pos) if e else None, "so": bool(e and e.meta.get("so")), "so_share": round(so_share, 2),
                          "flags": U.flags.get(fid, [])[-3:], "fails": h.get("fails", 0), "last_error": h.get("last_error", ""),
                          "last_ok": h.get("last_ok"), "perf": fundperf.get(fid),
                          "bench": (fundperf.get(fid) or {}).get("bench") or quality.fund_benchmark(fc.get("name") or tm["name"]),
                          "legacy": bool(fc.get("legacy"))})
    covhist = [{"d": d, "share": round(U.coverage(d)[0], 3), "fresh": U.coverage(d)[1], "active": U.coverage(d)[2]} for d in U.dates]

    # ---- write -------------------------------------------------------------------------------------------------------
    meta = {"method": METHOD_VERSION, "built": now_iso(), "asof": E, "latest_file": U.dates[-1], "coverage": round(cov, 3),
            "fresh": nf, "active": na, "funds": len(U.cfg), "teams": len(U.teams), "history_days": len(U.dates),
            "first_date": U.dates[0], "windows": list(score.WINDOWS), "weeks_made": made, "live_from": live_from,
            "weights": score.WEIGHTS, "composite": score.COMPOSITE,
            "value_cfg": {"version": value.CFG["version"], "categories": value.CFG["categories"],
                          "metrics": {m: {"cat": v["cat"], "label": v["label"], "weight": v["weight"]} for m, v in value.CFG["metrics"].items()}}}
    save(out + "/rankings.json", {"meta": meta, "rows": rows})
    save(out + "/detail.json", detail)
    save(out + "/managers.json", {"meta": meta, "rows": managers})
    save(out + "/sectors.json", {"meta": meta, "windows": sectors, "series": sector_series, "etf": etf_flows})
    perf_out = {"meta": meta, "labels": {"C": "Top 10 by score", "SPY": "S&P 500 (SPY)"}, "stats": stats,
                "series": {sid: (s["values"] if s else []) for sid, s in sims.items()},
                "logs": {sid: (s["log"] if s else []) for sid, s in sims.items()},
                "weeks": [{"R": w["R"], "picks": w["strategies"].get("C", []),
                           "at": (fills.get(w["R"]) or {}).get("local") or "close"} for w in trade_weeks]}
    save(out + "/performance.json", perf_out)
    save(out + "/universe.json", {"meta": meta, "funds": funds_out, "coverage": covhist,
                                  "runs": health.get("runs", [])[-30:]})
    save(out + "/summary.json", {"meta": meta, "today": today, "official": official[-1] if official else None,
                                 "previous": official[-2]["R"] if len(official) > 1 else None,
                                 "next": next_R, "weeks": [w["R"] for w in official]})
    print("ics build: as of %s, coverage %d%% (%d/%d funds), %d stocks scored, %d eligible, weeks %s" % (
        E, round(cov * 100), nf, na, len(rows), sum(r["elig"] for r in rows), [w["R"] for w in weekly]))


if __name__ == "__main__":
    build(sys.argv[1].rstrip("/"), sys.argv[2].rstrip("/"))
