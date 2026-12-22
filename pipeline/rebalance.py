#!/usr/bin/env python3
"""Tuesday 9:00 AM Central: record the prices the Active Conviction 10 strategy trades at.

    python3 pipeline/rebalance.py          # waits until 9:00 AM Central, then takes one snapshot of live prices

Reads this week's locked list (state/weekly/<today>.json) and last week's, takes the live price of every stock being
bought or sold plus SPY from Yahoo Finance (Nasdaq for any it lacks), and writes state/fills/<today>.json once. It never places a trade.
With --one-off (only when the owner asks for an extra rebalance on another day) it first locks today's list, the top 10
of the Stock Rankings as they stand now, then takes the prices straight
away in one batch from the Stock Rankings price feed (quotes.py). The Tuesday schedule is not affected.
With --switch (only when the owner asks to change the list again on a buy day already traded) it saves the current top 10 and the
live prices to state/switch/<today>.json. The locked list and the 9:00 AM prices stay as they are; both trades count.
Exit codes: 0 saved, 1 not a buy day or already done, 2 no locked list for today, 3 prices unavailable.
"""
import datetime as dt
import json
import os
import sys
import time
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
import pipeline as P                                    # noqa: E402
import quotes as Q                                      # noqa: E402
from ics import build as B, cal                         # noqa: E402

CT = ZoneInfo("America/Chicago")
STATE = os.path.join(ROOT, "state")


def snapshot(syms, tries=3):
    """({ticker: live price}, {ticker: time of that trade}, [tickers without one]), all taken together."""
    prices, stamps = {}, {}
    for n in range(tries):
        left = [s for s in syms if s not in prices]
        if n and left:
            time.sleep(3)
        for i in range(0, len(left), Q.SIZE):
            for s, (p, _, t) in Q.batch(left[i:i + Q.SIZE]).items():
                if time.time() - t < 900:                # a live price, not an old trade
                    prices[s] = p
                    stamps[s] = dt.datetime.fromtimestamp(t, ZoneInfo("America/New_York")).strftime("%b %-d, %Y %-I:%M %p ET")
    backup = [s for s in syms if s not in prices]
    for s in backup:
        p, ts, status = quote(s)
        if p:
            prices[s], stamps[s] = p, ts
    return prices, stamps, [s for s in syms if s not in prices], [s for s in backup if s in prices]


def quote(sym):
    """Backup source for one stock: Nasdaq."""
    for cls in (("etf", "stocks") if sym == "SPY" else ("stocks", "etf")):
        try:
            d = json.loads(P.get("https://api.nasdaq.com/api/quote/%s/info?assetclass=%s" % (sym.replace("/", "."), cls), 1))["data"]
            p = P.num(str(d["primaryData"]["lastSalePrice"]).replace("$", "").replace(",", ""))
            if p > 0:
                return p, d["primaryData"].get("lastTradeTimestamp"), d.get("marketStatus")
        except Exception:
            pass
    return None, None, None


def lock_one_off(R, now):
    """Write today's extra list (state/weekly/R.json) from the holdings files saved so far. Returns its path."""
    wk = "%s/weekly/%s.json" % (STATE, R)
    if not os.path.exists(wk):
        older = sorted(x for x in os.listdir(STATE + "/weekly") if x[:10] < R)
        prev = json.load(open(os.path.join(STATE, "weekly", older[-1]))) if older else None
        at = now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rec, _ = B.make_week(STATE, R, *B.cfg_teams(), prev, one_off_at=at)
        shown = [r["k"] for r in json.load(open(ROOT + "/data/ics/summary.json"))["today"]["rows"]]
        if rec["strategies"].get("C") != shown:
            sys.exit("the list %s does not match the published top 10 %s" % (rec["strategies"].get("C"), shown))
        B.save(wk, rec)
    return wk


def switch(R, now):
    """A second change of list on a buy day that has already traded."""
    out = "%s/switch/%s.json" % (STATE, R)
    if not os.path.exists("%s/fills/%s.json" % (STATE, R)) or not (8, 30) <= (now.hour, now.minute) < (15, 0) or os.path.exists(out):
        print("a switch needs an open market, a list already traded today and no earlier switch")
        return 1
    s = json.load(open(ROOT + "/data/ics/summary.json"))
    picks = [r["k"] for r in s["today"]["rows"]]
    old = json.load(open("%s/weekly/%s.json" % (STATE, R)))["strategies"]["C"]
    prices, stamps, missing, _ = snapshot(sorted(set(picks) | set(old) | {"SPY"}))
    if missing:
        print("prices unavailable: %s" % missing)
        return 3
    os.makedirs(os.path.dirname(out), exist_ok=True)
    taken = dt.datetime.now(CT)
    json.dump({"R": R, "taken": taken.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "local": taken.strftime("%-I:%M %p CT"),
               "picks": picks, "method": s["meta"]["method"], "signal_date": s["today"]["date"], "prices": prices, "stamps": stamps,
               "buy": [k for k in picks if k not in old], "sell": [k for k in old if k not in picks]}, open(out, "w"), indent=1)
    print("switched to %s at %s" % (picks, taken.strftime("%-I:%M %p CT")))
    return 0


def main():
    now = dt.datetime.now(CT)
    R = now.date().isoformat()
    if "--switch" in sys.argv:
        return switch(R, now)
    one_off = "--one-off" in sys.argv
    if one_off:
        if not cal.is_trading(R) or cal.rebalance_day(R) == R or not (8, 30) <= (now.hour, now.minute) < (15, 0):
            print("a one-off rebalance needs an open market on a day that is not the regular buy day")
            return 1
        lock_one_off(R, now)
    elif not cal.is_trading(R) or cal.rebalance_day(R) != R:
        print("not a buy day (%s)" % R)
        return 1
    out = "%s/fills/%s.json" % (STATE, R)
    if os.path.exists(out):
        print("prices for %s already recorded" % R)
        return 1
    wk = "%s/weekly/%s.json" % (STATE, R)
    if not os.path.exists(wk):
        print("no locked list for %s" % R)
        return 2
    rec = json.load(open(wk))
    older = sorted(x for x in os.listdir(STATE + "/weekly") if x[:10] < R)
    prev = json.load(open(os.path.join(STATE, "weekly", older[-1]))) if older else {}
    new = rec.get("strategies", {}).get("C", [])
    old = prev.get("strategies", {}).get("C", []) if not prev.get("reconstructed") else []
    sw = "%s/switch/%s.json" % (STATE, prev.get("R"))        # the list was changed again later on the last buy day
    if os.path.exists(sw):
        old = json.load(open(sw))["picks"]
    target = now.replace(hour=9, minute=0, second=0, microsecond=0)
    if now < target and not one_off:
        print("waiting until 9:00 AM Central")
        time.sleep((target - now).total_seconds())
    syms = sorted(set(new) | set(old) | {"SPY"})
    prices, stamps, missing, backup = snapshot(syms)
    taken = dt.datetime.now(CT)
    if "SPY" not in prices or len(prices) < len(syms) / 2:
        print("prices unavailable: %s" % missing)
        return 3
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump({"R": R, "taken": taken.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "local": taken.strftime("%-I:%M %p CT"), "prices": prices, "stamps": stamps, "missing": missing,
               "source": "Yahoo Finance", **({"from_nasdaq": backup} if backup else {}), **({"one_off": True} if one_off else {}),
               "buy": new, "sell": [k for k in old if k not in new]}, open(out, "w"), indent=1)
    print("recorded %d prices at %s; missing %s" % (len(prices), taken.strftime("%-I:%M %p CT"), missing or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
