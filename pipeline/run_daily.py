#!/usr/bin/env python3
"""One command for the daily update, run from the repository root:

    python3 pipeline/run_daily.py            # fetch files, refresh weekly fund history, build everything, run tests
    python3 pipeline/run_daily.py --no-fetch # rebuild from the saved snapshots only

Writes: state/ (snapshots, health, scores, weekly recommendations), data/agg.json (legacy Favor Score) and data/ics/.
Exits non-zero if the automated tests fail, so a broken build is never published.
"""
import datetime
import os
import shutil
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
import pipeline as P                                    # noqa: E402
from ics import build as B                              # noqa: E402
import fundamentals as F                                # noqa: E402
import valuedata as V                                   # noqa: E402
import quotes as Q                                      # noqa: E402

STATE = os.path.join(ROOT, "state")


def value_data(only=None):
    """What the Value Score needs, for every ranked stock; then, if time allows, analyst estimates kept for later use."""
    now = datetime.datetime.now(ZoneInfo("America/Chicago"))
    rush = now.weekday() == 1 and now.hour < 9           # Tuesday morning: the week's list has to be locked in time
    try:
        F.update(STATE, ROOT, budget=100 if rush else 300, only=only)
        if not only and not rush:
            V.update(STATE, ROOT, budget=45)
    except Exception as e:
        print("  FAIL value data: %s" % str(e)[:80])


def main():
    if "--no-fetch" not in sys.argv:
        P.fetch(STATE)
        P.fundperf(STATE)
        try:                                             # year-to-date return of each ETF (Manager Leaderboard)
            Q.fund_ytd(STATE)
        except Exception as e:
            print("fund YTD returns skipped: %s" % str(e)[:80])
        value_data()
    P.build(STATE)                                       # legacy Favor Score (unchanged method)
    shutil.copy(os.path.join(STATE, "agg.json"), os.path.join(ROOT, "data", "agg.json"))
    B.build(STATE, os.path.join(ROOT, "data", "ics"))
    if "--no-fetch" not in sys.argv and F.missing(STATE, ROOT):   # stocks ranked for the first time today
        value_data(only=F.missing(STATE, ROOT))
        B.build(STATE, os.path.join(ROOT, "data", "ics"))
    if "--no-fetch" not in sys.argv:
        try:                                             # 1-day price change shown in Stock Rankings (display only)
            Q.update(ROOT)
        except Exception as e:
            print("stock prices skipped: %s" % str(e)[:80])
    r = subprocess.run([sys.executable, "-W", "ignore", "-m", "unittest", "discover", "-s", os.path.join(ROOT, "tests"), "-q"], cwd=ROOT)
    if r.returncode:
        print("TESTS FAILED: do not publish this build")
        sys.exit(1)
    print("all tests passed")


if __name__ == "__main__":
    main()
