#!/usr/bin/env python3
"""Tuesday 9:00 AM Central: record the prices the Active Conviction 10 strategy trades at.

    python3 pipeline/rebalance.py          # waits until 9:00 AM Central, then takes one snapshot of live prices

Reads this week's locked list (state/weekly/<today>.json) and last week's, takes the live price of every stock being
bought or sold plus SPY from Nasdaq, and writes state/fills/<today>.json once. It never places a trade.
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
from ics import cal                                     # noqa: E402

CT = ZoneInfo("America/Chicago")
STATE = os.path.join(ROOT, "state")


def quote(sym):
    for cls in (("etf", "stocks") if sym == "SPY" else ("stocks", "etf")):
        try:
            d = json.loads(P.get("https://api.nasdaq.com/api/quote/%s/info?assetclass=%s" % (sym.replace("/", "."), cls)))["data"]
            p = P.num(str(d["primaryData"]["lastSalePrice"]).replace("$", "").replace(",", ""))
            if p > 0:
                return p, d["primaryData"].get("lastTradeTimestamp"), d.get("marketStatus")
        except Exception:
            pass
    return None, None, None


def main():
    now = dt.datetime.now(CT)
    R = now.date().isoformat()
    if not cal.is_trading(R) or cal.rebalance_day(R) != R:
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
    target = now.replace(hour=9, minute=0, second=0, microsecond=0)
    if now < target:
        print("waiting until 9:00 AM Central")
        time.sleep((target - now).total_seconds())
    syms = sorted(set(new) | set(old) | {"SPY"})
    prices, stamps, missing = {}, {}, []
    for s in syms:
        p, ts, status = quote(s)
        if p:
            prices[s], stamps[s] = p, ts
        else:
            missing.append(s)
    for s in list(missing):                              # one retry for gaps
        time.sleep(2)
        p, ts, status = quote(s)
        if p:
            prices[s], stamps[s] = p, ts
            missing.remove(s)
    taken = dt.datetime.now(CT)
    if "SPY" not in prices or len(prices) < len(syms) / 2:
        print("prices unavailable: %s" % missing)
        return 3
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump({"R": R, "taken": taken.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "local": taken.strftime("%-I:%M %p CT"), "prices": prices, "stamps": stamps, "missing": missing,
               "buy": new, "sell": [k for k in old if k not in new]}, open(out, "w"), indent=1)
    print("recorded %d prices at %s; missing %s" % (len(prices), taken.strftime("%-I:%M %p CT"), missing or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
