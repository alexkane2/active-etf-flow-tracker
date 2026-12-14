"""Value Score (VS-2.0): high-quality, undervalued companies at the early stage of a recovery.

Five categories, each 0..100, blended with the weights in pipeline/value_config.json:

  Fundamental undervaluation 30%  forward P/E (absolute and vs industry), trailing P/E vs its own ~3-year median,
                                  free cash flow yield, EV/EBITDA vs industry (price/book for financials)
  Bottom proximity           20%  a real sell-off from the 52-week high, while still near (not at) the 52-week low
  Recovery momentum          20%  5-day and 1-month change, price vs 20/50-day averages, 20-day average slope,
                                  higher lows, 1-month strength vs the S&P 500
  Financial quality          15%  margins, free cash flow, leverage, interest coverage, ROIC, operating margin vs
                                  industry (ROE and steady profits for financials)
  Earnings recovery          15%  analyst revisions, expected EPS growth, actual revenue growth, earnings surprises,
                                  operating margin trend

Every metric maps its raw value to 0..100 by straight lines between fixed points (value_config.json). Missing data is
never filled with a neutral score: a category is scored from the metrics it has, and the share of weight that had
data is reported as coverage. Below the minimum coverage a stock gets no Value Score. Weak financial quality caps the
final score so a distressed company cannot rank as exceptional value just because it is cheap.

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
    T = lambda key: _sum4(q.get(key) or [])
    B = lambda key: ((q.get(key) or [None])[0])
    rev, op, ebit, ni = T("rev"), T("op"), T("ebit"), T("ni")
    dep, ocf = T("dep"), T("ocf")
    capex_l = (q.get("capex") or [])[:4]
    capex = sum(x or 0 for x in capex_l) if len(capex_l) == 4 else None
    intr = T("int")
    cash = (B("cash") or 0) + (B("sti") or 0) if B("cash") is not None else None
    debt = (B("std") or 0) + (B("ltd") or 0) if q else None
    eq = B("eq")
    if not q:
        why_fin = "no financial statements"
    else:
        why_fin = "statement item not reported"
    fcf = ocf + capex if ocf is not None and capex is not None else None
    ebitda = ebit + dep if ebit is not None and dep is not None else (ebit if ebit is not None and dep is None and kind == "fin" else None)
    if mcap and fcf is not None:
        R["fcfy"] = fcf * 1000 / mcap
    else:
        why["fcfy"] = why_fin if mcap else "no market value"
    if mcap and ebitda is not None and debt is not None and cash is not None:
        R["_ev_ebitda"] = (mcap + (debt - cash) * 1000) / (ebitda * 1000) if ebitda > 0 else None
        R["_ebitda_neg"] = ebitda <= 0
    else:
        why["ev_ind"] = why_fin
    if mcap and eq and eq > 0:
        R["_pb"] = mcap / (eq * 1000)
    elif eq is not None and eq <= 0:
        R["_pb_negeq"] = True
    else:
        why["pb_ind"] = why_fin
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
        ic = debt + eq - cash
        if ic > 0:
            R["roic"] = ebit * (1 - CFG["tax_rate"]) / ic
        else:
            why["roic"] = "invested capital is negative"
    else:
        why["roic"] = why_fin
    if ni is not None and eq and eq > 0:
        R["roe"] = ni / eq
    else:
        why["roe"] = why_fin
    nis = (q.get("ni") or [])[:4]
    if len(nis) == 4 and all(x is not None for x in nis):
        R["profq"] = float(sum(1 for x in nis if x > 0))
    else:
        why["profq"] = why_fin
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
def score_all(raw, groups):
    """raw: {k: (R, why, kind)}; groups: {k: (industry, sector)}. Returns {k: row} with categories and breakdown."""
    # industry medians for the relative metrics (industry if it has enough peers, else sector, else everyone)
    rel = {"fpe_ind": "fpe", "ev_ind": "_ev_ebitda", "pb_ind": "_pb", "opm_ind": "_opm"}
    med = {}
    for m, src in rel.items():
        vals = {k: R.get(src) for k, (R, _, kind) in raw.items() if R.get(src) and R.get(src) > 0
                and not (m in ("ev_ind",) and kind == "fin") and not (m == "pb_ind" and kind != "fin")}
        by_i, by_s = {}, {}
        for k, v in vals.items():
            by_i.setdefault(groups[k][0], []).append(v)
            by_s.setdefault(groups[k][1], []).append(v)
        allm = _median(list(vals.values()))
        for k in raw:
            i, s = groups[k]
            if len(by_i.get(i, [])) >= CFG["peer_min"]:
                med[(m, k)] = (_median(by_i[i]), "industry")
            elif len(by_s.get(s, [])) >= CFG["peer_min"]:
                med[(m, k)] = (_median(by_s[s]), "sector")
            else:
                med[(m, k)] = (allm, "all stocks")
    out = {}
    M = CFG["metrics"]
    for k, (R, why, kind) in raw.items():
        skip = set(CFG["financials_skip"] if kind == "fin" else CFG["nonfinancials_skip"])
        if kind == "reit":
            skip |= set(CFG["reit_skip"])
        val, notes = {}, dict(why)
        # relative metrics
        if "fpe" in R:
            if R.get("fpe_score0"):
                val["fpe_ind"] = None
            elif R["fpe"] and med.get(("fpe_ind", k), (None,))[0]:
                val["fpe_ind"] = R["fpe"] / med[("fpe_ind", k)][0]
        if "_ev_ebitda" in R:
            val["ev_ind"] = None if R["_ev_ebitda"] is None else (R["_ev_ebitda"] / med[("ev_ind", k)][0] if med.get(("ev_ind", k), (None,))[0] else None)
        if "_pb" in R and med.get(("pb_ind", k), (None,))[0]:
            val["pb_ind"] = R["_pb"] / med[("pb_ind", k)][0]
        elif R.get("_pb_negeq"):
            val["pb_ind"] = None
        if "_opm" in R and med.get(("opm_ind", k), (None,))[0]:
            val["opm_ind"] = max(0.0, R["_opm"]) / med[("opm_ind", k)][0]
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
            if m == "fpe" and R.get("fpe_score0"):
                s = 0.0
            parts[m] = {"s": round(s, 1), "v": None if v is None else round(v, 4)}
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
                                                                   for x in ("_price", "_hi", "_lo", "_pe_ttm", "_pe_med", "_ev_ebitda", "_pb", "_opm") if R.get(x) is not None}}
        row["vinfo"]["peers"] = {m: [round(med[(m, k)][0], 3), med[(m, k)][1]] for m in rel if med.get((m, k), (None,))[0]}
        if cov >= CFG["min_coverage"]:
            w = sum(CFG["categories"][c]["weight"] for c in cats if cats[c]["s"] is not None)
            v = sum(CFG["categories"][c]["weight"] * cats[c]["s"] for c in cats if cats[c]["s"] is not None) / w
            cap = None
            qs = cats["quality"]["s"]
            if qs is not None:
                for lim, mx in CFG["distress_caps"]:
                    if qs < lim and v > mx:
                        v, cap = mx, "Capped at %d: financial quality %d is below %d" % (mx, qs, lim)
                        break
            elif v > CFG["no_quality_cap"]:
                v, cap = CFG["no_quality_cap"], "Capped at %d: no financial statements to confirm the company is healthy" % CFG["no_quality_cap"]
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
    px, eps, fund, hist = ld("value_px.json"), ld("value_eps.json"), ld("value_fund.json"), ld("value_eps_hist.json")
    spy = (ld("bench.json") or {}).get("SPY", {})
    raw, groups = {}, {}
    for k in keys:
        if not px.get(k):
            continue
        kind = kind_of(sector(k), industry(k))
        R, why = raw_metrics(k, px[k], eps.get(k), fund.get(k), hist.get(k), mcap(k), spy, kind)
        raw[k] = (R, why, kind)
        groups[k] = (industry(k) or sector(k), sector(k))
    return score_all(raw, groups)
