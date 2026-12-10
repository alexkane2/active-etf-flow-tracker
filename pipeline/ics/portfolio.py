"""Active Conviction 10: eligibility, the weekly 10-stock recommendation (strict and buffered) and the model portfolios
used by the strategy performance engine."""
from . import cal, score

N_HOLD = 10
SECTOR_MAX = 3            # 30% of a 10-stock equal-weight portfolio
MIN_MCAP = 2e9
MIN_TEAMS = 3
MIN_DOLLAR_VOL = 20e6     # average daily dollar volume
MIN_COVERAGE = 0.70       # share of the fund universe updated for the signal date
BUFFER_RANK = 20
ELIG_WINDOW = 10          # team counts and net buying for eligibility use the 10-trading-day window


def eligibility(U, k, E, w10, comp):
    """List of reasons a stock is NOT eligible (empty list = eligible), plus notes."""
    why, notes = [], []
    us = U.us.get(k)
    r = w10.get(k)
    if not us:
        why.append("not US-listed")
    elif us[2] != "c":
        why.append("not a common stock or ADR")
    if us and us[0] < MIN_MCAP:
        why.append("market cap under $2B")
    if not r or r["tb"] < MIN_TEAMS:
        why.append("fewer than 3 independent teams buying")
    if not r or r["net"] <= 0:
        why.append("no net discretionary buying")
    if r and r["cl"] == "Low":
        why.append("low data confidence")
    vol = U.volume(k, E)
    if vol is None:
        if us and us[0] >= MIN_MCAP:
            notes.append("liquidity not verified (no volume history yet)")
    elif vol < MIN_DOLLAR_VOL:
        why.append("average daily trading under $20M")
    return why, notes


def name(U, k):
    us = U.us.get(k) or []
    return U.sec.get(k, {}).get("n") or (us[4] if len(us) > 4 and us[4] else k)


def sector(U, k):
    """Sector from the funds' own classification; Nasdaq's listing sector when the funds give none."""
    us = U.us.get(k) or []
    return U.sec.get(k, {}).get("s") or (us[3] if len(us) > 3 and us[3] else "Unclassified")


def select(U, ranked, prev=None, buffered=False, info=None):
    """ranked: eligible tickers best first. prev: last week's holdings. Returns (picks, notes)."""
    picks, notes, cnt = [], [], {}
    if buffered and prev:
        top = set(ranked[:BUFFER_RANK])
        for k in prev:
            i = info.get(k, {})
            if k in top and i.get("comp", 0) >= 50 and i.get("ics5", 50) >= 40:
                s = sector(U, k)
                if cnt.get(s, 0) < SECTOR_MAX:
                    picks.append(k); cnt[s] = cnt.get(s, 0) + 1
    for k in ranked:
        if len(picks) >= N_HOLD:
            break
        if k in picks:
            continue
        s = sector(U, k)
        if cnt.get(s, 0) >= SECTOR_MAX:
            continue
        picks.append(k); cnt[s] = cnt.get(s, 0) + 1
    if len(picks) < N_HOLD:
        notes.append("Only %d stocks met every rule; %d%% is left in cash." % (len(picks), (N_HOLD - len(picks)) * 10))
    return picks, notes


def plain_top(ctx, n=N_HOLD):
    """The n highest composite scores with no eligibility rules and no sector cap: the top of the Stock Rankings table."""
    w = ctx["W"][ELIG_WINDOW]
    return sorted(ctx["info"], key=lambda k: (-ctx["info"][k]["comp"], -w.get(k, {}).get("net", 0), k))[:n]


def explain(U, k, r10, comp, quality):
    """One factual sentence on why a stock qualified."""
    if not r10:
        return "No team trades in the last 10 trading days; the score comes from earlier activity."
    teams = sorted((t for t in r10.get("teams", []) if t["sign"] > 0), key=lambda t: -t["pct"])
    names = [U.teams[t["t"]]["name"] for t in teams[:3]]
    big = teams[0] if teams else None
    s = "%d independent teams from %d %s bought over 10 trading days (%s%s), net $%s." % (
        r10["tb"], r10["cb"], "company" if r10["cb"] == 1 else "companies", ", ".join(names),
        " and others" if len(teams) > 3 else "", _usd(r10["net"]))
    if big:
        s += " Largest relative buyer: %s, %.2f%% of its assets." % (U.teams[big["t"]]["name"], big["pct"] * 100)
    if r10["ts"]:
        s += " %d team%s sold." % (r10["ts"], "" if r10["ts"] == 1 else "s")
    s += " Pattern: %s." % r10["pat"].lower()
    return s


def _usd(x):
    a = abs(x)
    return ("%.1fB" % (a / 1e9)) if a >= 1e9 else ("%.1fM" % (a / 1e6)) if a >= 1e6 else ("%.0fK" % (a / 1e3))


def rank_universe(U, by_date, E, quality=None, teams=None):
    """Window scores, composite and eligibility for one signal date. Returns a context dict."""
    W = {n: score.window_scores(U, by_date, E, n, quality, teams, raw=(n == ELIG_WINDOW)) for n in (5, 10, 30)}
    keys = set(W[5]) | set(W[10]) | set(W[30])
    info = {}
    for k in keys:
        comp = score.composite(W, k)
        info[k] = {"comp": comp, "ics5": W[5].get(k, {}).get("ics", 50.0), "ics10": W[10].get(k, {}).get("ics", 50.0),
                   "ics30": W[30].get(k, {}).get("ics", 50.0)}
    elig, reasons = [], {}
    for k in keys:
        why, notes = eligibility(U, k, E, W[ELIG_WINDOW], info[k]["comp"])
        reasons[k] = (why, notes)
        if not why:
            elig.append(k)
    elig.sort(key=lambda k: (-info[k]["comp"], -W[ELIG_WINDOW].get(k, {}).get("net", 0)))
    return {"W": W, "info": info, "elig": elig, "reasons": reasons}


def component_rank(ctx, comp):
    w = ctx["W"][ELIG_WINDOW]
    return sorted(ctx["elig"], key=lambda k: (-w[k]["c"][comp], -ctx["info"][k]["comp"]))
