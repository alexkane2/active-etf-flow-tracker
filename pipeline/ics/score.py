"""The score (ICS-5.0): how many full-size holdings' worth of a stock the tracked ETFs chose to buy in the last 5 trading days.

For each ETF: the weight it chose to add to the stock (its trades as a share of the ETF, so price moves and investor money
are out) divided by a full-size holding in that ETF: its average holding, or the stock's own weight if that is larger. So +1
is a brand new full-size holding, -1 is selling a full-size one completely, and +0.2 is making the holding a fifth of itself bigger. An
ETF can never count for more than 1 either way, because it cannot buy more than the whole holding or sell more than it has.
The score is the plain sum over all ETFs. Neither the size of an ETF nor how many stocks it holds gives it more say.

Votes, weight, dollars, persistence, existing conviction and entries/exits are still calculated for reference (row["c"]) but
do not count. See METHODOLOGY.md for every constant below. In this file a "team" is one voter, which is one ETF.
"""
import math

from . import cal

WINDOWS = (1, 5, 20, 30, 60)
SCORE_WINDOW = 5         # trading days
TEAM_MIN = 1e-5          # an ETF counts as a buyer or seller once its net trade is at least 0.1 bp of its assets
SIZE_CAP = 0.0025        # reference only: one ETF's trade is capped at 0.25% of its assets
SIZE_SCALE = 0.01        # tanh scale: twice the 27-team value (0.005), because summed trade sizes run about twice as large
DOLLAR_CAP = 0.001       # reference only: one ETF's net dollars are capped at 0.1% of the company's market value (at most ~0.46 alone)
DOLLAR_SCALE = 0.002     # tanh scale for net dollars / market cap; summed dollars did not change with one vote per ETF
CONS_SCALE = 6.0         # tanh((buying - selling) / 6): 1 net buyer 0.17, 3 0.46, 6 0.76, 10 0.93 (was 4 for 27 teams)
PERS_PRIOR = 3.0
PERS_LOOKBACK = 5        # persistence always looks at least 5 trading days back
MATERIAL_WEIGHT = 0.001  # a new position or exit needs 0.10% of the ETF's assets
CONF_LEVELS = ((0.75, "High"), (0.5, "Medium"), (0.0, "Low"))


def clamp(x, a, b):
    return a if x < a else b if x > b else x


def market_cap(U, k):
    """Company market value: the Nasdaq listing figure, else the funds' own figure, else 0 (unknown)."""
    us = U.us.get(k)
    return (us[0] if us else 0) or U.sec.get(k, {}).get("m", 0) or 0


def conf_label(x):
    for lim, lab in CONF_LEVELS:
        if x >= lim:
            return lab
    return "Low"


def window_scores(U, by_date, E, N, quality=None, teams=None, raw=False):
    """Scores for every stock with discretionary activity in the N trading days ending on E.

    quality: {team: multiplier} (default 1.0). teams: optional set of team ids to include (e.g. discretionary only).
    Returns {ticker: row}. Rows hold the five components, counts, dollars and a confidence rating.
    """
    q = quality or {}
    days = cal.back(E, N)
    dayset = set(days)
    L = max(N, PERS_LOOKBACK)
    ldays = cal.back(E, L)
    half = ldays[len(ldays) // 2]
    before = cal.prev_td(days[0])
    have = [d for d in days if d in by_date]
    hist_frac = len([d for d in days if d >= (U.dates[0] if U.dates else E)]) / N
    tassets = {}

    def assets(t):
        if t not in tassets:
            tassets[t] = U.team_assets(t, E)
        return tassets[t]

    agg = {}
    for d in ldays:
        for m in by_date.get(d, []):
            t = m["t"]
            if teams is not None and t not in teams:
                continue
            ta = agg.setdefault(m["k"], {}).setdefault(t, {"days": {}, "early": 0.0, "recent": 0.0, "usd": 0.0, "funds": {},
                                                          "cw": 0.0, "aw": 0.0, "first": {}, "kinds": set(), "ca": False})
            ta["days"][d] = ta["days"].get(d, 0.0) + m["usd"]
            if d >= half:
                ta["recent"] += m["usd"]
            else:
                ta["early"] += m["usd"]
            if d in dayset:
                ta["usd"] += m["usd"]
                ta["funds"][m["f"]] = ta["funds"].get(m["f"], 0.0) + m["usd"]
                ta["cw"] += abs(m["usd"]) * m["conf"]
                ta["aw"] += abs(m["usd"])
                ta["kinds"].add(m["kind"])
                ta["ca"] = ta["ca"] or m["ca"]
                if m["f"] not in ta["first"] or m["d"] < ta["first"][m["f"]]["d"]:
                    ta["first"][m["f"]] = m
    cov = U.coverage(E)[0] if U.dates else 0.0
    out = {}
    for k, tm in agg.items():
        active = {t: a for t, a in tm.items() if a["aw"] > 0 or ("new" in a["kinds"] or "exit" in a["kinds"])}
        if not active:
            continue
        B = S = 0.0
        nb = ns = 0
        size_sum = units = 0.0
        cv_num = cv_den = 0.0
        new_w = exit_w = act_w = 0.0
        db = ds = 0.0
        recent = early = 0.0
        teams_rows = []
        fb = fs = 0
        conf_num = conf_den = 0.0
        net = usd_sum = 0.0
        mc = market_cap(U, k)
        companies, cos_b, cos_s = set(), set(), set()
        for t, a in active.items():
            A = assets(t)
            if A <= 0:
                A = sum(U.at(f, E).aum for f in a["funds"] if U.at(f, E)) or 1.0
            qt = q.get(t, 1.0)
            pct = a["usd"] / A
            sign = 1 if pct >= TEAM_MIN else -1 if pct <= -TEAM_MIN else 0
            # team-level new position / exit: compare whole-team holdings just before the window and at its end
            new = ext = False
            if "new" in a["kinds"] or "exit" in a["kinds"]:
                held0 = held1 = 0.0
                for f in U.teams[t]["funds"]:
                    e0, e1 = U.at(f, before), U.at(f, E)
                    if e0 and k in e0.us:
                        held0 += e0.us[k][1]
                    if e1 and k in e1.us and cal.count_between(e1.date, E) <= 10:
                        held1 += e1.us[k][1]
                new = held0 == 0 and held1 / A >= MATERIAL_WEIGHT and sign > 0
                ext = held1 == 0 and held0 / A >= MATERIAL_WEIGHT and sign < 0 and not a["ca"]
            if sign == 0 and not (new or ext):
                continue
            # existing conviction: pre-trade size percentile of the position in each trading fund (dollar weighted)
            rk_num = rk_den = 0.0
            for f, m in a["first"].items():
                w = abs(a["funds"].get(f, 0.0)) or 1.0
                rk_num += w * m["rk"]
                rk_den += w
            ct = rk_num / rk_den if rk_den else 0.0
            if sign > 0:
                B += qt; nb += 1
            elif sign < 0:
                S += qt; ns += 1
            size_sum += qt * clamp(pct, -SIZE_CAP, SIZE_CAP)
            e = U.at(U.teams[t]["funds"][0], E)
            full = e.full(k, pct) if e else 0.0
            part = clamp(pct / full, -1, 1) if full else 0.0      # only rounding between days can take it past 1
            units += part
            cv_num += qt * sign * ct
            cv_den += qt * abs(sign)
            act_w += qt
            if new:
                new_w += qt
            if ext:
                exit_w += qt
            for dd, usd in a["days"].items():
                if usd / A >= TEAM_MIN:
                    db += qt
                elif usd / A <= -TEAM_MIN:
                    ds += qt
            recent += qt * a["recent"]
            early += qt * a["early"]
            fb += sum(1 for v in a["funds"].values() if v > 0)
            fs += sum(1 for v in a["funds"].values() if v < 0)
            conf_num += a["cw"]
            conf_den += a["aw"]
            net += a["usd"]
            if mc:
                usd_sum += qt * clamp(a["usd"] / mc, -DOLLAR_CAP, DOLLAR_CAP)
            companies.add(U.teams[t]["company"])
            if sign > 0:
                cos_b.add(U.teams[t]["company"])
            elif sign < 0:
                cos_s.add(U.teams[t]["company"])
            teams_rows.append({"t": t, "pct": pct, "usd": a["usd"], "sign": sign, "new": new, "exit": ext, "conv": ct, "full": full, "part": part,
                               "funds": {f: round(v) for f, v in a["funds"].items() if round(v)}})
        if not teams_rows:
            continue
        cons = math.tanh((B - S) / CONS_SCALE)
        size = math.tanh(size_sum / SIZE_SCALE)
        p0 = (db - ds) / (db + ds + PERS_PRIOR)
        accel, pattern = _pattern(p0, db, ds, recent, early, teams_rows)
        pers = clamp(p0 * (1 + 0.25 * accel), -1, 1)
        conv = cv_num / (cv_den + 1.0)
        entry = (new_w - exit_w) / (act_w + 1.0)
        usd = math.tanh(usd_sum / DOLLAR_SCALE)
        comp = {"cons": cons, "size": size, "usd": usd, "pers": pers, "conv": conv, "entry": entry}
        ics = units                                           # the score, in full-size holdings
        cw = conf_num / conf_den if conf_den else 0.6
        conf = cw * min(1.0, cov / 0.85)
        row = {"ics": round(ics, 3), "c": {c: round(v, 4) for c, v in comp.items()},
               "tb": nb, "ts": ns, "fb": fb, "fs": fs, "co": len(companies), "cb": len(cos_b), "cs": len(cos_s), "net": round(net),
               "nw": sum(1 for r in teams_rows if r["new"]), "ex": sum(1 for r in teams_rows if r["exit"]),
               "pat": pattern, "conf": round(conf, 3), "cl": conf_label(conf), "hist": round(min(1.0, hist_frac), 3),
               "days": len(have)}
        if raw:
            row["teams"] = teams_rows
        out[k] = row
    return out


def _pattern(p0, db, ds, recent, early, teams_rows):
    """Label the shape of buying or selling and return an acceleration flag (+1 stronger, -1 fading, 0)."""
    accel = 0
    if p0 > 0:
        if recent > 0 and early > 0:
            accel = 1 if recent > 1.5 * early else -1 if recent < 0.67 * early else 0
        elif recent > 0 >= early:
            accel = 1 if early < 0 else 0
        if db <= 1.0 + 1e-9 and ds == 0:
            return 0, "Single purchase"
        return accel, {1: "Accelerating accumulation", -1: "Decelerating accumulation"}.get(accel, "Repeated accumulation")
    if p0 < 0:
        if recent < 0 and early < 0:
            accel = 1 if abs(recent) > 1.5 * abs(early) else -1 if abs(recent) < 0.67 * abs(early) else 0
        elif recent < 0 <= early:
            accel = 1 if early > 0 else 0
        if ds <= 1.0 + 1e-9 and db == 0:
            return 0, "Single sale"
        return accel, {1: "Accelerating selling", -1: "Fading selling"}.get(accel, "Repeated selling")
    return 0, "Mixed" if db or ds else "No activity"


def composite(scores_by_n, k):
    """The score of one stock: its 5-day sum (0 without activity)."""
    return scores_by_n.get(SCORE_WINDOW, {}).get(k, {}).get("ics", 0.0)


def all_windows(U, by_date, E, quality=None, teams=None, windows=WINDOWS, raw_for=()):
    return {n: window_scores(U, by_date, E, n, quality, teams, raw=n in raw_for) for n in windows}
