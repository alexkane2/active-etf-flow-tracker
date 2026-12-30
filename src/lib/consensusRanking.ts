/**
 * Consensus ranking: how broadly do the tracked ETFs agree on a stock?
 *
 * Pure functions, no I/O. The Python pipeline has already taken investor money (creations and redemptions), price moves,
 * splits, mergers and rounding noise out of every trade (pipeline/ics/data.py); this module only counts and ranks what is left.
 * The same code ranks the page in the browser and the locked Tuesday list on the server, so they cannot disagree.
 */

/** One ETF's net choice in one stock over one period. */
export type Trade = [
  weight: number,        // weight added or removed by trading, as a share of the ETF's assets (0.002 = 0.2%)
  change: number | null, // the same trade as a share of the position held before it (0.3 = +30%); null = held nothing before
  usd?: number,          // flow-adjusted dollars
  shares?: number,       // flow-adjusted shares
  age?: number,          // trading days since the ETF's last trade in the period (0 = latest day)
];
/** ETF index, weight now, weight before each period (null = unknown), trade in each period (0 = none). */
export type Pair = [fund: number, now: number, before: (number | null)[], trades: (Trade | 0)[]];

export interface Fund { id: string; name?: string; co?: string; mandate?: string; style?: string; aum?: number | null; asOf?: string | null }
export interface Signals {
  asOf: string;
  windows: number[];
  funds: Fund[];
  pairs: Record<string, Pair[]>;
  hold?: Record<string, number[]>;                       // ETFs that own the stock now
  raw?: Record<string, [fund: number, usd: number][][]>; // per period: unadjusted dollar change, investor money included
  prevTop?: string[];                                    // the previous trading day's top 10, for the keep-within rule
}
export interface Options {
  window?: number; mandate?: string; style?: string;
  weighting?: "equal" | "sqrtAum"; // equal: one ETF, one vote (default)
}
export type Direction = "Initiated" | "Added" | "Trimmed" | "Exited";
export interface Contributor {
  fund: Fund; direction: Direction; signal: number; weight: number; change: number | null; usd: number | null; shares: number | null;
  age: number; before: number | null; now: number; late: boolean;
  window: number;                                        // the period this trade is measured over
}
export interface Row {
  k: string; score: number; breadth: number; buyers: number; sellers: number; active: number; covered: number; holders: number;
  confidence: number; level: "High" | "Medium" | "Low"; mandates: number; cluster: { by: "mandate" | "company"; name: string; share: number } | null;
  parts?: Record<number, number>;                        // blended view: the score of each period
  netWeight: number; usd: number; raw: number | null; contributors: Contributor[];
  netBuyers?: number;                                    // blended view: ETFs whose latest decision was to buy, minus those that sold
  top?: boolean;                                         // blended view: in the top 10
}

export const RULES = {
  window: 5,           // rolling lookback of one period, trading days
  // Most in Favor: share of each period's score. The periods overlap, so a trade from the last 5 days counts in all four (1.0),
  // one 6 to 15 days back 0.6, 16 to 30 days back 0.3, 31 to 60 days back 0.1, and older ones not at all.
  blend: { 5: 0.4, 15: 0.3, 30: 0.2, 60: 0.1 } as Record<number, number>,
  k: 15,               // shrinkage: agreement among n ETFs is multiplied by n / (n + k)
  // Top 10 (CR-3.0): only stocks with at least minBuyers more buying ETFs than selling ones (each ETF's latest decision over
  // the 60 days) can enter, and a stock already in the top 10 stays while it is still eligible and ranks within keepWithin.
  topN: 10, minBuyers: 5, keepWithin: 20,
  minWeight: 0.0001,   // a trade under 0.01% of the ETF is noise
  minChange: 0.05,     // ...and it must move the position by 5%,
  bigWeight: 0.001,    // or be worth 0.10% of the ETF
  fullWeight: 0.0025,  // size stops counting at 0.25% of the ETF, so one huge trade cannot dominate
  clusterShare: 0.6, clusterMin: 3,
};

/** Balance of the votes (-1 all selling, +1 all buying) as a score from 0 to 100; 50 = no lean either way. */
export const toScore = (balance: number) => Math.round(100 * (50 + 50 * balance)) / 100;

const clamp = (x: number, a: number, b: number) => Math.min(b, Math.max(a, x));

/** +1 bought, -1 sold, 0 too small to mean anything. */
export function direction(t: Trade | 0 | undefined): -1 | 0 | 1 {
  if (!t) return 0;
  const [w, change] = t, size = Math.abs(w);
  if (!(size >= RULES.minWeight)) return 0;
  if (change != null && Math.abs(change) < RULES.minChange && size < RULES.bigWeight) return 0;
  return w > 0 ? 1 : -1;
}

/** One ETF's vote, always between -1 and +1: half for the direction, up to a quarter each for size and for being recent. */
export function signal(t: Trade | 0 | undefined, window: number): number {
  const d = direction(t);
  if (!d || !t) return 0;
  const size = clamp(Math.abs(t[0]) / RULES.fullWeight, 0, 1);
  const recent = window > 1 ? clamp(1 - (t[4] ?? window - 1) / (window - 1), 0, 1) : 1;
  return d * (0.5 + 0.25 * size + 0.25 * recent);
}

/** n / (n + k): 2 of 2 ETFs agreeing says less than 14 of 17. */
export const shrink = (n: number, k = RULES.k) => (n > 0 ? n / (n + k) : 0);

/** Vote weights averaging 1. Missing assets fall back to an equal vote; no ETF gets more than 2 or less than 0.5. */
export function voteWeights(funds: Fund[], weighting: Options["weighting"] = "equal"): number[] {
  const root = funds.map(f => (f.aum && f.aum > 0 ? Math.sqrt(f.aum) : null));
  const known = root.filter((x): x is number => x != null);
  if (weighting === "equal" || !known.length) return funds.map(() => 1);
  const mean = known.reduce((a, b) => a + b, 0) / known.length;
  return root.map(x => (x == null ? 1 : clamp(x / mean, 0.5, 2)));
}

function clusterOf(buyers: Contributor[]): Row["cluster"] {
  if (buyers.length < RULES.clusterMin) return null;
  let best: Row["cluster"] = null;
  for (const by of ["mandate", "company"] as const) {
    const n = new Map<string, number>();
    for (const b of buyers) {
      const name = by === "mandate" ? b.fund.mandate : b.fund.co;
      if (name) n.set(name, (n.get(name) ?? 0) + 1);
    }
    for (const [name, c] of n) {
      const share = c / buyers.length;
      if (share >= RULES.clusterShare && (!best || share > best.share)) best = { by, name, share };
    }
  }
  return best;
}

export function rankStocks(sig: Signals, opt: Options = {}): Row[] {
  const window = opt.window ?? RULES.window, wi = sig.windows.indexOf(window);
  if (wi < 0) throw new Error("no such period: " + window);
  const inside = sig.funds.map(f => (!opt.mandate || (f.mandate ?? "Other") === opt.mandate) && (!opt.style || f.style === opt.style));
  const q = voteWeights(sig.funds, opt.weighting);
  const rows: Row[] = [];
  for (const [k, pairs] of Object.entries(sig.pairs)) {
    const contributors: Contributor[] = [];
    let votes = 0, weights = 0;
    for (const [fi, now, before, trades] of pairs) {
      const t = trades[wi], d = inside[fi] ? direction(t) : 0;
      if (!d || !t) continue;
      const s = signal(t, window), was = before[wi] ?? null, fund = sig.funds[fi];
      votes += q[fi] * s; weights += q[fi];
      contributors.push({
        fund, signal: s, weight: t[0], change: t[1], usd: t[2] ?? null, shares: t[3] ?? null, age: t[4] ?? window - 1, before: was, now,
        direction: d > 0 ? (was === 0 && now > 0 ? "Initiated" : "Added") : (now === 0 ? "Exited" : "Trimmed"),
        late: !!fund.asOf && fund.asOf < sig.asOf, window,
      });
    }
    if (!contributors.length) continue;
    const up = contributors.filter(c => c.signal > 0), down = contributors.length - up.length, active = contributors.length;
    const held = (sig.hold?.[k] ?? []).filter(i => inside[i]), ids = new Set(held.map(i => sig.funds[i].id));
    contributors.forEach(c => ids.add(c.fund.id));
    const sum = (a: Contributor[], f: (c: Contributor) => number) => a.reduce((x, c) => x + f(c), 0);
    const confidence = shrink(active), raw = sig.raw?.[k]?.[wi];
    rows.push({
      k, score: toScore((votes / weights) * confidence), breadth: (up.length - down) / Math.max(active, 1),
      buyers: up.length, sellers: down, active, covered: ids.size, holders: held.length,
      confidence, level: active >= 10 ? "High" : active >= 5 ? "Medium" : "Low",
      mandates: new Set(up.map(c => c.fund.mandate ?? "Other")).size, cluster: clusterOf(up),
      netWeight: sum(contributors, c => c.weight),
      usd: sum(contributors, c => c.usd ?? 0),
      raw: raw ? raw.reduce((a, [i, v]) => a + (inside[i] ? v : 0), 0) : null,
      contributors: contributors.sort((a, b) => b.signal - a.signal || (a.fund.id < b.fund.id ? -1 : 1)),
    });
  }
  const tie = (a: Row, b: Row) => b.active - a.active || b.holders - a.holders || (a.k < b.k ? -1 : 1);
  return rows.sort((a, b) => b.score - a.score || tie(a, b));
}

/**
 * Most in Favor: the consensus score of each period, blended so that recent trades weigh most and older ones taper off.
 * Buying that keeps going shows up in every period and builds the score up; buying that stops fades out over 60 days.
 * Counts, weights and dollars on the row are those of the shortest period. Contributors are every ETF with a vote in any period,
 * each shown over the shortest period in which it has one (its latest decision).
 */
export function rankBlend(sig: Signals, opt: Omit<Options, "window"> = {}): Row[] {
  const windows = [...sig.windows].sort((a, b) => a - b);
  const by = windows.map(window => new Map(rankStocks(sig, { ...opt, window }).map(r => [r.k, r])));
  const rows: Row[] = [];
  for (const k of new Set(by.flatMap(m => [...m.keys()]))) {
    const parts: Record<number, number> = {}, seen = new Map<string, Contributor>();
    let score = 0;
    windows.forEach((w, i) => {
      const r = by[i].get(k);
      parts[w] = r?.score ?? 50;                          // nobody traded it: no lean
      score += (RULES.blend[w] ?? 0) * parts[w];
      r?.contributors.forEach(c => { if (!seen.has(c.fund.id)) seen.set(c.fund.id, c); });
    });
    const contributors = [...seen.values()].sort((a, b) => a.window - b.window || b.signal - a.signal || (a.fund.id < b.fund.id ? -1 : 1));
    const base = by[0].get(k), any = base ?? by.map(m => m.get(k)).find(r => r)!, raw = sig.raw?.[k]?.[sig.windows.indexOf(windows[0])];
    rows.push({
      ...any, ...(base ? {} : { breadth: 0, buyers: 0, sellers: 0, active: 0, covered: any.holders, confidence: 0, level: "Low" as const, mandates: 0,
        netWeight: 0, usd: 0, raw: raw ? raw.reduce((a, [, v]) => a + v, 0) : null }),
      score: Math.round(score * 100) / 100, parts, contributors, cluster: clusterOf(contributors.filter(c => c.signal > 0)),
    });
  }
  rows.sort((a, b) => b.score - a.score || b.active - a.active || b.holders - a.holders || (a.k < b.k ? -1 : 1));
  for (const r of rows) r.netBuyers = r.contributors.filter(c => c.signal > 0).length - r.contributors.filter(c => c.signal < 0).length;
  if (opt.mandate || opt.style) return rows;              // filtered views are plain score order
  const top = new Set(pickTop(rows, sig.prevTop));
  for (const r of rows) r.top = top.has(r.k);
  return [...rows.filter(r => r.top), ...rows.filter(r => !r.top)];
}

/**
 * The top 10, from rows in score order. Eligible: score above 50 and at least RULES.minBuyers net buying ETFs. Stocks in the
 * previous day's top 10 stay while eligible and within the first RULES.keepWithin eligible rows; the rest is filled in score order.
 */
export function pickTop(rows: Row[], prevTop: string[] = []): string[] {
  const ok = rows.filter(r => r.score > 50 && (r.netBuyers ?? 0) >= RULES.minBuyers);
  const place = new Map(ok.map((r, i) => [r.k, i]));
  const keep = new Set(prevTop.filter(k => (place.get(k) ?? Infinity) < RULES.keepWithin));
  const out = ok.filter(r => keep.has(r.k)).slice(0, RULES.topN);
  for (const r of ok) if (out.length < RULES.topN && !keep.has(r.k)) out.push(r);
  return out.sort((a, b) => place.get(a.k)! - place.get(b.k)!).map(r => r.k);
}
