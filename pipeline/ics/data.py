"""Point-in-time holdings store and discretionary-trade detection.

Everything here works on *effective dates*: the market close a holdings file describes. Issuers that label a file
with the next morning's date ("sod" convention: ARK, Fundstrat, Thrivent, Gotham) are shifted back one trading day.
"""
import bisect
import datetime as dt
import json
import math
import os
from statistics import median

from . import cal

NICE_SPLITS = [2, 3, 4, 5, 6, 8, 10, 15, 20, 25, 30, 40, 50, 1 / 2, 1 / 3, 1 / 4, 1 / 5, 1 / 8, 1 / 10, 1 / 20, 1 / 25,
               1 / 50, 3 / 2, 2 / 3, 5 / 4, 4 / 5]
MAX_GAP = 10                  # trading days: a pair of files further apart than this is not compared
SHARE_NOISE = 0.002           # share changes within 0.2% of the flow-expected count are rounding, not decisions
USD_NOISE = 5e-5              # and changes below 0.5 basis points of fund assets are immaterial
MATERIAL_WEIGHT = 0.001       # a new position or exit counts only at 0.10% of fund assets or more


def load(p, default):
    return json.load(open(p)) if os.path.exists(p) else default


def _iso(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def default_fetched(eff):
    """Snapshots saved before fetch times were recorded: assume the file was read the next trading morning."""
    return cal.next_td(eff) + "T11:00:00+00:00"


class Entry:
    __slots__ = ("fund", "date", "raw", "pos", "us", "meta", "fetched", "aum", "eq", "ranks")

    def __init__(self, fund, date, raw, pos, meta, fetched):
        self.fund, self.date, self.raw, self.pos, self.meta, self.fetched = fund, date, raw, pos, meta, fetched
        self.us = {}
        self.eq = sum(m for s, m in pos.values())
        tna = meta.get("tna")
        self.aum = float(tna) if tna and float(tna) > 0.5 * self.eq else self.eq
        self.ranks = sorted(m for s, m in pos.values())

    def full(self, k, chosen=0.0):
        """A full-size holding of stock k in this fund, as a share of the fund: the average holding, or the stock's own
        weight (now, or as it would be without the `chosen` change) if that is larger."""
        w = self.us[k][1] / self.aum if self.aum and k in self.us else 0.0
        avg = self.eq / self.aum / len(self.pos) if self.aum and self.pos else 0.0
        return max(w, w - chosen, avg)

    def rank(self, mv):
        """Percentile (0..1] of a position's size within this fund; 0 if not held."""
        if mv <= 0 or not self.ranks:
            return 0.0
        return bisect.bisect_right(self.ranks, mv) / len(self.ranks)


class Universe:
    def __init__(self, D, cfg, teams, cutoff=None, max_date=None):
        """cutoff: ISO time; only files fetched by then are used (point-in-time). max_date: ignore later effective dates."""
        self.D = D
        self._market = None
        # Single-theme funds ("themed" in funds_config.json) are saved every night but never vote: they can only buy their
        # own theme, so their trades do not compare a stock with the whole market. Only their closing prices are used.
        every = {f["id"]: f for f in cfg["funds"]}
        self.cfg = {i: f for i, f in every.items() if not f.get("themed")}
        # Every ETF votes on its own: one entry per fund, keyed by its ticker. teams.json only supplies the company and style
        # shown beside it; which funds share a manager plays no part in any score.
        names = load(D + "/funds.json", {})
        self.teams = {f: {"id": f, "name": names.get(f, {}).get("name") or every[f].get("name") or f, "company": t["company"],
                          "style": t["style"], "funds": [f]}
                      for t in teams["teams"] for f in t["funds"] if f in self.cfg}
        self.team_of = {f: f for f in self.teams}
        self.us = load(D + "/us.json", {})
        self.sec = load(D + "/sec.json", {})
        self.flags = {}                       # fund -> [(raw date, reason)] files left out by validation
        self.series, self.price_only = {}, {}
        cut = _iso(cutoff) if cutoff else None
        raw = {}
        for name in sorted(os.listdir(D + "/snap")):
            if not name.endswith(".json"):
                continue
            s = json.load(open("%s/snap/%s" % (D, name)))
            rd = s["date"]
            for fid, rows in s["funds"].items():
                if fid not in every:
                    continue
                meta = (s.get("meta") or {}).get(fid, {})
                conv = meta.get("conv") or every[fid].get("conv", "close")
                eff = cal.prev_td(rd) if conv == "sod" else cal.on_or_before(rd)
                if max_date and eff > max_date:
                    continue
                fetched = meta.get("fetched") or default_fetched(eff)
                if cut and _iso(fetched) > cut:
                    continue
                raw.setdefault(fid, {})[eff] = (rd, {r[0]: (r[1], r[2]) for r in rows}, meta, fetched)
        for fid, byd in raw.items():
            ser, prev = [], None
            for eff in sorted(byd):
                rd, pos, meta, fetched = byd[eff]
                if prev is not None:
                    if pos == prev.pos:
                        self.flags.setdefault(fid, []).append((rd, "duplicate of the previous file (stale)"))
                        continue
                    so0, so1 = prev.meta.get("so"), meta.get("so")
                    shrank = so0 and so1 and so1 < 0.6 * so0
                    if len(prev.pos) >= 10 and len(pos) < 0.5 * len(prev.pos) and not shrank:
                        self.flags.setdefault(fid, []).append((rd, "incomplete file (%d holdings vs %d)" % (len(pos), len(prev.pos))))
                        continue
                e = Entry(fid, eff, rd, pos, meta, fetched)
                e.us = self._fold(pos)
                ser.append(e)
                prev = e
            if ser:
                (self.series if fid in self.cfg else self.price_only)[fid] = ser
        self.dates = sorted({e.date for ser in self.series.values() for e in ser})
        self.prices = self._prices()

    # ---- identity -------------------------------------------------------------------------------------------
    def us_key(self, k):
        if k in self.us:
            return k
        if "|" in k:
            t, c = k.split("|", 1)
            if t in self.us and self.us[t][1] and self.us[t][1].lower() == c.lower():
                return t
        return None

    def _fold(self, pos):
        out = {}
        for k, (s, m) in pos.items():
            u = self.us_key(k)
            if u:
                a = out.setdefault(u, [0.0, 0.0, k == u])
                a[0] += s; a[1] += m
                a[2] = a[2] and k == u
        return out

    # ---- lookups --------------------------------------------------------------------------------------------
    def at(self, fid, d):
        """Latest entry of a fund on or before date d (None if none)."""
        ser = self.series.get(fid, [])
        i = bisect.bisect_right([e.date for e in ser], d)
        return ser[i - 1] if i else None

    def fresh_funds(self, d, within=0):
        """Funds whose latest file on or before d is at most `within` trading days old."""
        out = []
        for fid in self.series:
            e = self.at(fid, d)
            if e and cal.count_between(e.date, d) <= within:
                out.append(fid)
        return out

    def coverage(self, d):
        """Share of active funds (a file in the 20 trading days up to d) whose file for d is in."""
        active = self.fresh_funds(d, 20)
        if not active:
            return 0.0, 0, 0
        fresh = [f for f in active if self.at(f, d).date == d]
        return len(fresh) / len(active), len(fresh), len(active)

    def team_assets(self, team, d):
        tot = 0.0
        for fid in self.teams[team]["funds"]:
            e = self.at(fid, d)
            if e and cal.count_between(e.date, d) <= MAX_GAP:
                tot += e.aum
        return tot

    # ---- prices ---------------------------------------------------------------------------------------------
    def _prices(self):
        """Closing prices by stock and date: holdings-implied (US-listed lines only), then screener closes."""
        acc = {}
        for ser in [*self.series.values(), *self.price_only.values()]:
            for e in ser:
                for k, (s, m, pure) in e.us.items():
                    if pure and s > 0 and m > 0:
                        acc.setdefault(k, {}).setdefault(e.date, []).append(m / s)
        px = {k: {d: median(v) for d, v in byd.items()} for k, byd in acc.items()}
        mdir = self.D + "/market"
        if os.path.isdir(mdir):
            for name in sorted(os.listdir(mdir)):
                d = name[:10]
                for k, (p, vol) in load(os.path.join(mdir, name), {}).items():
                    if p > 0:
                        px.setdefault(k, {}).setdefault(d, p)
        return px

    def price(self, k, d, back=5):
        """Close on d, else the most recent close up to `back` trading days earlier."""
        byd = self.prices.get(k, {})
        for _ in range(back + 1):
            if d in byd:
                return byd[d]
            d = cal.prev_td(d)
        return None

    def volume(self, k, d, n=20):
        """Average daily dollar volume over the last n sessions with screener data (None if unknown)."""
        mdir = self.D + "/market"
        if not os.path.isdir(mdir):
            return None
        if self._market is None:                             # read each day's file once, not once per stock
            self._market = {x[:10]: load(os.path.join(mdir, x), {}) for x in sorted(os.listdir(mdir))}
        vals = []
        for day in [x for x in self._market if x <= d][-n:]:
            v = self._market[day].get(k)
            if v and v[0] > 0 and v[1] > 0:
                vals.append(v[0] * v[1])
        return sum(vals) / len(vals) if vals else None


# ---- discretionary trade detection ------------------------------------------------------------------------
def split_factor(s0, m0, s1, m1):
    """Share multiplier implied by a stock split between two files (1.0 if none)."""
    if not (s0 > 0 and s1 > 0 and m0 > 0 and m1 > 0):
        return 1.0
    pr = (m1 / s1) / (m0 / s0)
    if 0.7 <= pr <= 1.4:
        return 1.0
    for f in NICE_SPLITS:
        # the share count has to have moved with it: a stock that jumps 50% on news is not a reverse split
        if abs(pr * f - 1) < 0.06 and abs(math.log(s1 / s0 / f)) < abs(math.log(s1 / s0)):
            return f
    return 1.0


def flow_factor(e0, e1):
    """How much the whole fund grew or shrank from investor money between two files: (g, method, confidence 0..1, detail).

    g is the share change that fits the fund as a whole: the middle of its holdings' share changes, each counted by its
    weight in the fund (weighted median). Whatever a holding did beyond g is the manager's choice; of all possible values
    this one explains the file with the least trading. The ETF's own shares outstanding are kept for reference only: many
    issuers post them a day late, which made it look as if a fund had bought or sold everything it owns.
    """
    ratios = []
    for k, (s0, m0) in e0.pos.items():
        if k in e1.pos and s0 > 0:
            s1, m1 = e1.pos[k]
            ratios.append((s1 / (s0 * split_factor(s0, m0, s1, m1)), m0))
    ratios.sort()
    n, half, seen, g = len(ratios), sum(w for _, w in ratios) / 2, 0.0, 1.0
    for r, w in ratios:
        seen += w
        if seen >= half:
            g = r
            break
    fit = sum(w for r, w in ratios if abs(r / g - 1) <= SHARE_NOISE) / (2 * half) if half and g else 0.0
    conf = 0.25 if n < 5 else 1.0 if fit >= 0.5 else 0.6      # fit: share of the fund that moved exactly with g
    so0, so1 = e0.meta.get("so"), e1.meta.get("so")
    gap = cal.count_between(e0.date, e1.date)
    if gap > 3:
        conf *= 0.6
    elif gap > 1:
        conf *= 0.8
    return g, "weighted median of holdings", conf, {"g_so": float(so1) / float(so0) if so0 and so1 and float(so0) > 0 else None,
                                                     "fit": round(fit, 3), "n": n, "gap": gap}


def build_moves(U):
    """Every estimated discretionary position change, by effective date.

    Returns (moves_by_date, pair_info). A move is a dict with keys:
      d, f, t (the voter: the same ETF), k (US ticker), usd, pct (of fund assets), kind (new/exit/add/trim), w0, w1, rk (pre-trade size
      percentile in the fund), conf, ca (corporate action, ignored), s0, s1, gap
    """
    by_date, pairs = {}, {}
    for fid, ser in U.series.items():
        team = U.team_of.get(fid)
        for e0, e1 in zip(ser, ser[1:]):
            gap = cal.count_between(e0.date, e1.date)
            if gap > MAX_GAP:
                pairs[(fid, e1.date)] = {"skipped": "files %d trading days apart" % gap}
                continue
            g, method, conf, det = flow_factor(e0, e1)
            pairs[(fid, e1.date)] = dict(det, g=g, method=method, conf=conf, d0=e0.date)
            for k in set(e0.us) | set(e1.us):
                s0, m0, _ = e0.us.get(k, (0.0, 0.0, True))
                s1, m1, _ = e1.us.get(k, (0.0, 0.0, True))
                f = split_factor(s0, m0, s1, m1)
                s0a = s0 * f
                if s1 == s0a and s0a > 0:
                    if abs(g - 1) < 1e-9:
                        continue
                p1 = m1 / s1 if s1 > 0 else (U.price(k, e1.date, 3) or (m0 / s0 if s0 > 0 else 0))
                disc = s1 - g * s0a
                if abs(disc) <= max(2.0, SHARE_NOISE * s0a):
                    disc = 0.0
                usd = disc * p1
                pct = usd / e1.aum if e1.aum else 0.0
                if abs(pct) < USD_NOISE:
                    usd = pct = 0.0
                kind = "new" if s0a <= 0 < s1 else "exit" if s1 <= 0 < s0a else "add" if s1 > s0a else "trim"
                if kind == "new" and m1 / e1.aum < MATERIAL_WEIGHT:
                    kind = "add"                      # immaterial starter position: counts as a buy, not a new position
                if kind == "exit" and m0 / e0.aum < MATERIAL_WEIGHT:
                    kind = "trim"
                if usd == 0 and kind not in ("new", "exit"):
                    continue
                by_date.setdefault(e1.date, []).append({
                    "d": e1.date, "f": fid, "t": team, "k": k, "usd": usd, "pct": pct, "kind": kind,
                    "w0": m0 / e0.aum if e0.aum else 0.0, "w1": m1 / e1.aum if e1.aum else 0.0, "rk": e0.rank(m0),
                    "conf": conf, "ca": False, "s0": s0a, "s1": s1, "gap": gap, "split": f != 1.0})
    for d, mv in by_date.items():
        _corporate_actions(U, d, mv)
    return by_date, pairs


def _corporate_actions(U, d, moves):
    """Mass exits (cash takeovers, delistings) and same-day exit/new pairs across funds (ticker changes, stock
    mergers) are corporate actions, not investment decisions."""
    exits, news = {}, {}
    for m in moves:
        if m["kind"] == "exit":
            exits.setdefault(m["k"], []).append(m)
        elif m["kind"] == "new" or (m["s0"] == 0 and m["s1"] > 0):
            news.setdefault(m["f"], []).append(m)
    holders = {}
    for fid, ser in U.series.items():
        e1 = next((e for e in ser if e.date == d), None)
        if not e1:
            continue
        i = ser.index(e1)
        if i == 0:
            continue
        for k in ser[i - 1].us:
            holders[k] = holders.get(k, 0) + 1
    for k, ex in exits.items():
        h = max(holders.get(k, 0), len(ex))
        listed = k in U.us
        if (len(ex) >= 3 and len(ex) >= 0.8 * h) or (not listed and len(ex) >= 2 and len(ex) >= 0.6 * h):
            for m in ex:
                m["ca"] = True
    pair = {}
    for k, ex in exits.items():
        for m in ex:
            for n in news.get(m["f"], []):
                pair.setdefault((k, n["k"]), []).append((m, n))
    for (x, y), lst in pair.items():
        if len(lst) >= 2 and len(lst) >= 0.8 * len(exits.get(x, [])):
            for m, n in lst:
                m["ca"] = n["ca"] = True
    for m in moves:
        if m["ca"]:
            m["usd"] = m["pct"] = 0.0
