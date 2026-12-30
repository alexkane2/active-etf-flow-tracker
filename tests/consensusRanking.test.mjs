// Ranking engine checks: node --test tests/consensusRanking.test.mjs (also run by tests/test_ics.py, so every daily build runs them)
import test from "node:test";
import assert from "node:assert/strict";
import { rankStocks, rankBlend, signal, lean, voteWeights, direction, toScore, RULES } from "../lib/consensusRanking.js";

const T = (w = 0.0025, change = 0.2, age = 0) => [w, change, w * 1e8, w * 1e6, age];
/** stocks: {K: [trade or null per ETF]}, one 5-day period; every ETF held 1% before. */
const make = (stocks, fund = i => ({ mandate: "M" + (i % 5), co: "C" + (i % 5), style: "quant", aum: 1e9 })) => {
  const n = Math.max(...Object.values(stocks).map(a => a.length));
  return { asOf: "2026-12-21", windows: [5], funds: [...Array(n).keys()].map(i => ({ id: "F" + i, asOf: "2026-12-21", ...fund(i) })),
    pairs: Object.fromEntries(Object.entries(stocks).map(([k, a]) => [k, a.flatMap((t, i) => t ? [[i, 0.01 + t[0], [0.01], [t]]] : [])])) };
};
const buy = n => Array(n).fill(T()), sell = n => Array(n).fill(T(-0.0025, -0.2));
const by = (rows, k) => rows.find(r => r.k === k);

test("breadth is buyers minus sellers over the ETFs that traded", () => {
  const r = rankStocks(make({ A: [...buy(14), ...sell(3)] }))[0];
  assert.deepEqual([r.buyers, r.sellers, r.active, r.level], [14, 3, 17, "High"]);
  assert.ok(Math.abs(r.breadth - 11 / 17) < 1e-9);
});
test("2 of 2 does not beat broad buying", () => {
  const rows = rankStocks(make({ TINY: buy(2), BROAD: [...buy(14), ...sell(3)] }));
  assert.deepEqual(rows.map(r => r.k), ["BROAD", "TINY"]);
  assert.equal(by(rows, "TINY").breadth, 1);
  assert.ok(lean(2) < lean(11) && lean(0) === 0 && lean(-3) === -lean(3));
});
test("equal agreement: more ETFs rank higher, and exact ties have a fixed order", () => {
  assert.deepEqual(rankStocks(make({ ONE: buy(1), B: buy(3), A: buy(3) })).map(r => r.k), ["A", "B", "ONE"]);
});
test("one whale trade cannot take over", () => {
  assert.equal(signal(T(0.9, 50), 5), 1);                                   // a vote never exceeds 1
  const s = { WHALE: [T(0.9, 50), ...sell(3)], WIDE: buy(4) }, big = i => ({ aum: i ? 1e8 : 1e12 });
  for (const weighting of ["equal", "sqrtAum"]) {
    const rows = rankStocks(make(s, big), { weighting });
    assert.equal(rows[0].k, "WIDE");
    if (weighting === "equal") assert.ok(by(rows, "WHALE").score < 50);       // three sellers outvote one whale
  }
});
test("the scale runs from 0 to 100 with 50 as the midpoint", () => {
  assert.deepEqual([toScore(-1), toScore(0), toScore(1)], [0, 50, 100]);
  const rows = rankStocks(make({ UP: buy(5), EVEN: [...buy(3), ...sell(3)], DOWN: sell(5) }));
  assert.deepEqual(rows.map(r => r.k), ["UP", "EVEN", "DOWN"]);
  assert.equal(by(rows, "EVEN").score, 50);
  assert.ok(Math.abs(by(rows, "UP").score + by(rows, "DOWN").score - 100) < 0.02);
});
test("noise and passive scaling (no active trade) are not votes", () => {
  assert.equal(direction(0), 0);
  assert.equal(direction(T(0.00005, 0.5)), 0);                               // under 0.01% of the ETF
  assert.equal(direction(T(0.0005, 0.02)), 0);                               // 2% of the position and small
  assert.equal(direction(T(0.002, 0.02)), 1);                                // 2% of a very large position is a real trade
  assert.equal(rankStocks(make({ A: [T(0.0005, 0.02)] })).length, 0);
});
test("recent trades count more", () => {
  assert.ok(signal(T(0.001, 0.2, 0), 5) > signal(T(0.001, 0.2, 4), 5));
  assert.ok(signal(T(0.001, 0.2, 4), 5) >= 0.5);
});
test("missing optional fields fall back instead of failing", () => {
  const sig = make({ A: [[0.002, null], [0.002, 0.3], [0.002, 0.3]] }, () => ({ aum: null, asOf: null }));
  sig.pairs.A[0][2] = [null];
  const r = rankStocks(sig, { weighting: "sqrtAum" })[0];
  assert.ok(Number.isFinite(r.score));
  assert.deepEqual([r.raw, r.mandates, r.cluster, r.contributors.find(c => c.fund.id === "F0").direction], [null, 1, null, "Added"]);
  assert.deepEqual(voteWeights([{ id: "x" }, { id: "y", aum: 4e9 }], "sqrtAum"), [1, 1]);
});
test("clustered buyers are flagged, spread-out buyers are not", () => {
  const c = rankStocks(make({ A: buy(5) }, i => ({ mandate: i < 4 ? "Growth" : "Value", co: "C" + i })))[0];
  assert.deepEqual([c.cluster.by, c.cluster.name, c.mandates], ["mandate", "Growth", 2]);
  assert.equal(rankStocks(make({ A: buy(5) }))[0].cluster, null);
  assert.equal(rankStocks(make({ A: buy(4) }, i => ({ mandate: "M" + i, co: "Same" })))[0].cluster.by, "company");
});
test("directions and filters", () => {
  const sig = make({ A: [T(0.01, null), T(), T(-0.01, -1), T(-0.0025, -0.2)] }, i => ({ style: i ? "quant" : "discretionary" }));
  sig.pairs.A[0][2] = [0]; sig.pairs.A[2][1] = 0;
  const r = rankStocks(sig)[0];
  assert.deepEqual(Object.fromEntries(r.contributors.map(c => [c.fund.id, c.direction])), { F0: "Initiated", F1: "Added", F2: "Exited", F3: "Trimmed" });
  assert.equal(rankStocks(sig, { style: "discretionary" })[0].active, 1);
});
test("an ETF whose file is behind the date is marked late", () => {
  const sig = make({ A: buy(2) }); sig.funds[1].asOf = "2026-12-18";
  assert.deepEqual(rankStocks(sig)[0].contributors.map(c => c.late), [false, true]);
});

/** Four periods; each trade is [days ago], placed in every period long enough to contain it. */
const blendSig = stocks => {
  const W = [5, 15, 30, 60], sig = make(Object.fromEntries(Object.entries(stocks).map(([k, a]) => [k, a.map(() => T())])));
  sig.windows = W;
  for (const [k, ages] of Object.entries(stocks)) sig.pairs[k] = ages.map((age, i) =>
    [i, 0.012, W.map(() => 0.01), W.map(n => age < n ? T(0.0025, 0.2, age) : 0)]);
  return sig;
};
test("the score tapers: newer trades beat older ones, and nothing counts after 60 days", () => {
  assert.ok(Math.abs(Object.values(RULES.blend).reduce((a, b) => a + b) - 1) < 1e-9);
  const rows = rankBlend(blendSig({ D2: Array(6).fill(2), D10: Array(6).fill(10), D20: Array(6).fill(20), D45: Array(6).fill(45), D70: Array(6).fill(70) }));
  assert.deepEqual(rows.map(r => r.k), ["D2", "D10", "D20", "D45"]);
  assert.ok(rows.every((r, i) => !i || r.score < rows[i - 1].score) && rows[3].score > 50);
  for (const r of rows) assert.ok(Math.abs(r.score - Object.entries(RULES.blend).reduce((a, [w, x]) => a + x * r.parts[w], 0)) < 0.06);
});
test("buying that keeps going builds up: more ETFs joining over the weeks score higher than one burst of the same recent size", () => {
  const rows = rankBlend(blendSig({ BURST: [1, 1, 1, 1], STEADY: [1, 1, 1, 1, 9, 12, 20, 25, 40, 50] }));
  assert.equal(rows[0].k, "STEADY");
});
test("a stock with only older trades keeps a row, with empty 5-day columns", () => {
  const r = rankBlend(blendSig({ A: [20, 20] }))[0];
  assert.deepEqual([r.buyers, r.active, r.netWeight, r.contributors.length, r.contributors[0].window], [0, 0, 0, 2, 30]);
});
test("every buying ETF raises the score and every selling ETF lowers it", () => {
  const score = (b, s) => rankStocks(make({ A: [...buy(b), ...sell(s)] }))[0].score;
  for (let n = 1; n < 40; n++) assert.ok(score(n + 1, 3) > score(n, 3) && score(n, 4) < score(n, 3));
});
test("the list is in score order with no other rule, and net buyers are counted", () => {
  const rows = rankBlend(blendSig({ WIDE: Array(8).fill(1), FEW: Array(4).fill(1), ONE: [1], OLD: Array(9).fill(40) }));
  assert.ok(rows.every((r, i) => !i || r.score <= rows[i - 1].score));
  assert.deepEqual(rows.map(r => [r.k, r.netBuyers]), [["WIDE", 8], ["FEW", 4], ["ONE", 1], ["OLD", 9]]);
});
