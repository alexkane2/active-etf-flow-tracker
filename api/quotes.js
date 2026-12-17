// Live 1-day price change for every stock in the Stock Rankings (display only, never affects a score).
// The stock list is fixed by the last daily update (data/ics/quotes.json), so this cannot be used to look up anything else.
// Answers are cached for 60 seconds, so any number of page views makes at most about one round of requests a minute.
const snap = require("../data/ics/quotes.json");

const SIZE = 20;                                   // the most symbols the source accepts in one request
const sym = k => k.replace("/", "-");

async function batch(keys) {
  const url = "https://query1.finance.yahoo.com/v7/finance/spark?range=1d&interval=1d&symbols=" + keys.map(k => encodeURIComponent(sym(k))).join(",");
  const r = await fetch(url, { headers: { "User-Agent": "Mozilla/5.0 (compatible; active-etf-flow-tracker/1.0)" }, signal: AbortSignal.timeout(7000) });
  if (!r.ok) throw new Error("source answered " + r.status);
  const back = Object.fromEntries(keys.map(k => [sym(k), k])), out = {};
  for (const x of (await r.json()).spark.result || []) {
    const m = x.response && x.response[0] && x.response[0].meta, k = back[x.symbol];
    if (k && m && m.regularMarketPrice > 0 && Number.isFinite(m.regularMarketChangePercent) && m.regularMarketTime)
      out[k] = [m.regularMarketPrice, +(m.regularMarketChangePercent / 100).toFixed(5), m.regularMarketTime];
  }
  return out;
}

module.exports = async (req, res) => {
  const keys = Object.keys(snap.q), jobs = [];
  for (let i = 0; i < keys.length; i += SIZE) jobs.push(keys.slice(i, i + SIZE));
  const got = await Promise.allSettled(jobs.map(batch));
  const q = Object.assign({}, ...got.filter(g => g.status === "fulfilled").map(g => g.value));
  const n = Object.keys(q).length;
  if (n < keys.length / 2) {                       // mostly failed: the page keeps showing the saved prices
    const bad = got.find(g => g.status === "rejected");
    res.setHeader("Cache-Control", "public, s-maxage=30");
    return res.status(502).json({ error: "live prices unavailable", got: n, of: keys.length, why: bad ? String(bad.reason.message).slice(0, 80) : "" });
  }
  res.setHeader("Cache-Control", "public, max-age=0, s-maxage=60, stale-while-revalidate=60");
  res.status(200).json({ live: true, q });
};
