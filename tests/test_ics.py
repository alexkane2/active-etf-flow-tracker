"""Automated checks for the Institutional Conviction engine. Run from the repo root:

    python3 -m unittest discover -s tests -q

Each test builds a tiny, made-up holdings store in a temporary folder, so it never depends on live data.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pipeline"))
from ics import build, cal, data, perf, portfolio, score, value  # noqa: E402

DAYS = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07"]


def filler(n=30, px=50.0, sh=10000):
    """n plain holdings that never change (gives the median method something to work with)."""
    return {"F%02d" % i: (sh, sh * px) for i in range(n)}


class Store:
    """Writes snapshot files in the same format as the live pipeline."""

    def __init__(self, funds, teams, us=None):
        self.D = tempfile.mkdtemp(prefix="ics_test_")
        os.makedirs(self.D + "/snap")
        self.cfg = {"funds": [{"id": f, "issuer": "Test", "conv": "close"} for f in funds]}
        self.teams = {"teams": [{"id": t, "company": c, "name": t, "style": "discretionary", "basis": "documented",
                                 "funds": fl} for t, (c, fl) in teams.items()]}
        names = set(us or []) | {"F%02d" % i for i in range(40)} | {"AAA", "BBB", "CCC", "NEW", "OLD", "SPLT", "GONE"}
        self.us = {k: [50e9, "United States", "c", "Industrials"] for k in names}
        json.dump(self.us, open(self.D + "/us.json", "w"))
        self.snaps = {}

    def put(self, day, fund, pos, meta=None, fetched=None):
        s = self.snaps.setdefault(day, {"date": day, "funds": {}, "meta": {}})
        s["funds"][fund] = [[k, sh, mv] for k, (sh, mv) in pos.items()]
        m = dict(meta or {})
        m["fetched"] = fetched or (cal.next_td(day) + "T02:00:00Z")
        m["conv"] = "close"
        s["meta"][fund] = m

    def universe(self, **kw):
        for day, s in self.snaps.items():
            json.dump(s, open("%s/snap/%s.json" % (self.D, day), "w"))
        return data.Universe(self.D, self.cfg, self.teams, **kw)

    def close(self):
        shutil.rmtree(self.D, ignore_errors=True)


def moves_for(by, fund, k, day=None):
    return [m for d, lst in by.items() for m in lst if m["f"] == fund and m["k"] == k and (day is None or d == day)]


class FlowTests(unittest.TestCase):
    def test_shares_outstanding_flow_is_not_a_trade(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        base = filler()
        st.put(DAYS[0], "X", dict(base, AAA=(1000, 100000)), {"so": 1000000})
        grown = {k: (sh * 1.1, mv * 1.1) for k, (sh, mv) in base.items()}
        st.put(DAYS[1], "X", dict(grown, AAA=(1100, 110000)), {"so": 1100000})        # 10% inflow, AAA scaled 10%
        by, pairs = data.build_moves(st.universe())
        self.assertEqual(pairs[("X", DAYS[1])]["method"], "shares outstanding")
        self.assertAlmostEqual(pairs[("X", DAYS[1])]["g"], 1.1)
        self.assertEqual(moves_for(by, "X", "AAA"), [])
        st.close()

    def test_shares_outstanding_detects_real_purchase(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        base = filler()
        st.put(DAYS[0], "X", dict(base, AAA=(1000, 100000)), {"so": 1000000})
        grown = {k: (sh * 1.1, mv * 1.1) for k, (sh, mv) in base.items()}
        st.put(DAYS[1], "X", dict(grown, AAA=(1300, 130000)), {"so": 1100000})        # expected 1100, held 1300
        by, _ = data.build_moves(st.universe())
        m = moves_for(by, "X", "AAA")
        self.assertEqual(len(m), 1)
        self.assertAlmostEqual(m[0]["usd"], 200 * 100, places=0)                      # 200 extra shares at $100
        self.assertEqual(m[0]["kind"], "add")
        st.close()

    def test_median_method_without_shares_outstanding(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        base = filler(30)
        st.put(DAYS[0], "X", dict(base, AAA=(1000, 100000)))
        grown = {k: (sh * 1.05, mv * 1.05) for k, (sh, mv) in base.items()}
        st.put(DAYS[1], "X", dict(grown, AAA=(1050, 105000)))                         # everything up 5%: pure flow
        by, pairs = data.build_moves(st.universe())
        self.assertTrue(pairs[("X", DAYS[1])]["method"].startswith("median"))
        self.assertEqual([m for lst in by.values() for m in lst], [])
        st.close()


class SplitTests(unittest.TestCase):
    def test_stock_split_is_not_a_purchase(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        base = filler()
        st.put(DAYS[0], "X", dict(base, SPLT=(1000, 200000)))                          # $200 a share
        st.put(DAYS[1], "X", dict(base, SPLT=(2000, 201000)))                          # 2-for-1, ~$100.50
        by, _ = data.build_moves(st.universe())
        self.assertEqual(moves_for(by, "X", "SPLT"), [])
        self.assertEqual(data.split_factor(1000, 200000, 2000, 201000), 2)
        st.close()


class MissingDataTests(unittest.TestCase):
    def test_missing_file_is_not_a_liquidation(self):
        st = Store(["X", "Y"], {"t1": ("Co1", ["X"]), "t2": ("Co2", ["Y"])})
        pos = dict(filler(), AAA=(1000, 100000))
        for d in DAYS:
            st.put(d, "Y", pos)
        st.put(DAYS[0], "X", pos)
        st.put(DAYS[1], "X", pos)                                                     # X has no files for 3 days
        U = st.universe()
        by, _ = data.build_moves(U)
        self.assertEqual([m for lst in by.values() for m in lst if m["kind"] == "exit"], [])
        self.assertLess(U.coverage(DAYS[-1])[0], 1.0)                                  # the gap shows up as lower coverage
        st.close()

    def test_duplicate_file_is_flagged_and_skipped(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        pos = dict(filler(), AAA=(1000, 100000))
        st.put(DAYS[0], "X", pos)
        st.put(DAYS[1], "X", pos)
        U = st.universe()
        self.assertEqual(len(U.series["X"]), 1)
        self.assertIn("duplicate", U.flags["X"][0][1])
        st.close()

    def test_truncated_file_is_flagged_and_skipped(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        st.put(DAYS[0], "X", filler(30))
        st.put(DAYS[1], "X", filler(5))
        U = st.universe()
        self.assertEqual(len(U.series["X"]), 1)
        self.assertIn("incomplete", U.flags["X"][0][1])
        st.close()


class EntryExitTests(unittest.TestCase):
    def test_new_position(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        base = filler()
        st.put(DAYS[0], "X", base)
        st.put(DAYS[1], "X", dict(base, NEW=(1000, 50000)))                            # 50K of a ~1.55M fund: material
        st.put(DAYS[2], "X", dict(base, NEW=(1000, 50000), AAA=(1, 50)))               # 50 dollars: immaterial
        by, _ = data.build_moves(st.universe())
        self.assertEqual(moves_for(by, "X", "NEW")[0]["kind"], "new")
        self.assertEqual(moves_for(by, "X", "AAA"), [])                                # below the noise threshold
        st.close()

    def test_single_fund_exit(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        base = filler()
        st.put(DAYS[0], "X", dict(base, OLD=(1000, 50000)))
        st.put(DAYS[1], "X", base)
        by, _ = data.build_moves(st.universe())
        m = moves_for(by, "X", "OLD")[0]
        self.assertEqual(m["kind"], "exit")
        self.assertLess(m["usd"], 0)
        self.assertFalse(m["ca"])
        st.close()

    def test_takeover_exit_across_funds_is_a_corporate_action(self):
        funds = ["X", "Y", "Z"]
        st = Store(funds, {f: ("Co" + f, [f]) for f in funds})
        base = filler()
        for f in funds:
            st.put(DAYS[0], f, dict(base, GONE=(1000, 50000)))
            st.put(DAYS[1], f, base)                                                   # every holder exits the same day
        by, _ = data.build_moves(st.universe())
        for f in funds:
            m = moves_for(by, f, "GONE")[0]
            self.assertTrue(m["ca"])
            self.assertEqual(m["usd"], 0)
        st.close()


class TeamTests(unittest.TestCase):
    def _store(self, teams):
        funds = sorted({f for c, fl in teams.values() for f in fl})
        st = Store(funds, teams)
        base = filler()
        for f in funds:
            st.put(DAYS[0], f, dict(base, AAA=(1000, 100000)))
            st.put(DAYS[1], f, dict(base, AAA=(1300, 130000)))
        return st

    def test_two_funds_one_team_count_once(self):
        st = self._store({"t1": ("Co1", ["X", "Y"])})
        U = st.universe()
        by, _ = data.build_moves(U)
        r = score.window_scores(U, by, DAYS[1], 5)["AAA"]
        self.assertEqual((r["tb"], r["fb"], r["cb"]), (1, 2, 1))
        st.close()

    def test_two_teams_count_twice(self):
        st = self._store({"t1": ("Co1", ["X"]), "t2": ("Co2", ["Y"])})
        U = st.universe()
        by, _ = data.build_moves(U)
        r = score.window_scores(U, by, DAYS[1], 5)["AAA"]
        self.assertEqual((r["tb"], r["fb"], r["cb"]), (2, 2, 2))
        self.assertGreater(r["c"]["cons"], score.window_scores(*self._one(), DAYS[1], 5)["AAA"]["c"]["cons"])
        st.close()

    def _one(self):
        st = self._store({"t1": ("Co1", ["X", "Y"])})
        U = st.universe()
        return U, data.build_moves(U)[0]


class ScoreTests(unittest.TestCase):
    def test_no_activity_is_neutral(self):
        self.assertEqual(score.composite({5: {}, 30: {}}, "AAA"), 50.0)

    def test_scores_stay_between_0_and_100(self):
        teams = {"t%d" % i: ("Co%d" % i, ["X%d" % i]) for i in range(8)}
        funds = sorted(f for c, fl in teams.values() for f in fl)
        st = Store(funds, teams)
        base = filler()
        for f in funds:
            st.put(DAYS[0], f, base)
            for i, d in enumerate(DAYS[1:], 1):
                st.put(d, f, dict(base, NEW=(1000 * i, 300000 * i)))                  # huge, repeated buying
        U = st.universe()
        by, _ = data.build_moves(U)
        r = score.window_scores(U, by, DAYS[-1], 5)["NEW"]
        self.assertLessEqual(r["ics"], 100)
        self.assertGreater(r["ics"], 80)
        weights = sum(score.WEIGHTS.values())
        self.assertAlmostEqual(weights, 1.0)
        st.close()

    def test_balanced_buying_and_selling_is_near_neutral(self):
        st = Store(["X", "Y"], {"t1": ("Co1", ["X"]), "t2": ("Co2", ["Y"])})
        base = filler()
        st.put(DAYS[0], "X", dict(base, AAA=(1000, 100000)))
        st.put(DAYS[1], "X", dict(base, AAA=(1200, 120000)))
        st.put(DAYS[0], "Y", dict(base, AAA=(1200, 120000)))
        st.put(DAYS[1], "Y", dict(base, AAA=(1000, 100000)))
        U = st.universe()
        by, _ = data.build_moves(U)
        r = score.window_scores(U, by, DAYS[1], 5)["AAA"]
        self.assertAlmostEqual(r["c"]["cons"], 0.0)
        self.assertAlmostEqual(r["c"]["size"], 0.0, places=3)
        self.assertLess(abs(r["ics"] - 50), 5)
        st.close()


class SimpleScoreTests(unittest.TestCase):
    """ICS-2.0: managers buying 50%, trade size 25%, dollars against company size 25%."""

    def _score(self, n_teams, shares_after, us=None):
        teams = {"t%d" % i: ("Co%d" % i, ["X%d" % i]) for i in range(n_teams)}
        funds = sorted(f for c, fl in teams.values() for f in fl)
        st = Store(funds, teams)
        if us:
            st.us.update(us)
            json.dump(st.us, open(st.D + "/us.json", "w"))
        base = filler()
        for f in funds:
            st.put(DAYS[0], f, dict(base, AAA=(1000, 100000)))
            st.put(DAYS[1], f, dict(base, AAA=(shares_after, shares_after * 100)))
        U = st.universe()
        by, _ = data.build_moves(U)
        r = score.window_scores(U, by, DAYS[1], 5)["AAA"]
        st.close()
        return r

    def test_only_three_parts_count(self):
        self.assertEqual(set(score.WEIGHTS), {"cons", "size", "usd"})
        r = self._score(2, 1500)
        want = 50 + 50 * sum(w * r["c"][c] for c, w in score.WEIGHTS.items())
        self.assertAlmostEqual(r["ics"], round(want, 2), places=2)

    def test_more_managers_beat_one_big_buyer(self):
        one = self._score(1, 100000)                       # one team, enormous purchase
        three = self._score(3, 1500)                       # three teams, moderate purchases
        self.assertGreater(three["ics"], one["ics"])
        self.assertLess(one["c"]["size"], 0.5)
        self.assertLess(one["c"]["usd"], 0.5)

    def test_dollars_are_measured_against_company_size(self):
        small = self._score(2, 3000, us={"AAA": [1e8, "United States", "c", "Industrials"]})
        large = self._score(2, 3000, us={"AAA": [1e12, "United States", "c", "Industrials"]})
        self.assertGreater(small["c"]["usd"], large["c"]["usd"])
        self.assertEqual(small["net"], large["net"])

    def test_selling_lowers_every_part(self):
        r = self._score(3, 500)
        self.assertLess(r["ics"], 50)
        for c in score.WEIGHTS:
            self.assertLess(r["c"][c], 0)


class ValueTests(unittest.TestCase):
    """Value Score: cheap vs earnings, below the 52-week high and not run up recently score higher."""

    @staticmethod
    def _px(start, end, n=260):
        days = [cal.add("2025-12-01", i) for i in range(n)]
        return {d: start + (end - start) * i / (n - 1) for i, d in enumerate(days)}

    def _M(self, **stocks):
        return {k: value.metrics(self._px(*p), {"fwd": e}) for k, (p, e) in stocks.items()}

    def test_ranks_run_from_0_to_100(self):
        r = value.pct_rank({"a": 10, "b": 20, "c": 30})
        self.assertEqual((r["a"], r["b"], r["c"]), (100.0, 50.0, 0.0))

    def test_big_run_up_scores_lower(self):
        M = self._M(FLAT=((100, 100), 5.0), JUMP=((60, 100), 5.0), DROP=((130, 100), 5.0))
        V = value.scores(M, lambda k: "Tech")
        self.assertGreater(V["DROP"]["vs"], V["FLAT"]["vs"])
        self.assertGreater(V["FLAT"]["vs"], V["JUMP"]["vs"])
        self.assertGreater(V["JUMP"]["run"], 0)

    def test_no_expected_profit_gets_zero_for_earnings(self):
        M = self._M(LOSS=((100, 100), -1.0), CHEAP=((100, 100), 10.0))
        V = value.scores(M, lambda k: "Tech")
        self.assertEqual(V["LOSS"]["vp"]["pe"], 0)
        self.assertIsNone(V["LOSS"]["pe"])
        self.assertGreater(V["CHEAP"]["vs"], V["LOSS"]["vs"])

    def test_no_earnings_data_means_no_score(self):
        M = {"X": value.metrics(self._px(100, 100), None)}
        self.assertEqual(value.scores(M, lambda k: "Tech"), {})

    def test_pe_is_ranked_within_the_sector(self):
        stocks = {"U%d" % i: ((100, 100), 100 / (15 + i)) for i in range(8)}        # utilities: P/E 15..22
        stocks.update({"T%d" % i: ((100, 100), 100 / (30 + i)) for i in range(8)})  # tech: P/E 30..37
        V = value.scores(self._M(**stocks), lambda k: "Util" if k[0] == "U" else "Tech")
        self.assertEqual(V["T0"]["vp"]["pe"], 100)                                   # cheapest tech stock
        self.assertEqual(V["U7"]["vp"]["pe"], 0)                                     # dearest utility
        self.assertAlmostEqual(sum(value.WEIGHTS.values()), 1.0)


class SectorEtfFlowTests(unittest.TestCase):
    def test_flow_is_share_change_times_nav(self):
        self.assertAlmostEqual(build.etf_flow([100.0, 1000.0, 0], [101.0, 1010.0, 0]), 10 * 101.0)

    def test_split_is_not_a_flow(self):
        self.assertAlmostEqual(build.etf_flow([200.0, 1000.0, 0], [100.0, 2000.0, 0]), 0.0)          # 2-for-1
        self.assertAlmostEqual(build.etf_flow([200.0, 1000.0, 0], [101.0, 2010.0, 0]), 10 * 101.0)   # split plus inflow


class PointInTimeTests(unittest.TestCase):
    def test_cutoff_hides_files_fetched_later(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        base = filler()
        st.put(DAYS[0], "X", base, fetched="2026-12-02T02:00:00Z")
        st.put(DAYS[1], "X", dict(base, AAA=(1000, 100000)), fetched="2026-12-03T20:00:00Z")   # arrived late
        U = st.universe(cutoff="2026-12-03T14:00:00Z")
        self.assertEqual(U.dates, [DAYS[0]])
        self.assertEqual(st.universe().dates, DAYS[:2])
        st.close()

    def test_weekly_recommendation_is_never_rewritten(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        for d in DAYS:
            st.put(d, "X", dict(filler(), AAA=(1000 + DAYS.index(d), 100000)))
        U = st.universe()
        os.makedirs(st.D + "/weekly")
        R = "2026-12-08"                                                               # a Tuesday buy day
        frozen = {"R": R, "strategies": {"C": ["ORIGINAL"]}, "note": "written earlier"}
        json.dump(frozen, open("%s/weekly/%s.json" % (st.D, R), "w"))
        made = build.ensure_weeks(st.D, st.cfg, st.teams, U)
        self.assertNotIn(R, made)
        self.assertEqual(json.load(open("%s/weekly/%s.json" % (st.D, R))), frozen)
        st.close()

    def test_weekly_uses_only_data_before_the_rebalance(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        for d in DAYS:
            st.put(d, "X", dict(filler(), AAA=(1000 + 10 * DAYS.index(d), 100000)))
        st.universe()                                                                  # writes the files
        rec, U = build.make_week(st.D, "2026-12-07", st.cfg, st.teams, None)
        self.assertEqual(rec["signal_date"], "2026-12-04")
        self.assertTrue(all(d <= "2026-12-04" for d in U.dates))
        st.close()


class StrategyTests(unittest.TestCase):
    def test_buys_at_the_9am_price_and_is_valued_at_the_close(self):
        class FakeU:
            def price(self, k, d, back=5):
                return {"2026-12-08": 110.0, "2026-12-09": 121.0}.get(d)
        bench = {"SPY": {"2026-12-08": 500.0, "2026-12-09": 500.0}}
        weeks = [{"R": "2026-12-08", "strategies": {"C": ["AAA"] * 0 + ["T%d" % i for i in range(10)], "SPY": ["SPY"]}}]
        fills = {"2026-12-08": {"prices": dict({"T%d" % i: 100.0 for i in range(10)}, SPY=500.0), "local": "9:00 AM CT"}}
        sim = perf.simulate(FakeU(), bench, weeks, "C", "2026-12-09", fills)
        self.assertEqual(sim["log"][0]["at"], "9:00 AM CT")
        # $10,000 less 0.1% cost bought at $100, worth $110 at the close and $121 the next day
        self.assertAlmostEqual(sim["values"][0][1], 9990 * 1.10, places=1)
        self.assertAlmostEqual(sim["values"][1][1], 9990 * 1.21, places=1)

    def test_buy_time_is_9am_central_all_year(self):
        self.assertEqual(build.buy_time_utc("2026-12-08"), "2026-12-08T15:00:00Z")      # standard time
        self.assertEqual(build.buy_time_utc("2027-07-06"), "2027-07-06T14:00:00Z")      # daylight saving time


class CalendarTests(unittest.TestCase):
    def test_buy_day_is_tuesday_or_next_trading_day(self):
        self.assertEqual(cal.rebalance_dates("2026-12-07", "2026-12-20"), ["2026-12-08", "2026-12-15"])
        self.assertEqual(cal.rebalance_day("2026-12-24"), "2026-12-22")
        self.assertEqual(cal.rebalance_day("2028-07-06"), "2028-07-05")              # Tue Jul 4 2028 closed: Wednesday


class PortfolioTests(unittest.TestCase):
    def test_sector_cap_and_cash(self):
        class FakeU:
            sec = {}
            us = {"T%d" % i: [1e10, "United States", "c", "Energy" if i < 5 else "Utilities"] for i in range(7)}
        picks, notes = portfolio.select(FakeU, ["T%d" % i for i in range(7)])
        self.assertEqual(sum(1 for k in picks if FakeU.us[k][3] == "Energy"), portfolio.SECTOR_MAX)
        self.assertEqual(len(picks), 5)
        self.assertTrue(any("cash" in n for n in notes))

    def test_tracked_list_is_the_plain_top_ten_of_the_rankings(self):
        info = {"S%02d" % i: {"comp": 90.0 - i} for i in range(15)}
        info["TIE"] = {"comp": 90.0}
        ctx = {"info": info, "W": {portfolio.ELIG_WINDOW: {"TIE": {"net": 5}, "S00": {"net": 1}}}}
        picks = portfolio.plain_top(ctx)
        self.assertEqual(picks, ["TIE", "S00"] + ["S%02d" % i for i in range(1, 9)])   # no rules, no sector cap, ties by net buying


if __name__ == "__main__":
    unittest.main()
