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
from ics import build, cal, consensus, data, perf, portfolio, score, value  # noqa: E402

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
        self.assertAlmostEqual(pairs[("X", DAYS[1])]["g_so"], 1.1)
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

    def test_a_late_share_count_does_not_look_like_buying_everything(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        base = filler(30)
        st.put(DAYS[0], "X", dict(base, AAA=(1000, 50000)), {"so": 1000000})
        grown = {k: (sh * 1.13, mv * 1.13) for k, (sh, mv) in base.items()}
        st.put(DAYS[1], "X", dict(grown, AAA=(1500, 75000)), {"so": 1000000})         # 13% inflow, count not updated yet
        by, _ = data.build_moves(st.universe())
        self.assertEqual([m["k"] for lst in by.values() for m in lst], ["AAA"])         # only the real purchase
        st.close()

    def test_large_positions_decide_what_the_fund_did(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        small = filler(30, sh=100)                                                     # 60% of names, 2% of the money
        big = {"B%02d" % i: (10000, 500000.0) for i in range(20)}
        st.us.update({k: [50e9, "United States", "c", "Industrials"] for k in big})
        json.dump(st.us, open(st.D + "/us.json", "w"))
        st.put(DAYS[0], "X", dict(small, **big))
        st.put(DAYS[1], "X", dict(small, **{k: (sh * .92, mv * .92) for k, (sh, mv) in big.items()}))   # 8% paid out from big ones
        by, _ = data.build_moves(st.universe())
        self.assertEqual([m for lst in by.values() for m in lst if m["k"] in big], [])
        st.close()

    def test_median_method_without_shares_outstanding(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        base = filler(30)
        st.put(DAYS[0], "X", dict(base, AAA=(1000, 100000)))
        grown = {k: (sh * 1.05, mv * 1.05) for k, (sh, mv) in base.items()}
        st.put(DAYS[1], "X", dict(grown, AAA=(1050, 105000)))                         # everything up 5%: pure flow
        by, pairs = data.build_moves(st.universe())
        self.assertTrue(pairs[("X", DAYS[1])]["method"].startswith("weighted median"))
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


class PriceJumpTests(unittest.TestCase):
    def test_a_big_price_jump_is_not_a_split(self):
        self.assertEqual(data.split_factor(1000, 100000, 1000, 150000), 1.0)
        self.assertEqual(data.split_factor(1000, 100000, 1000, 50000), 1.0)
        self.assertEqual(data.split_factor(1000, 100000, 100, 100500), 1 / 10)           # a real 1-for-10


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


class EtfVoteTests(unittest.TestCase):
    def _store(self, teams):
        funds = sorted({f for c, fl in teams.values() for f in fl})
        st = Store(funds, teams)
        base = filler()
        for f in funds:
            st.put(DAYS[0], f, dict(base, AAA=(1000, 100000)))
            st.put(DAYS[1], f, dict(base, AAA=(1300, 130000)))
        return st

    def test_every_etf_votes_on_its_own_even_with_the_same_manager(self):
        st = self._store({"t1": ("Co1", ["X", "Y"])})
        U = st.universe()
        by, _ = data.build_moves(U)
        r = score.window_scores(U, by, DAYS[1], 5)["AAA"]
        self.assertEqual((r["tb"], r["fb"], r["cb"]), (2, 2, 1))
        self.assertEqual(set(U.teams), {"X", "Y"})
        st.close()

    def test_who_manages_an_etf_does_not_change_the_score(self):
        got = []
        for teams in ({"t1": ("Co1", ["X", "Y"])}, {"t1": ("Co1", ["X"]), "t2": ("Co2", ["Y"])}):
            st = self._store(teams)
            U = st.universe()
            got.append(score.window_scores(U, data.build_moves(U)[0], DAYS[1], 5)["AAA"]["ics"])
            st.close()
        self.assertEqual(got[0], got[1])


class ScoreTests(unittest.TestCase):
    def test_no_activity_is_neutral(self):
        self.assertEqual(score.composite({5: {}}, "AAA"), 0.0)

    def test_the_score_is_the_number_of_buyers(self):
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
        self.assertEqual(r["ics"], 8)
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
        self.assertLess(abs(r["ics"]), 0.05)
        st.close()


class MostBoughtTests(unittest.TestCase):
    """ICS-6.0: ETFs that bought minus ETFs that sold."""

    def test_buyers_minus_sellers(self):
        funds = ["B1", "B2", "B3", "S1"]
        st = Store(funds, {f: ("Co" + f, [f]) for f in funds})
        for f in funds:
            st.put(DAYS[0], f, dict(filler(), AAA=(1000, 100000)))
            sh = 500 if f == "S1" else 1500
            st.put(DAYS[1], f, dict(filler(), AAA=(sh, sh * 100)))
        U = st.universe()
        r = score.window_scores(U, data.build_moves(U)[0], DAYS[1], 5)["AAA"]
        self.assertEqual((r["tb"], r["ts"], r["ics"]), (3, 1, 2))
        st.close()

    def test_a_price_move_is_not_a_purchase(self):
        st = Store(["X"], {"t1": ("Co1", ["X"])})
        st.put(DAYS[0], "X", dict(filler(), AAA=(1000, 100000)))
        st.put(DAYS[1], "X", dict(filler(), AAA=(1000, 150000)))
        U = st.universe()
        self.assertNotIn("AAA", score.window_scores(U, data.build_moves(U)[0], DAYS[1], 5))
        st.close()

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

    def test_a_large_etf_counts_the_same_as_a_small_one(self):
        got = []
        for scale in (1, 1000):                            # the same decisions by an ETF 1,000 times the size
            st = Store(["X0"], {"t0": ("Co0", ["X0"])})
            base = {k: (sh * scale, mv * scale) for k, (sh, mv) in filler().items()}
            st.put(DAYS[0], "X0", dict(base, AAA=(1000 * scale, 100000 * scale)))
            st.put(DAYS[1], "X0", dict(base, AAA=(1500 * scale, 150000 * scale)))
            U = st.universe()
            got.append(score.window_scores(U, data.build_moves(U)[0], DAYS[1], 5)["AAA"]["ics"])
            st.close()
        self.assertEqual(got[0], got[1])

    def test_dollars_are_measured_against_company_size(self):
        small = self._score(2, 3000, us={"AAA": [1e8, "United States", "c", "Industrials"]})
        large = self._score(2, 3000, us={"AAA": [1e12, "United States", "c", "Industrials"]})
        self.assertGreater(small["c"]["usd"], large["c"]["usd"])
        self.assertEqual(small["net"], large["net"])

    def test_selling_gives_a_minus_score(self):
        self.assertEqual(self._score(3, 500)["ics"], -3)


class ValueTests(unittest.TestCase):
    """Value Score VS-3.0: 70% business value (cash flow yield, ROIC, debt), 30% price opportunity."""

    GOOD = {"fcfy": 0.07, "roic": 0.16, "lev": 0.5, "dd": 0.30, "up": 0.10, "r5": 0.03, "r21": 0.06,
            "ma20": 0.03, "ma50": 0.04, "slope20": 0.012, "hl": 0.03, "rs": 0.06}

    def _score(self, **stocks):
        peers = {"P%d" % i: ({"fcfy": 0.01 * i, "roic": 0.03 * i, "lev": 0.5 * i}, {}, "other") for i in range(10)}
        raw = dict(peers, **{k: (R, {}, kind) for k, (R, kind) in stocks.items()})
        return value.score_all(raw, {k: ("Ind", "Sec") for k in raw})

    def test_interp_points(self):
        pts = [[0, 0], [10, 100]]
        self.assertEqual((value.interp(pts, -5), value.interp(pts, 5), value.interp(pts, 50)), (0.0, 50.0, 100.0))

    def test_weights_add_up(self):
        self.assertAlmostEqual(sum(c["weight"] for c in value.CFG["categories"].values()), 1.0)

    def test_early_recovery_beats_falling_knife(self):
        knife = dict(self.GOOD, dd=0.45, up=0.0, r5=-0.04, r21=-0.12, ma20=-0.05, ma50=-0.12, slope20=-0.02, hl=-0.05, rs=-0.08)
        V = self._score(GOOD=(self.GOOD, "other"), KNIFE=(knife, "other"))
        self.assertGreater(V["GOOD"]["vs"], V["KNIFE"]["vs"])
        self.assertGreater(V["GOOD"]["vc"]["momentum"]["s"], 80)
        self.assertLess(V["KNIFE"]["vc"]["momentum"]["s"], 10)

    def test_new_low_is_not_top_bottom_score(self):
        at_low = dict(self.GOOD, up=0.0)
        V = self._score(A=(self.GOOD, "other"), LOW=(at_low, "other"))
        self.assertGreater(V["A"]["vc"]["bottom"]["s"], V["LOW"]["vc"]["bottom"]["s"])

    def test_bottom_needs_a_real_selloff(self):
        V = self._score(NEAR_HIGH=(dict(self.GOOD, dd=0.03, up=0.10), "other"))
        self.assertEqual(V["NEAR_HIGH"]["vc"]["bottom"]["s"], 0)

    def test_weights_are_the_three_metric_formula_plus_price(self):
        W = {c: v["weight"] for c, v in value.CFG["categories"].items()}
        self.assertAlmostEqual(W["under"] / 0.7, 0.45)
        self.assertAlmostEqual(W["quality"] / 0.7, 0.35)
        self.assertAlmostEqual(W["debt"] / 0.7, 0.20)
        self.assertAlmostEqual(W["bottom"] + W["momentum"], 0.30)

    def test_perfect_price_action_cannot_make_a_weak_business_strong(self):
        V = self._score(WEAK=(dict(self.GOOD, fcfy=0.02, roic=0.03, lev=3.0), "other"))
        self.assertGreater(V["WEAK"]["vg"]["price"], 90)
        self.assertLess(V["WEAK"]["vs"], 70)

    def test_best_of_a_poor_group_is_not_cheap(self):
        raw = {"P%d" % i: (dict(self.GOOD, fcfy=-0.05 - 0.01 * i), {}, "other") for i in range(10)}
        raw["LEAST_BAD"] = (dict(self.GOOD, fcfy=0.001), {}, "other")
        V = value.score_all(raw, {k: ("Ind", "Sec") for k in raw})
        self.assertGreater(V["LEAST_BAD"]["vm"]["fcfy"]["p"], 90)
        self.assertLess(V["LEAST_BAD"]["vc"]["under"]["s"], 60)

    def test_burning_cash_gets_no_credit_for_worse_peers(self):
        raw = {"P%d" % i: (dict(self.GOOD, fcfy=-0.05 - 0.01 * i), {}, "other") for i in range(10)}
        raw["BURN"] = (dict(self.GOOD, fcfy=-0.01), {}, "other")
        V = value.score_all(raw, {k: ("Ind", "Sec") for k in raw})
        self.assertLess(V["BURN"]["vc"]["under"]["s"], 15)

    def test_lower_debt_ranks_higher(self):
        V = self._score(LOW=(dict(self.GOOD, lev=0.0), "other"), HIGH=(dict(self.GOOD, lev=6.0), "other"))
        self.assertGreater(V["LOW"]["vc"]["debt"]["s"], V["HIGH"]["vc"]["debt"]["s"])

    def test_one_boom_year_is_averaged(self):
        self.assertAlmostEqual(value._blend(0.20, [0.20, 0.02, 0.02]), 0.14)
        self.assertEqual(value._blend(0.20, []), 0.20)
        self.assertEqual((value._roic(5, -1), value._roic(-5, -1), value._roic(1e6, 1)), (1.0, -1.0, 1.0))

    def test_customer_deposits_are_not_cash_earned(self):
        self.assertEqual([value._own_cash(*x) for x in ((500, 100), (80, 100), (50, -10), (-20, 100), (70, None))], [100, 80, 0, -20, 70])

    def test_no_cash_flow_data_means_no_score(self):
        V = self._score(ADR=({k: v for k, v in self.GOOD.items() if k != "fcfy"}, "other"))
        self.assertIsNone(V["ADR"]["vs"])

    def test_missing_data_lowers_coverage_not_score(self):
        thin = {"dd": 0.30, "up": 0.10}
        V = self._score(THIN=(thin, "other"))
        self.assertIsNone(V["THIN"]["vs"])
        self.assertEqual(V["THIN"]["vl"], "Insufficient data")
        self.assertLess(V["THIN"]["vcov"], value.CFG["min_coverage"])

    def test_financials_use_the_nearest_equivalents(self):
        bank = {"ey": 0.09, "roe": 0.14, "cushion": 0.10, "dd": 0.2, "up": 0.08, "r21": 0.04}
        V = self._score(BANK=(bank, "fin"))
        self.assertEqual({m for m in V["BANK"]["vm"] if value.CFG["metrics"][m]["cat"] in ("under", "quality", "debt")}, {"ey", "roe", "cushion"})
        self.assertIsNotNone(V["BANK"]["vs"])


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

    def test_a_second_switch_the_same_day_trades_on_top_of_the_first(self):
        bench = {"SPY": {"2026-12-08": 500.0}}

        class FakeU:
            def price(self, k, d, back=5):
                return 120.0

        weeks = [{"R": "2026-12-08", "strategies": {"C": ["T%d" % i for i in range(10)], "SPY": ["SPY"]}}]
        first = {"T%d" % i: 100.0 for i in range(10)}
        fills = {"2026-12-08": {"prices": first, "local": "9:00 AM CT", "switch": {"picks": ["N%d" % i for i in range(10)], "local": "11:20 AM CT",
                 "prices": dict({k: 90.0 for k in first}, **{"N%d" % i: 100.0 for i in range(10)})}}}
        sim = perf.simulate(FakeU(), bench, weeks, "C", "2026-12-08", fills)
        self.assertEqual([x["at"] for x in sim["log"]], ["9:00 AM CT", "11:20 AM CT"])
        self.assertAlmostEqual(sim["values"][0][1], 10000 * 0.999 * 0.9 * 0.998 * 1.2, delta=1)     # the -10% before the switch counts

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



class ThemedFundTests(unittest.TestCase):
    def test_single_theme_funds_do_not_vote(self):
        st = Store(["X", "BIO", "Y"], {"t1": ("Co1", ["X", "BIO"]), "t2": ("Co2", ["Y"])})
        for f in st.cfg["funds"]:
            if f["id"] in ("BIO", "Y"):
                f["themed"] = "Health care"
        for i, d in enumerate(DAYS):
            st.put(d, "X", dict(filler(), AAA=(1000, 100000 + i)))                      # price moves only, no trades
            st.put(d, "Y", dict(filler(), AAA=(1000 + 500 * i, 100000 + 50000 * i)))
            st.put(d, "BIO", dict(filler(), AAA=(1000 + 500 * i, 100000 + 50000 * i), BBB=(100, 7000)))
        U = st.universe()
        by, _ = data.build_moves(U)
        self.assertEqual(set(U.series), {"X"})
        self.assertEqual(set(U.teams), {"X"})
        self.assertEqual([m for lst in by.values() for m in lst], [])                   # their trades are not counted
        self.assertEqual(U.price("BBB", DAYS[-1]), 70.0)                                # their closing prices still are
        self.assertEqual(U.coverage(DAYS[-1])[1:], (1, 1))
        st.close()


class AlgerFileTests(unittest.TestCase):
    HEAD = "Product Short Name,Effective Date,Ticker,CUSIP,Security Description,Quantity,Market Value,Percentage Weight\n"

    def read(self, body):
        import pipeline as P
        old, P.get = P.get, lambda url, tries=3: (self.HEAD + body).encode()
        f = {"id": "CNEQ", "name": "Alger Concentrated Equity ETF", "file": "x.csv"}
        try:
            return P.f_alger(f) + (f.get("_meta"),)
        finally:
            P.get = old

    def test_rows_dates_aliases_and_assets(self):
        asof, name, rows, meta = self.read(
            'CNEQ,12/15/2026,,,Cash,-100.0,"-100.00",-0.1 %\n'
            'CNEQ,12/15/2026,AAPL,037833100,APPLE INC USD 0.00001,10.0000,"3,276.80",3 %\n'
            'CNEQ,12/15/2026,2156478D,G3730V105,FTAI AVIATION LTD USD 1.0,5.0000,"881.55",1 %\n'
            'CNEQ,12/15/2026,ANTHROP,,ANTHROPIC PBC Restricted Shares,10.0000,"1,188.70",1 %\n'
            'CNEQ,12/15/2026,000660,Y8085F100,SK HYNIX INC KRW 5000.0,1.0000,"845.20",1 %\n'
            'ATFV,12/15/2026,MSFT,594918104,MICROSOFT COM USD0.00000625,9.0000,"3,800.00",1 %\n')
        self.assertEqual(asof, "2026-12-15")
        by = {r["t"]: r for r in rows}
        self.assertEqual(set(by), {"AAPL", "FTAI", "ANT", "000660"})      # no cash, no other fund's rows
        self.assertEqual((by["AAPL"]["sh"], by["AAPL"]["mv"], by["AAPL"]["n"]), (10.0, 3276.8, "APPLE INC"))
        self.assertEqual(by["000660"]["c"], "South Korea")
        self.assertEqual(meta["tna"], round(-100 + 3276.8 + 881.55 + 1188.7 + 845.2))

    def test_wrong_file_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self.read('ATFV,12/15/2026,MSFT,594918104,MICROSOFT COM,9.0000,"3,800.00",1 %\n')





class DimensionalFiles(unittest.TestCase):
    def test_one_stock_gets_one_label_in_every_fund(self):
        import pipeline as P
        row = lambda t, isin, sh=10, mv=100, d="X INC COMMON STOCK USD.01": dict(ticker=t, isin=isin, shares=str(sh), market_value=str(mv), description=d)
        clean = [row("LIN", "IE1"), row("J", "US1"), row("DEC", "US2"), row("BRK.B", "US3")]
        messy = [row("LIN U", "IE1"), row("2138301D", "US1"), row("DE", "US2"), row("BRK/B US", "US3"), row("DE US", "US4"),
                 row("", "", 0, 50, "CASH AND CASH EQUIVALENTS"), row("ESZ26", "", 5, 60, "S+P500 EMINI FUT"), row("", "US9CVR", 5, 1)]
        out, tna = P.dim_parse(messy, P.dim_labels([clean, clean, messy]))
        self.assertEqual([r["t"] for r in out], ["LIN", "J", "DEC", "BRK.B", "DE"])      # no cash, futures or leftovers
        self.assertEqual((tna, out[0]["n"]), (611, "X INC"))



class WedbushFeed(unittest.TestCase):
    def read(self, summary_date):
        import pipeline as P
        doc = {"ticker": "TGLR", "summary": {"asof": summary_date, "shares": 860000, "netAssets": 1000.4},
               "holdings": {"asof": "2026-12-16", "rows": [["AXP", "AMERICAN EXPRESS CO USD 0.2", "1", 5, 900.0, 90], ["DTRXX", "DREYFUS", "2", 99, 99.0, 9]]}}
        old, P.get = P.get, lambda url, tries=3: json.dumps(doc).encode()
        f = {"id": "TGLR", "name": "x"}
        try:
            return P.f_wedbush(f) + (f.get("_meta"),)
        finally:
            P.get = old

    def test_rows_and_matching_dates(self):
        asof, _, rows, meta = self.read("2026-12-16")
        self.assertEqual((asof, [(r["t"], r["n"], r["sh"]) for r in rows]), ("2026-12-16", [("AXP", "AMERICAN EXPRESS CO", 5.0)]))
        self.assertEqual(meta, {"so": 860000.0, "tna": 1000})
        self.assertIsNone(self.read("2026-12-15")[3])       # share count from another day is not used



class FundYtd(unittest.TestCase):
    def test_ytd_uses_last_close_of_previous_year_and_skips_new_funds(self):
        import quotes
        self.assertEqual(quotes.ytd({"2025-12-30": 9.0, "2025-12-31": 10.0, "2026-01-02": 10.5, "2026-12-16": 12.0})["ytd"], 0.2)
        self.assertIsNone(quotes.ytd({"2026-03-20": 10.0, "2026-12-16": 12.0})["ytd"])

    def test_history_drops_the_unfinished_day(self):
        import quotes
        ts = [1765895400, 1765981800]                    # 9:30 AM New York on Dec 16 and 17, 2025
        doc = {"chart": {"result": [{"meta": {"gmtoffset": -18000}, "timestamp": ts,
                                     "indicators": {"quote": [{"close": [10.0, 11.0]}], "adjclose": [{"adjclose": [9.9, 11.0]}]}}]}}
        self.assertEqual(quotes.parse_history(doc, "2025-12-16"), ({"2025-12-16": 10.0}, {"2025-12-16": 9.9}))


class OneOff(unittest.TestCase):
    def test_one_off_rebalance_trades_but_is_not_a_new_week(self):
        days = ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"]

        class FakeU:
            def price(self, k, d, back=5):
                return 100.0 + (days.index(d) if k.startswith("N") else 0)
        bench = {"SPY": {d: 500.0 for d in days}}
        old, new = ["T%d" % i for i in range(10)], ["N%d" % i for i in range(10)]
        wk = lambda R, p, **x: dict({"R": R, "strategies": {"C": p, "SPY": ["SPY"]}}, **x)
        weeks = [wk(days[0], old), wk(days[2], new, one_off=True), wk(days[5], old)]
        sim, spy = (perf.simulate(FakeU(), bench, weeks, s, days[-1]) for s in ("C", "SPY"))
        self.assertEqual([L["R"] for L in sim["log"]], [days[0], days[2], days[5]])
        self.assertGreater(sim["values"][4][1], sim["values"][2][1])          # holds the new list after the one-off
        st = perf.stats(sim, spy, FakeU(), bench)
        self.assertEqual(st["weeks_beat"] + st["weeks_lag"], 2)               # two Tuesdays, not three periods
        self.assertEqual(cal.rebalance_dates("2026-12-18", "2026-12-29")[1:], ["2026-12-22", "2026-12-29"])

    def test_weekly_breakdown_adds_up_to_the_total_return(self):
        days = ["2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17"]

        class FakeU:
            def price(self, k, d, back=5):
                i = days.index(d)
                return 100.0 + (i if k.startswith("N") else -i)
        bench = {"SPY": {d: 500.0 + i for i, d in enumerate(days)}}
        old, new = ["T%d" % i for i in range(10)], ["N%d" % i for i in range(10)]
        wk = lambda R, p, **x: dict({"R": R, "strategies": {"C": p, "SPY": ["SPY"]}}, **x)
        weeks = [wk(days[0], old), wk(days[2], new, one_off=True), wk(days[5], old)]
        fills = {days[5]: {"prices": dict({k: 110.0 for k in new}, **{k: 80.0 for k in old}, SPY=510.0), "local": "9:00 AM CT"}}
        sim, spy = (perf.simulate(FakeU(), bench, weeks, s, days[-1], fills) for s in ("C", "SPY"))
        w = perf.weekly(sim, spy)
        self.assertEqual([(x["R"], x["end"], x["days"], x["open"]) for x in w], [(days[0], days[5], 5, False), (days[5], days[7], 3, True)])
        self.assertEqual([len(x["lists"]) for x in w], [2, 1])                       # the one-off is a second list, not a week
        self.assertEqual(w[0]["lists"][0]["rows"][0]["ret"], -0.02)                  # $100 to $98 when it was replaced
        self.assertAlmostEqual(w[0]["lists"][1]["rows"][0]["ret"], 110 / 102 - 1, places=4)      # sold at the 9:00 AM price, not the close
        self.assertAlmostEqual(w[1]["lists"][0]["rows"][0]["ret"], 93 / 80 - 1, places=4)
        for sid, x in (("C", sim), ("SPY", spy)):                                    # weeks compound to the total, costs included
            self.assertAlmostEqual((1 + w[0][sid]) * (1 + w[1][sid]), x["values"][-1][1] / 10000, places=4)


class Quotes(unittest.TestCase):
    def test_parse_maps_share_classes_and_skips_bad_quotes(self):
        import quotes
        meta = lambda **k: [{"meta": dict({"regularMarketPrice": 10.0, "regularMarketChangePercent": -1.25, "regularMarketTime": 5}, **k)}]
        doc = {"spark": {"result": [
            {"symbol": "BRK-B", "response": meta()}, {"symbol": "AAA", "response": meta(regularMarketChangePercent=0)},
            {"symbol": "BBB", "response": meta(regularMarketChangePercent=None)}, {"symbol": "CCC", "response": []},
            {"symbol": "ZZZ", "response": meta()}]}}
        self.assertEqual(quotes.parse(doc, ["BRK/B", "AAA", "BBB", "CCC"]), {"BRK/B": [10.0, -0.0125, 5], "AAA": [10.0, 0.0, 5]})

    def spark(self, sym, closes, latest, vol):
        ts = [1765895400, 1765981800, 1766068200]        # 9:30 AM New York on Dec 16, 17 and 18, 2025
        return {"symbol": sym, "response": [{"meta": {"gmtoffset": -18000, "regularMarketTime": ts[latest] + 23400, "regularMarketVolume": vol},
                                             "timestamp": ts, "indicators": {"quote": [{"close": closes}]}}]}

    def test_closes_skip_the_unfinished_day_and_give_volume_for_the_latest_only(self):
        import quotes
        doc = {"spark": {"result": [self.spark("BRK-B", [10.0, None, 12.0], 2, 900), {"symbol": "CCC", "response": []}]}}
        self.assertEqual(quotes.parse_closes(doc, ["BRK/B", "CCC"], "2025-12-17"), {"BRK/B": {"2025-12-16": [10.0, 0]}})
        self.assertEqual(quotes.parse_closes(doc, ["BRK/B"], "2025-12-18")["BRK/B"]["2025-12-18"], [12.0, 900])

    def test_saved_closes_are_kept_and_missed_days_filled(self):
        import pipeline as P
        import quotes
        D = tempfile.mkdtemp()
        os.makedirs(D + "/market")
        json.dump({"AAA": [9.5, 7]}, open(D + "/market/2025-12-16.json", "w"))
        json.dump({"AAA": [11.5, 0]}, open(D + "/market/2025-12-18.json", "w"))
        doc = {"spark": {"result": [self.spark("AAA", [10.0, 11.0, 12.0], 2, 900), self.spark("BBB", [1.0, 2.0, 3.0], 2, 50)]}}
        old = P.session_date, quotes.subprocess.run
        P.session_date = lambda: "2025-12-18"
        quotes.subprocess.run = lambda *a, **k: type("R", (), {"stdout": json.dumps(doc).encode()})
        try:
            self.assertEqual(quotes.save_market(D, ["AAA", "BBB"], back=3), 2)
            got = {d: json.load(open("%s/market/2025-12-%s.json" % (D, d))) for d in ("16", "17", "18")}
            self.assertEqual(got["16"], {"AAA": [9.5, 7]})
            self.assertEqual(got["17"], {"AAA": [11.0, 0], "BBB": [2.0, 0]})
            self.assertEqual(got["18"], {"AAA": [11.5, 900], "BBB": [3.0, 50]})
            quotes.subprocess.run = lambda *a, **k: type("R", (), {"stdout": b""})
            quotes.time.sleep, keep = (lambda s: None), quotes.time.sleep
            self.assertEqual(quotes.save_market(D, ["AAA", "BBB"]), 0)       # source down: nothing written
            quotes.time.sleep = keep
        finally:
            P.session_date, quotes.subprocess.run = old
            shutil.rmtree(D)


class BuyPrices(unittest.TestCase):
    def test_old_trades_are_refused_and_the_backup_fills_gaps(self):
        import time
        import rebalance as RB
        old = RB.Q.batch, RB.quote
        RB.Q.batch = lambda ks: {k: v for k, v in {"AAA": [10.0, 0, time.time() - 5], "BBB": [20.0, 0, time.time() - 5000]}.items() if k in ks}
        RB.quote = lambda s: (21.0, "x", None) if s == "BBB" else (None, None, None)
        try:
            prices, _, missing, backup = RB.snapshot(["AAA", "BBB", "CCC"], tries=1)
            self.assertEqual((prices, missing, backup), ({"AAA": 10.0, "BBB": 21.0}, ["CCC"], ["BBB"]))
        finally:
            RB.Q.batch, RB.quote = old


class ValueDataOutage(unittest.TestCase):
    def test_a_dead_source_keeps_saved_estimates_and_stops_early(self):
        import valuedata as V
        root = tempfile.mkdtemp()
        D = root + "/state"
        os.makedirs(D + "/market"), os.makedirs(root + "/data/ics")
        keys = ["K%d" % i for i in range(100)]
        put = lambda p, x: json.dump(x, open(p, "w"))
        put(root + "/data/ics/rankings.json", {"rows": [{"k": k} for k in keys]})
        put(D + "/us.json", {k: [] for k in keys}), put(D + "/value_px.json", {k: {"2025-12-16": 1.0} for k in keys})
        put(D + "/value_eps.json", {k: {"at": "2025-01-01", "fwd": 5.0, "ttm": 4.0} for k in keys})

        def dead(k):
            raise RuntimeError("fetch failed")
        old = dict(V.JOBS)
        V.JOBS.update({j: dead for j in V.JOBS})
        try:
            V.update(D, root, budget=60)
            eps = json.load(open(D + "/value_eps.json"))
            self.assertTrue(all(e["fwd"] == 5.0 for e in eps.values() if isinstance(e, dict) and "fwd" in e))
            tried = sum("err" in e for e in eps.values())
            self.assertLess(tried, 40)
        finally:
            V.JOBS.update(old)
            shutil.rmtree(root)


if __name__ == "__main__":
    unittest.main()


class ConsensusTests(unittest.TestCase):
    """The feed for the ranking engine (consensus.py). The engine itself is tested in consensusRanking.test.mjs, run below."""

    def _signals(self, fill):
        """fill(fund, day index) -> holdings. Three ETFs, five days."""
        funds = ["A", "B", "C"]
        st = Store(funds, {"t" + f: ("Co" + f, [f]) for f in funds})
        for j, d in enumerate(DAYS):
            for f in funds:
                st.put(d, f, fill(f, j))
        U = st.universe()
        sig = consensus.signals(U, data.build_moves(U)[0], DAYS[-1])
        return st, sig

    def test_engine(self):
        import subprocess
        here = os.path.dirname(os.path.abspath(__file__))
        r = subprocess.run(["node", "--test", os.path.join(here, "consensusRanking.test.mjs")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1000:])

    def test_page_and_pipeline_use_the_same_engine(self):
        import re
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        js = re.sub(r"^export ", "", open(root + "/lib/consensusRanking.js").read(), flags=re.M).strip()
        self.assertIn(js, open(root + "/index.html").read(), "run tools/build_engine.sh")

    def test_every_voting_etf_has_a_mandate(self):
        cfg, _ = build.cfg_teams()
        self.assertEqual([f["id"] for f in cfg["funds"] if not f.get("themed") and f["id"] not in consensus.MANDATES], [])

    def test_investor_money_is_not_a_vote(self):
        """A creation makes the ETF buy 20% more of everything, a redemption sells 20%: raw dollars move, nobody chose to trade."""
        def fill(f, j):
            g = {"A": 1.2, "B": 0.8}.get(f, 1) if j == 4 else 1
            h = {k: (n * g, m * g) for k, (n, m) in dict(filler(), AAA=(1000, 100000.0), BBB=(1000, 100000.0)).items()}
            if f == "A" and j == 4:
                h["BBB"] = (1800, 180000.0)                              # +20% from investors, then +50% by choice
            return h
        st, sig = self._signals(fill)
        st.close()
        self.assertNotIn("AAA", sig["pairs"])
        rows = {r["k"]: r for r in consensus.rank(sig, window=5)}
        self.assertEqual((rows["BBB"]["buyers"], rows["BBB"]["sellers"]), (1, 0))
        self.assertAlmostEqual(sig["pairs"]["BBB"][0][3][0][1], 0.5, delta=0.01)          # 600 chosen on 1,200 after the inflow
        self.assertAlmostEqual(rows["BBB"]["raw"], 80000 - 20000, delta=5)                # raw: +800 and -200 shares at $100

    def test_position_before_and_after(self):
        st, sig = self._signals(lambda f, j: dict(filler(), AAA=((1300, 130000.0) if f == "A" and j == 4 else (1000, 100000.0))))
        st.close()
        fi, now, was, tr = sig["pairs"]["AAA"][0]
        tot = 30 * 10000 * 50.0
        self.assertEqual((sig["funds"][fi]["id"], tr[0][4]), ("A", 0))
        self.assertAlmostEqual(now, 130000 / (tot + 130000), places=4)
        self.assertAlmostEqual(was[0], 100000 / (tot + 100000), places=4)
        self.assertEqual(sig["hold"]["AAA"], [0, 1, 2])

    def test_the_locked_tuesday_list_is_the_top_of_the_ranking(self):
        def fill(f, j):
            a, b = (1300 if j == 4 else 1000), (1300 if j == 4 and f == "A" else 1000)
            return dict(filler(), AAA=(a, a * 100.0), BBB=(b, b * 100.0))
        st, sig = self._signals(fill)
        rec, _ = build.make_week(st.D, "2026-12-08", st.cfg, st.teams, None)
        st.close()
        ranked = consensus.rank(sig)
        self.assertEqual([r["k"] for r in ranked], ["AAA", "BBB"])        # 3 of 3 ETFs buying, then 1 of 1
        self.assertEqual(rec["strategies"]["C"], [r["k"] for r in ranked if r.get("top")])
        self.assertEqual(rec["strategies"]["C"], [])                      # fewer than 5 buying ETFs: neither makes the top 10
        self.assertEqual([r["comp"] for r in rec["ac10"]["strict"]], [r["score"] for r in ranked if r.get("top")])

    def test_the_tuesday_list_is_not_locked_before_tuesday(self):
        st, _ = self._signals(lambda f, j: dict(filler(), AAA=(1000 + j, 100000.0)))
        U = st.universe()
        self.assertEqual(build.ensure_weeks(st.D, st.cfg, st.teams, U, today="2026-12-07")[-1:], ["2026-12-01"])
        self.assertEqual(build.ensure_weeks(st.D, st.cfg, st.teams, U, today="2026-12-08")[-1:], ["2026-12-08"])
        st.close()


class StaleFileTests(unittest.TestCase):
    def test_blackrock_requests_get_past_the_site_cache(self):
        import pipeline as P
        seen, old = [], P.get
        csvtxt = 'X ETF\nFund Holdings as of,"Dec 21, 2026"\nTicker,Name,Sector,Asset Class,Market Value,Quantity,Location\nAAA,A CO,Energy,Equity,100,2,United States\n'
        P.get = lambda u, *a, **k: seen.append(u) or csvtxt.encode()
        try:
            asof, _, rows = P.f_ishares({"path": "/p"})
        finally:
            P.get = old
        self.assertRegex(seen[0], r"latest-holdings\.csv\?t=\d+$")
        self.assertEqual((asof, len(rows)), ("2026-12-21", 1))
