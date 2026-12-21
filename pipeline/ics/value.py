"""Value Score (VS-3.0): a good business at a good price, with a smaller nudge from the share price itself.

  Business value    70%  free cash flow yield 45%, return on invested capital 35%, net debt / EBITDA 20%
  Price opportunity 30%  half: a real sell-off from the 52-week high while still near the 52-week low;
                         half: recovery momentum (short-term changes, averages, higher lows, strength vs the S&P 500)

Cash flow yield and ROIC blend the last 4 quarters (half) with the average of up to 3 fiscal years (half), so one boom
year cannot carry a stock. Cash flow is limited to EBITDA, so customer deposits do not count as earnings. The three business metrics are scored half against industry peers and half on a fixed scale
(value_config.json), so the best of a poor group does not look cheap. A negative reading gets
no credit for beating its peers. For banks, insurers and other financials these metrics do not apply, so the nearest
equivalents take the same weights: earnings yield, return on equity, and equity as a share of assets.

With these weights a business score under about 57 can never reach 70 ("Strong") however good the price action is.
Missing data is never filled with a neutral score: the rest is re-weighted, coverage is reported, and below the
minimum coverage a stock gets no Value Score. The weights are a judgement, not a fitted result: a rough test on
2024-2026 prices could not tell the candidate blends apart.

Independent of ETF buying, conviction and manager activity. Data: Nasdaq (see pipeline/valuedata.py) and SPY closes.
"""
import datetime
import json
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = json.load(open(os.path.join(HERE, "value_config.json")))
MONTH, YEAR = 21, 252


def interp(points, x):
    if x is None:
        return None
    if x <= points[0][0]:
        return float(points[0][1])
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0) if x1 != x0 else float(y1)
    return float(points[-1][1])


def label(v):
    for lim, lab in CFG["labels"]:
        if v >= lim:
            return lab
    return CFG["labels"][-1][1]


def _median(v):
    v = sorted(x for x in v if x is not None)
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def _days(a, b):
    return (datetime.date.fromisoformat(b) - datetime.date.fromisoformat(a)).days


def _sum4(vals):
    v = vals[:4]
    return sum(v) if len(v) == 4 and all(x is not None for x in v) else None


def _blend(now, years):
    """Half the last 4 quarters, half the average fiscal year (all of it now when there is no yearly history)."""
    return now if not years else (now + sum(years) / len(years)) / 2


def _own_cash(fcf, ebitda):
    """Free cash flow, limited to EBITDA: anything above that is customers' or suppliers' money (deposits, prepayments)
    or pay in shares, not cash the business earned for its owners."""
    return fcf if ebitda is None else min(fcf, max(ebitda, 0))


def _roic(ebit, ic):
    """After-tax operating profit over invested capital, held to -100%..100%. When cash exceeds the capital invested
    the ratio has no meaning, so only the sign of the profit counts."""
    if ic <= 0:
        return 1.0 if ebit > 0 else -1.0
    return max(-1.0, min(1.0, ebit * (1 - CFG["tax_rate"]) / ic))


def year_total(f, key):
    """The last 12 months of a flow (cash flow, profit): the source's own 12-month figure when it is up to date (checked
    against a second source, it is right more often than adding up quarters); else four quarters in a row; else the
    latest fiscal year, which is all that companies reporting twice a year have."""
    q, t, a = (f or {}).get("q") or {}, (f or {}).get("t") or {}, (f or {}).get("a") or {}
    newest = max([x for p in (q, t, a) for x in p.get("d") or [] if x], default=None)
    first = lambda p, old: (p[key][0] if (p.get("d") or [None])[0] and _days(p["d"][0], newest) <= old
                            and (p.get(key) or [None])[0] is not None else None)
    if first(t, 8) is not None:
        return first(t, 8)
    d = (q.get("d") or [])[:4]
    if len(d) == 4 and all(d) and 240 <= _days(d[3], d[0]) <= 310 and _sum4(q.get(key) or []) is not None:
        return _sum4(q[key])
    return first(t, 200) if first(t, 200) is not None else first(a, 400)


def latest(f, key):
    """The newest balance sheet figure: last quarter, else last fiscal year."""
    for p in ("q", "a"):
        v = (((f or {}).get(p) or {}).get(key) or [None])[0]
        if v is not None:
            return v
    return None


# ---- raw measurements for one stock -------------------------------------------------------------------------------
def raw_metrics(k, px, eps, fund, hist, mcap, spy, kind):
    """Raw inputs (None when not available) and notes explaining what is missing.

    px {date: close}; eps from value_eps.json; fund from value_fund.json; hist {date: forward EPS};
    mcap dollars; spy {date: close}; kind "fin", "reit" or "other"."""
    R, why = {}, {}
    days = sorted(px)
    price = px[days[-1]] if days else None
    R["_price"], R["_asof"] = price, days[-1] if days else None

    # -- prices: bottom proximity and momentum
    if len(days) >= CFG["min_price_days"]:
        yr = [px[d] for d in days[-YEAR:]]
        hi, lo = max(yr), min(yr)
        R["dd"] = 1 - price / hi
        R["up"] = price / lo - 1
        R["_hi"], R["_lo"] = hi, lo
    else:
        why["dd"] = why["up"] = "less than %d days of prices" % CFG["min_price_days"]
    c = [px[d] for d in days]
    if len(c) >= 60:
        R["r5"] = c[-1] / c[-6] - 1
        R["r21"] = c[-1] / c[-1 - MONTH] - 1
        ma20 = sum(c[-20:]) / 20
        ma20_5 = sum(c[-25:-5]) / 20
        R["ma20"] = c[-1] / ma20 - 1
        R["ma50"] = c[-1] / (sum(c[-50:]) / 50) - 1
        R["slope20"] = ma20 / ma20_5 - 1
        R["hl"] = min(c[-10:]) / min(c[-30:-10]) - 1
        sd = sorted(d for d in spy if d <= days[-1])
        if len(sd) > MONTH:
            R["rs"] = R["r21"] - (spy[sd[-1]] / spy[sd[-1 - MONTH]] - 1)
        else:
            why["rs"] = "no S&P 500 prices"
    else:
        for m in ("r5", "r21", "ma20", "ma50", "slope20", "hl", "rs"):
            why[m] = "less than 60 days of prices"

    # -- forward earnings
    fwd = (eps or {}).get("fwd")
    if fwd is not None and price:
        R["fpe"] = price / fwd if fwd > 0 else None
        R["_fwd_loss"] = fwd <= 0
        if fwd <= 0:
            R["fpe_score0"] = True
    else:
        why["fpe"] = why["fpe_ind"] = "no earnings estimates"

    # -- statements (Nasdaq figures are in thousands of dollars)
    q = (fund or {}).get("q") or {}
    a = (fund or {}).get("a") or {}
    T = lambda key: year_total(fund, key)
    B = lambda key: latest(fund, key)
    rev, op, ebit, ni = T("rev"), T("op"), T("ebit"), T("ni")
    dep, ocf = T("dep"), T("ocf")
    intr = T("int")
    cash = (B("cash") or 0) + (B("sti") or 0) if B("cash") is not None else None
    debt = (B("std") or 0) + (B("ltd") or 0) if q or a else None
    eq = B("eq")
    if not q and not a:
        why_fin = "no financial statements"
    else:
        why_fin = "statement item not reported"
    fcf = T("fcf")
    ebitda = ebit + dep if ebit is not None and dep is not None else (ebit if ebit is not None and dep is None and kind == "fin" else None)
    if mcap and fcf is not None:
        ys = []
        for i in range(min(3, len(a.get("d") or []))):
            g = lambda key: (a.get(key) or [None] * 4)[i]
            if g("fcf") is not None:
                ys.append(_own_cash(g("fcf"), None if g("ebit") is None else g("ebit") + (g("dep") or 0)))
        fcf = _own_cash(fcf, ebitda)
        R["_fcfy_now"] = fcf * 1000 / mcap
        R["fcfy"] = _blend(R["_fcfy_now"], [f * 1000 / mcap for f in ys])
    else:
        why["fcfy"] = why_fin if mcap else "no market value"
    if rev and rev > 0:
        if ni is not None:
            R["npm"] = ni / rev
        if fcf is not None:
            R["fcfm"] = fcf / rev
        if op is not None:
            R["_opm"] = op / rev
    for m in ("npm", "fcfm"):
        if m not in R:
            why[m] = why_fin
    if debt is not None and cash is not None and ebitda is not None:
        nd = debt - cash
        R["lev"] = (nd / ebitda if ebitda > 0 else (0.0 if nd <= 0 else 99.0)) if nd > 0 else 0.0
    else:
        why["lev"] = why_fin
    if ebit is not None:
        if not intr or intr <= 0:
            R["cov"] = 100.0 if ebit > 0 else 0.0
        else:
            R["cov"] = ebit / intr
    else:
        why["cov"] = why_fin
    if ebit is not None and debt is not None and cash is not None and eq is not None:
        ys = []
        for i in range(min(3, len(a.get("d") or []))):
            g = lambda key: (a.get(key) or [None] * 4)[i]
            if None not in (g("ebit"), g("eq"), g("cash")):
                ys.append(_roic(g("ebit"), (g("std") or 0) + (g("ltd") or 0) + g("eq") - g("cash") - (g("sti") or 0)))
        R["_roic_now"] = _roic(ebit, debt + eq - cash)
        R["roic"] = _blend(R["_roic_now"], ys)
    else:
        why["roic"] = why_fin
    yr_ni = (a.get("ni") or [])[:3]
    if ni is not None and mcap:
        # profit belongs to the listed shares only; partners' units (IBKR, BX, TPG) are in the market value but not in it
        own = ((fund or {}).get("shares") or 0) * (price or 0)
        own = own if (fund or {}).get("cur") == "USD" and mcap / 10 < own < mcap / 1.15 else mcap
        R["ey"] = _blend(ni * 1000 / own, [x * 1000 / own for x in yr_ni if x is not None])
    else:
        why["ey"] = why_fin if mcap else "no market value"
    if ni is not None and eq and eq > 0:
        clip = lambda x: max(-1.0, min(1.0, x))
        R["roe"] = _blend(clip(ni / eq), [clip(n / e) for n, e in zip(yr_ni, (a.get("eq") or [])[:3]) if n is not None and e and e > 0])
    else:
        why["roe"] = why_fin
    if eq is not None and B("ta"):
        R["cushion"] = eq / B("ta")
    else:
        why["cushion"] = why_fin
    # operating margin now vs a fiscal year that ended about a year before the latest quarter
    ad, ar, ao = a.get("d") or [], a.get("rev") or [], a.get("op") or []
    qd = (q.get("d") or [None])[0]
    if R.get("_opm") is not None and qd:
        old = sorted(((abs(_days(d, qd) - 365), d, r, o) for d, r, o in zip(ad, ar, ao)
                      if d and r and r > 0 and o is not None and 250 <= _days(d, qd) <= 650))
        if old:
            R["opm_trend"] = R["_opm"] - old[0][3] / old[0][2]
        else:
            why["opm_trend"] = "no fiscal year a year earlier"
    else:
        why["opm_trend"] = why_fin

    # -- own P/E history from reported quarterly EPS (about 3 fiscal years) and quarter-end prices
    rv = (fund or {}).get("rev") or []
    qend = (fund or {}).get("qend") or {}
    if len(rv) >= 8:
        def price_on(d):
            if d in px:
                return px[d]
            near = [(abs(_days(x, d)), x) for x in list(qend) + [y for y in days if abs(_days(y, d)) <= 7]]
            near = [n for n in near if n[0] <= 46]
            if not near:
                return None
            x = min(near)[1]
            return px.get(x) or qend.get(x)
        ttm = []
        for i in range(3, len(rv)):
            four = rv[i - 3:i + 1]
            if _days(four[0][0], four[-1][0]) <= 400 and all(f[1] is not None for f in four):
                ttm.append((rv[i][0], sum(f[1] for f in four), four))
        pes = []
        for d, e, _ in ttm[:-1]:
            p = price_on(d)
            if p and e > 0:
                pes.append(p / e)
        if ttm and ttm[-1][1] > 0 and len(pes) >= 4 and price:
            R["_pe_ttm"] = price / ttm[-1][1]
            R["_pe_med"] = _median(pes)
            R["pe_hist"] = R["_pe_ttm"] / R["_pe_med"]
        elif ttm and ttm[-1][1] <= 0:
            R["pe_hist"] = 99.0
            R["_pe_loss"] = True
        else:
            why["pe_hist"] = "not enough earnings history"
        revs = [r[2] for r in rv[-8:]]
        if len(rv) >= 8 and all(x for x in revs) and _days(rv[-8][0], rv[-1][0]) <= 760:
            R["revg"] = sum(revs[4:]) / sum(revs[:4]) - 1
        else:
            why["revg"] = "not enough revenue history"
    else:
        why["pe_hist"] = why["revg"] = "not enough earnings history"

    # -- analysts: revisions, growth, surprises
    fc = (fund or {}).get("fc") or {}
    yrs = fc.get("yr") or []
    if len(yrs) >= 2 and yrs[1][2]:
        up = sum((r[3] or 0) for r in yrs[:2])
        dn = sum((r[4] or 0) for r in yrs[:2])
        R["rev30"] = (up - dn) / max(1, yrs[1][2])
        e0, e1 = yrs[0][1], yrs[1][1]
        if e0 is not None and e1 is not None:
            R["epsg"] = (e1 / e0 - 1) if e0 > 0 else (1.0 if e1 > 0 else -1.0)
    else:
        why["rev30"] = why["epsg"] = "no yearly estimates"
    hs = sorted((hist or {}).items())
    if hs and fwd:
        old = [v for d, v in hs if _days(d, hs[-1][0]) >= 85]
        if old and old[-1] and old[-1] > 0:
            R["rev90"] = fwd / old[-1] - 1
        else:
            why["rev90"] = "our estimate history starts Dec 14, 2026 (needs 90 days)"
    else:
        why["rev90"] = "our estimate history starts Dec 14, 2026 (needs 90 days)"
    sur = [(c0, a0) for c0, a0 in (eps or {}).get("sur") or [] if c0]
    if len(sur) >= 2:
        R["sur"] = sum((a0 - c0) / abs(c0) for c0, a0 in sur) / len(sur)
    else:
        why["sur"] = "no earnings surprise history"
    return R, why


# ---- score -----------------------------------------------------------------------------------------------------------
def _peer_rank(vals, groups, high):
    """{k: (0..100 rank, "industry" | "sector" | "all stocks")}; ties share the middle rank. Peers: the industry if it has enough
    scored stocks, else the sector, else everyone."""
    by = [{}, {}]
    for k, v in vals.items():
        for n in (0, 1):
            by[n].setdefault(groups[k][n], []).append(v)
    out = {}
    for k, v in vals.items():
        x, scope = list(vals.values()), "all stocks"
        for n, name in ((0, "industry"), (1, "sector")):
            if len(by[n][groups[k][n]]) >= CFG["peer_min"]:
                x, scope = by[n][groups[k][n]], name
                break
        p = 100 * (sum(y < v for y in x) + .5 * sum(y == v for y in x)) / len(x)
        out[k] = (p if high else 100 - p, scope)
    return out


def score_all(raw, groups):
    """raw: {k: (R, why, kind)}; groups: {k: (industry, sector)}. Returns {k: row} with categories and breakdown."""
    M = CFG["metrics"]
    _skip = lambda kind: CFG["financials_skip"] if kind == "fin" else CFG["nonfinancials_skip"]
    rank = {m: _peer_rank({k: R[m] for k, (R, _, kind) in raw.items()
                             if m not in _skip(kind) and R.get(m) is not None}, groups,
                          spec["peer"] == "high") for m, spec in M.items() if spec.get("peer")}
    out = {}
    for k, (R, why, kind) in raw.items():
        skip = _skip(kind)
        val, notes = {}, dict(why)
        for m in M:
            if m in R and m not in val and not m.startswith("_"):
                val[m] = R[m]
        parts, cats = {}, {}
        for m, spec in M.items():
            if m in skip:
                continue
            have = m in val
            if not have:
                parts[m] = {"s": None, "note": notes.get(m, "not available")}
                continue
            v = val[m]
            # a loss or negative base is real data and scores 0, never neutral
            s = 0.0 if v is None else interp(spec["points"], v)
            parts[m] = {"v": None if v is None else round(v, 4)}
            if k in rank.get(m, {}):
                pr, scope = rank[m][k]
                parts[m].update(p=round(pr, 1), scope=scope)
                if v > 0 or M[m]["peer"] == "low":          # losing money is not made good by peers losing more
                    s = CFG["peer_share"] * pr + (1 - CFG["peer_share"]) * s
            parts[m]["s"] = round(s, 1)
        for c, cs in CFG["categories"].items():
            ms = [m for m in parts if M[m]["cat"] == c]
            tot = sum(M[m]["weight"] for m in ms)
            got = [m for m in ms if parts[m]["s"] is not None]
            w = sum(M[m]["weight"] for m in got)
            cats[c] = {"s": round(sum(M[m]["weight"] * parts[m]["s"] for m in got) / w, 1) if w else None,
                       "cov": round(w / tot, 2) if tot else 0.0}
            if c == "bottom" and len(got) == 2:                 # both are needed: a sell-off AND still near the low
                cats[c]["s"] = round((parts["dd"]["s"] * parts["up"]["s"]) ** 0.5, 1)
        cov = sum(CFG["categories"][c]["weight"] * cats[c]["cov"] for c in cats)
        row = {"vs": None, "vl": "Insufficient data", "vcov": round(cov, 2), "vc": cats, "vm": parts,
               "vkind": kind, "vasof": R.get("_asof"), "vinfo": {x: (round(R[x], 4) if isinstance(R.get(x), float) else R.get(x))
                                                                   for x in ("_price", "_hi", "_lo", "_pe_ttm", "_pe_med", "_fcfy_now", "_roic_now") if R.get(x) is not None}}
        for g in CFG["groups"]:
            cs = [c for c in cats if CFG["categories"][c]["group"] == g and cats[c]["s"] is not None]
            w = sum(CFG["categories"][c]["weight"] for c in cs)
            row.setdefault("vg", {})[g] = round(sum(CFG["categories"][c]["weight"] * cats[c]["s"] for c in cs) / w, 1) if w else None
        # the cash-flow (or book value) reading is what makes this a value score: without it there is no score
        if cov >= CFG["min_coverage"] and cats["under"]["s"] is not None:
            w = sum(CFG["categories"][c]["weight"] for c in cats if cats[c]["s"] is not None)
            v = sum(CFG["categories"][c]["weight"] * cats[c]["s"] for c in cats if cats[c]["s"] is not None) / w
            cap = None
            if cov < CFG["partial_coverage"] and v > CFG["partial_cap"]:
                v, cap = CFG["partial_cap"], "Capped at %d: only %d%% of the data is available" % (CFG["partial_cap"], round(cov * 100))
            row["vs"], row["vl"] = round(v, 1), label(v)
            if cap:
                row["vcap"] = cap
            if cov < CFG["partial_coverage"]:
                row["vpartial"] = True
        out[k] = row
    return out


def kind_of(sector, industry):
    i = (industry or "").lower()
    if "real estate investment trust" in i or "reit" in i or sector == "Real Estate":
        return "reit"
    if sector == "Financials":
        return "fin"
    return "other"


def load_and_score(D, keys, sector, industry, mcap):
    """Read the saved data and score the given tickers. sector/industry/mcap: functions of a ticker."""
    ld = lambda n: json.load(open("%s/%s" % (D, n))) if os.path.exists("%s/%s" % (D, n)) else {}
    px, cap, fund = ld("value_px.json"), ld("value_cap.json"), ld("value_fin.json")
    spy = (ld("bench.json") or {}).get("SPY", {})
    us = ld("us.json")
    raw, groups = {}, {}
    for k in keys:
        if not px.get(k) or (us.get(k) or [0, 0, "c"])[2] == "p":      # preferred shares are not a claim on the business
            continue
        kind = kind_of(sector(k), industry(k))
        worth = cap[k]["sh"] * px[k][max(px[k])] if k in cap else mcap(k)
        R, why = raw_metrics(k, px[k], None, fund.get(k), None, worth, spy, kind)
        raw[k] = (R, why, kind)
        groups[k] = (industry(k) or sector(k), sector(k))
    return score_all(raw, groups)
