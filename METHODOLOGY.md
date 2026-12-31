# Methodology: Institutional Conviction Engine (ICS-8.0)

This is a research and recommendation tool. It never connects to a broker and never places trades. Every score here
is a hypothesis until the live track record on the Strategy Performance page says otherwise.

## 1. Audit of the earlier version (Favor Score)

| Area | Before | Now |
|---|---|---|
| Inflow adjustment | Median share change of kept holdings for every fund | Weighted median share change of kept holdings, the same for every fund |
| Dates | Raw file date | Effective market-close date per issuer convention (ARK, Fundstrat, Thrivent and Gotham label files with the next morning's date) |
| Bad files | Used as-is | Stale, duplicate, truncated and missing files are detected and never read as sales |
| Corporate actions | Not handled | Splits, cash takeovers, ticker changes and mergers are detected and excluded |
| Counting | Each ETF counted separately | Each ETF counted separately (ICS-1.0 to 2.0 counted ETFs run by the same team as one vote) |
| Score | Judgment only, no neutral guarantee | One plain number: ETFs that bought minus ETFs that sold |
| Portfolio | Top 10 by score, no rules | Eligibility rules, sector cap, cash when short, locked weekly record |
| Testing | None | Point-in-time strategy simulation, walk-forward signal check, 19 automated tests |

The Favor Score and its history are kept unchanged (`pipeline/pipeline.py build`, `data/agg.json`, `legacy.html`) and
run every day as Strategy A.

## 2. Data sources

| Data | Source | Notes |
|---|---|---|
| Daily holdings | Each issuer's public holdings file (iShares CSV, JPMorgan XLSX, Capital Group, ARK CSV, Thrivent, Fundstrat, Baron CSV, Gotham CSV, Avantis page data, Alger CSV, Dimensional CSV, Wedbush page feed) | Read once per weekday night |
| ETF shares outstanding, NAV, net assets | iShares file header, JPMorgan product data, Baron price file, Avantis page data | Net assets are used; share counts are recorded only |
| Market value | Yahoo Finance, Nasdaq as the backup | Every run; whole-company value, all share classes and partner units |
| Listing type, sector, name | Nasdaq stock screener | US-listed names only; the last saved values are kept when it is down |
| Daily close and volume of every US-listed stock | Yahoo Finance, Nasdaq as the backup | Fills any of the last 5 sessions that were missed (without volume) |
| Benchmarks and fund histories | Yahoo Finance, Nasdaq as the backup | SPY, QQQ, style and sector ETFs; up to 10 years per fund |

No private site connections, logins or paid feeds are used. No API keys are needed, so none are stored anywhere.

## 3. ETF universe

95 diversified ETFs from 12 companies vote in the rankings and the strategy, one vote each
(`pipeline/funds_config.json`; `pipeline/teams.json` only supplies each ETF's company and style). Another 19 single-theme ETFs are saved but do not vote.

**Single-theme funds do not count.** A sector or theme fund can only buy its own theme, so its purchase does not say the
stock beat the rest of the market, and sectors with more such funds would get more votes. The test is what the fund is
built to buy, not its current weights: a growth fund that holds a lot of technology by choice stays in. Not counted
(`"themed"` in the config): BAI, TEK, RBTX, IETC, JTEK, BCTK, ARKW, ARKQ, ALAI (technology, AI, robotics); JDOC, BMED, ARKG
(health care); BCFN, BPAY, ARKF (financials, fintech); JPRE (real estate); IDEF (defense); BILT (infrastructure); ARKX
(space). Their files are still saved nightly, so they can be restored without a gap. Only their closing prices are used.
ARKK stays because it buys across sectors.

Included only if the fund is an actively managed equity ETF that posts full holdings with share counts every day in a
file that can be read automatically. Excluded by design: leveraged, inverse, covered-call and option income,
passive index, fund-of-funds and bond ETFs.

Each ETF is labelled discretionary, quant or factor. Quant and factor ETFs (BlackRock Systematic, JPMorgan Research
Enhanced Index and Disciplined, Fundstrat, Gotham, Avantis, Dimensional) are included but can be filtered out (Strategy E1 uses
discretionary ETFs only).

Funds researched but not added:

| Funds | Reason |
|---|---|
| Fidelity active equity ETFs | No daily holdings file |
| T. Rowe Price active ETFs | Holdings only through a private site API |
| Humilis HIS, HISV, HISD, HISM | Holdings table loads through a private site request |
| Alger INVN | Tracks an index (Alger Russell Innovation Index), not actively managed |
| Alpha Architect QVAL, ROE, ITAN | Holdings table loads through a private site request |
| Harbor WINN | Daily file has weights only, no share counts |
| ALPS RFDA | Download needs a browser script |
| Wedbush EXEQ, IVES, IVEP, AECO | Follow an index (all but EXEQ are also single-theme) |
| Wedbush IVEA | Swaps on an AI index, no stocks |
| Dimensional DLCU | Aims to match the S&P 500 |
| Dimensional DFUS, DFAU, DFAL | Close to owning the whole market, so trades say little about stock choice |
| Dimensional international, emerging, world, real estate and bond ETFs | Foreign-listed shares, other funds, a single sector, or no stocks |
| AB HIDV | Monthly holdings |
| Principal BCHP, PY, USMC, PSC, BYRE | Site blocks automated downloads (removed at the owner's request) |
| Brandes, Davis, SEI, PGIM, GMO, Eagle | No daily holdings file found |

## 4. Data reliability

* **Effective date.** "close" issuers: file date = market close it describes. "sod" issuers: previous trading day.
* **Validation** (`pipeline.py fetch`, `ics/data.py`). A file is rejected if its date is more than 10 days old, it has
  fewer than 5 rows, it is identical to the previous file, or it has under half the previous file's rows (unless
  shares outstanding also fell by 40% or more). Other failures get one retry. Every outcome goes to `state/health.json`.
* **Missing files are never sales.** A fund with no new file simply has no trades that day. Files more than 10
  trading days apart are not compared at all.
* **Coverage.** Share of active funds (a file in the last 20 trading days) whose file for the date arrived. Shown on
  every page. Below 70% the weekly list is withheld and last week's holdings carry over.
* **Trading calendar.** NYSE holidays 2025 to 2028 (`ics/cal.py`).
* **Snapshots** are kept forever (`state/snap/`). Each file records when it was fetched, which is what makes
  point-in-time rebuilding possible. Older snapshots without a fetch time are assumed read at 11:00 UTC the next
  trading day.

## 5. Discretionary trade detection (`ics/data.py`)

For each fund and each pair of consecutive files:

1. **Fund flow factor g.** How much the whole fund grew or shrank from investor money: the weighted median of its holdings'
   share changes, each counted by its weight in the fund. Of all possible values it explains the file with the least trading.
   The ETF's own shares outstanding are recorded but not used: many issuers post them a day late.
2. **Splits.** If the price per share changed by a factor outside 0.7 to 1.4 and matches a standard split ratio
   within 6%, and the share count moved with it, the previous share count is adjusted.
3. **Discretionary shares** = today's shares − g × yesterday's split-adjusted shares.
4. **Noise.** Ignored if within 0.2% of the expected count (minimum 2 shares) or under 0.5 basis points of fund assets.
5. **Dollars** = discretionary shares × today's price. **Weight added** = dollars ÷ fund net assets: the change in
   the stock's weight in the ETF with price moves and investor money taken out.
6. **New position / exit** only if the position is at least 0.10% of the fund; smaller ones count as adds or trims.
7. **Corporate actions.** Exits by at least 3 funds and 80% of holders on one day (or 2 funds and 60% for names no
   longer listed) are takeovers or delistings. An exit paired with a new position in the same funds on the same day
   is a ticker change or merger. Both are set to zero.
8. **Confidence per fund-day:** 1.0 when at least half of the fund moved exactly with g, otherwise 0.6, or 0.25 with fewer
   than 5 holdings; times 0.8 for a 2 to 3 day gap and 0.6 for longer gaps.

**Why not plain weight changes.** Over the 5 days to Dec 18, 2026, 74% of weight changes had no trade behind them (the price moved)
and 5% went the opposite way to what the ETF did. Example: AVUQ sold Nvidia worth 1.0% of the fund while its weight rose from
7.0% to 7.5%.

Everything on the dashboard is an **estimate** of discretionary trading from public holdings, not a confirmed trade.

## 6. Every ETF counts the same

Every ETF is its own contributor and counts once. Who manages it, how large it is and how well it has done
play no part. Consequence to keep in mind: companies with many tracked ETFs (JPMorgan 26, BlackRock 17, Capital Group 13,
Dimensional 13) contribute more, and sibling ETFs often trade alike.

## 7. The earlier score, most bought (`ics/score.py`)

**Replaced on Dec 22, 2026 by Consensus (section 7d), which is now the Stock Rankings, the top 10 and the tracked strategy.**
This count is still calculated and saved (`mb` in `rankings.json`, strategy MB in weekly files) but not shown.

**Score = the number of ETFs that bought the stock minus the number that sold it.** Every ETF counts once.

* An ETF bought (or sold) if the trades it chose to make over the period (section 5) add up to at least 0.001% of its assets.
  Price moves and investor money are not trades.
* Stocks are ranked by this number; ties go to the one with more net dollars bought.

Trade-off: a small purchase counts as much as a large one. Weight, trade size, persistence and similar measures are still
calculated for reference but not shown and not counted.

## 7b. Value Score VS-3.0 (`ics/value.py`, settings in `pipeline/value_config.json`, data from `pipeline/fundamentals.py`)

A good business at a good price, with a smaller nudge from the share price. Independent of ETF buying; it does not change
the Stock Rankings order or the tracked strategy.

| Part | Weight | Measure | Banks, insurers and other financials |
|---|---|---|---|
| Price vs. cash profits | 31.5% | Free cash flow yield | Earnings yield |
| Business quality | 24.5% | Return on invested capital | Return on equity |
| Debt safety | 14% | Net debt / EBITDA | Equity as a share of assets |
| Room to recover | 15% | Drop from the 52-week high and distance above the low (geometric mean) | same |
| Price trend | 15% | 5-day and 1-month change, 20/50-day averages, higher lows, strength vs SPY | same |

* The first three are the owner's three-metric formula (45 / 35 / 20) scaled to 70%; the last two are the price part, 30%.
* The three business measures are scored half by rank among industry peers (at least 8, else sector, else all) and half on a
  fixed scale. A negative reading gets no credit for beating its peers.
* Yield and return measures blend the last 12 months (half) with the average of up to 3 fiscal years (half).
* Free cash flow is limited to EBITDA, so customer deposits and share-based pay do not count as cash earned.
* Rent commitments are not counted as debt. Debt is measured net of cash and short-term investments.
* Foreign reports are converted to dollars at the current rate. Preferred shares are not scored.
* Missing data is never filled in: the rest is re-weighted, and a stock with no yield reading gets no score.

**Data.** One main source for every stock, so companies are compared like for like: Yahoo Finance for prices (the full history
is replaced every run, so splits are always handled), market value (every run) and statements (every 3 days). Nasdaq is
asked for any company Yahoo does not have, and the last good copy is kept if neither answers. The 12-month figure Yahoo
publishes is used first, then four quarters in a row, then the latest fiscal year.

**Check (Dec 21, 2026).** Against Nasdaq's saved statements for the same quarters (about 3,000 company-quarters), operating
cash flow matched within 2% for 98.6%, net income 97.0% and equity 99.3%. Capital spending, debt and cash differ more often
because the two define them differently (for example Nasdaq counts property purchases by REITs as routine spending). The SEC's own
data service refused automated requests from this tracker, so filings were not used as a third check.

**Validation.** The weights are a judgement. A rough test on 2024 to 2026 prices could not tell about 20 candidate blends apart.
Daily scores are saved to `state/value_scores/D.json` so they can be checked later.

Labels: 85+ Exceptional, 70+ Strong, 55+ Moderate, 40+ Limited, under 40 Poor.

## 7d. Consensus ranking CR-4.0 (`src/lib/consensusRanking.ts`, fed by `ics/consensus.py`)

How broadly do the ETFs agree on a stock? One engine ranks both the page (in the browser) and the locked Tuesday list (with
node), so they cannot disagree. `ics/consensus.py` writes its input, `data/ics/signals.json`.

* **Trades** come from section 5: investor money (creations and redemptions), price moves, splits, mergers and rounding noise
  are already out. Only US-listed common stocks and ADRs count. ETFs with no file in 10 trading days are left out; one whose
  file is behind the holdings date is marked late in the stock detail.
* **Periods:** the last 5, 15, 30 and 60 trading days, rolling forward each day. An ETF's trades in a period are added up into
  one net trade.
* **Buyer or seller:** the net trade is at least 0.01% of the ETF, and moves the position by 5% or is worth 0.10% of the ETF.
* **Breadth = (buyers - sellers) / ETFs that traded it.** Coverage = ETFs that traded it, of those that hold it or traded it.
* **Vote:** between -1 and +1 for each ETF. Half is the direction, up to a quarter is size (full at 0.25% of the ETF), up to a
  quarter is how recent its last trade is (full on the latest day). A huge trade or a huge ETF therefore cannot dominate.
* **Score of one period = 50 + 50 x V / (|V| + 10)**, where V = the votes of all ETFs ADDED up (buying minus selling), from 0 to
  100: 50 = no lean, above = buying, below = selling. Every extra buying ETF raises the score and every selling ETF lowers it, so
  how many ETFs are buying is the main driver. Stocks nobody traded in a period get 50 for it.
* **Most in Favor score = 40% x 5D + 30% x 15D + 20% x 30D + 10% x 60D.** The periods overlap, so it tapers: a trade from the last
  5 days counts in all four (1.0), 6 to 15 days back 0.6, 16 to 30 days back 0.3, 31 to 60 days back 0.1, older not at all. Buying
  that keeps going builds the score up; buying that stops fades out. Until 60 days are saved, longer periods use what there is.
  Buyers, coverage, net weight and manager dollars use the last 5 days.
* **Every ETF's vote weighs the same.** The engine can weigh by the square root of assets (0.5x to 2x) but this is off: the
  owner chose one ETF, one vote.
* **Stock detail** (opened row) lists the ETFs on the side the score leans to: dollars traded over the
  shortest period in which the trades count, and the change in position from trading over 5, 15, 30 and 60 days (dim = too small to
  count). The first period without full history uses the days saved so far; later ones show NA. The other side is one line.
* **Clustered buyers** (calculated, no longer shown) marks stocks where 3 or more ETFs bought and 60% or more of them share one mandate or one company. It is a
  warning and does not change the score. Mandates are in `pipeline/mandates.json`, assigned from each fund's stated aim.
* **Manager dollars** (calculated; its column was removed on Dec 31, 2026) = the dollars the managers chose to put in or take out over the same 5 days, investor money removed.
  It replaced Raw cash flow, which left investor money in, on Dec 30, 2026 at the owner's request: the page shows managers' choices
  only. All 95 ETFs always count; there is no filter.
* **Net buyers** (column) = ETFs whose latest decision in the 60 days was to buy, minus those that sold. Each of those trades is
  in the score; the column counts them equally, the score counts recent and larger ones more.
* **The list is in score order and nothing else.** The top 10 is the ten highest scores: the order of the rows in
  `data/ics/rankings.json` and `today.rows` in `data/ics/summary.json` (`comp` = score). There are no entry or stay rules.
  Not in the score: the price change and the Value Score.
* **Tracked strategy (C):** buys that top 10. Lists locked through Dec 22, 2026 used the earlier score (section 7) and are
  never changed. At the owner's request the strategy moved to the Consensus top 10 later on Dec 22 at live prices
  (`rebalance.py --switch`, saved in `state/switch/`), on top of that morning's 9:00 AM trade: both trades and the price moves
  between them count. A list is locked on the morning of the buy day, never earlier.

The weights and cut-offs are judgements, not fitted to returns.

## 7a. 1-day price change (`api/quotes.js`, `pipeline/quotes.py`)

Shown in Stock Rankings for convenience only; it never affects a score, the ranking or the tracked strategy. It is the
change from the previous close in regular trading, from Yahoo Finance's public quote feed. The public site reads it live
(refreshed each minute). Each daily update also saves the prices to `data/ics/quotes.json`, which is shown, with its
time, wherever the live feed is not available (such as the Claude artifact copy).

## 7c. Sector Rotation (`ics/build.py`)

Uses only the ETFs that vote in this tracker (95 today), no outside sector data. For each sector and day, net buying is
the sum of the estimated discretionary trades from section 5 (investor money moving in or out of the ETFs is removed).
The chart adds up each day's net buying as a share of what the ETFs held in that sector at that day's close, so a newly
added ETF does not distort the line. Periods longer than the history collected (from Nov 30, 2026) are not offered.
Until Dec 17, 2026 this page showed investor flows into the 11 Select Sector SPDR ETFs instead.

## 8. ETF track record (`ics/quality.py`)

**For reference only since ICS-3.0: it does not change any ETF's vote.** Calculated per ETF.

`Q = 0.30 × H + 0.20 × C + 0.50 × P`, each between −1 and +1.

* **H, history:** annualized excess return of the ETF over the S&P 500 (SPY, the only benchmark for every ETF since
  Dec 22, 2026) over up to 10 years, `tanh(excess ÷ 3%)`, shrunk by years ÷ (years + 2).
* **C, consistency:** share of rolling 63-day periods that beat the benchmark, scaled to −1..+1 and shrunk the same way.
* **P, predictive success:** each meaningful buy (at least 0.02% of the ETF's assets, repeat buys within 20 trading
  days merged into one episode) is measured from the next trading day's close over 5, 20, 30, 60 and 90 days
  against SPY and a sector ETF. P uses the 20-day result: `tanh(t-stat × n ÷ (n + 50) ÷ 2)`. Only periods that have
  fully finished are used, so nothing looks ahead.

## 9. Active Conviction 10 (`ics/portfolio.py`, `ics/build.py`)

**Eligibility** (all required): US-listed common stock or ADR; market cap at least $2B; at least 3 ETFs
buying over 5 trading days; positive net discretionary buying; data confidence not Low; average daily dollar volume
at least $20M (noted as unverified until the volume history exists).

**Rules:** the 10 highest scores, 10% each, at most 3 per sector (30%), benchmark SPY. If fewer than 10
qualify, the rest is cash. Rules are never relaxed to fill the list.

* **Strict:** always the current top 10.
* **Buffered:** last week's holdings stay while they remain in the eligible top 20, the score is not negative.

**From ICS-1.3 the tracked strategy does not use the rules above.** It buys the plain top 10 of the Stock Rankings
(the 10 highest scores, ties broken by 5-day net buying), 10% each, with no eligibility rules, no sector cap
and no minimum coverage. The eligibility rules now only drive the "Portfolio rules" column and the "Eligible only"
filter in Stock Rankings. The dashboard has no separate list tab; the top 10 is the first ten rows of Stock Rankings
(also saved daily in `state/daily/D.json`).
A small "In" or "Out" beside a ticker marks stocks that joined or dropped out of that top 10 since the previous trading day
(`today.rows[].new`, `today.out` and `today.prev` in `data/ics/summary.json`).

**Weekly strategy list.** The owner buys on Tuesdays. The list for buy day R (Tuesday, or the next trading day if
Tuesday is a holiday) uses only holdings files fetched before 9:00 AM Central on R, with signal date = the
trading day before R (normally Monday). It is written once to `state/weekly/R.json` by the Tuesday morning run and
never rewritten. Weeks created after their cutoff are marked
`reconstructed: true` ("Rebuilt, not live") and do not count as live results.

## 10. Strategy performance (`ics/perf.py`)

Two lines only: the top 10 by score against the S&P 500 (SPY), each
starting with $10,000.

* The strategy rebalances once a week, on Tuesday at 9:00 AM Central, to that Tuesday's locked list. A scheduled task
  takes one snapshot of live prices (Yahoo Finance, Nasdaq as the backup) at 9:00 AM for every stock bought or sold and SPY
  (`pipeline/rebalance.py`, saved once to `state/fills/R.json`). If a price is missing, the close of R is used.
* Each day is then valued at the close. 0.10% cost per side on turnover; cash earns nothing; price returns only.
* Tracking starts with the first live list (Dec 15, 2026). Lists made after their buy time are never counted.
* Ratios such as annualized return and Sharpe appear only after 60 trading days.
* **Week by week** (`weekly` in `performance.json`, opened from each row on the page). A week runs from one Tuesday 9:00 AM buy
  to the next, normally 5 trading days; the latest one runs to the last close. The strategy and SPY are valued just before
  each trade, so a week carries its own trading costs and the weeks compound to the total return. "Weeks beat / lagged"
  counts these same weeks. Each stock's result is its price when its list was replaced (or the last close) over its buy price.
  A week in which the list was changed (Dec 17 and Dec 22, 2026) shows both lists.

The other test strategies from ICS-1.0 (old Favor Top 10, single-component and buffered versions) are no longer shown.
Their picks are still saved inside each weekly file.

## 11. Outputs

| File | Contents |
|---|---|
| `data/ics/summary.json` | Locked weekly list, next week's preview |
| `data/ics/rankings.json` | All scored stocks, in ranking order |
| `data/ics/signals.json` | Every ETF's trades and position sizes: the ranking engine's input |
| `data/ics/etfs.json` | ETF Leaderboard: records and results after each ETF's trades |
| `data/ics/sectors.json` | Sector rotation |
| `data/ics/performance.json` | Active Conviction 10 vs SPY values and stats |
| `data/ics/universe.json` | Fund status, coverage, run log |
| `data/agg.json` | Original Favor Score output (unchanged, used by other tools) |
| `state/scores/D.json` | Daily score history |
| `state/weekly/R.json` | Immutable weekly (Tuesday) lists |
| `state/daily/D.json` | Each day's top 10 |
| `state/switch/R.json` | A second change of list later on a buy day, only at the owner's request |
| `state/fills/R.json` | 9:00 AM Tuesday trade prices |

## 12. Known limitations

* History starts Nov 27, 2026. 20, 30 and 60 day windows, manager quality and every performance number need weeks to
  months before they mean anything.
* Investor inflows are estimated from the holdings themselves. If an ETF changes most of its portfolio on the same day, that
  estimate, and its trades for the day, are less certain.
* Trading volume history starts Dec 8, 2026, so the $20M liquidity rule is noted but cannot exclude anything for the
  first few weeks.
* Funds post holdings after trades settle into their books; some trades show up a day late.
* Price returns only. No dividends for stocks or SPY.
* Weights and thresholds come from the specification and reasoning, not from fitting past returns. They should only
  change after enough out-of-sample weeks, and any change gets a new method version.

## 13. Running it

```
python3 pipeline/run_daily.py             # fetch, fund history (weekly), legacy build, ICS build, tests
python3 pipeline/run_daily.py --no-fetch  # rebuild from saved files only
python3 -m unittest discover -s tests     # tests only
```

## 14. Version history

* **CR-4.0, broad buying is the score (Dec 30, 2026).** At the owner's request the score adds the ETFs' votes up instead of
  averaging them (section 7d), and the list is in plain score order. On the 15 signal days from Dec 8 to 29, names kept in the top
  10 from one day to the next averaged 7.9 of 10 over the last 8 days (6.8 under CR-2.0) and net buying ETFs per pick 6.5 (5.5).
  First used for the Jan 5, 2027 list; locked lists and fills are unchanged.
* **CR-3.0 (Dec 30, 2026, a few hours, never used for a locked list).** Kept the averaged score with n / (n + 15) and added two
  rules on top: at least 5 net buyers to enter the top 10, and stay until below #20. Dropped because the list was not in score order.
* **One table (Dec 24, 2026).** Biggest Conviction Adds and Fresh Initiations were removed at the owner's request.
* **ICS-8.2, scores from 0 to 100 (Dec 24, 2026).** At the owner's request 50 is the midpoint instead of 0. Only the scale changed;
  a few near-ties swapped places because scores now keep two decimals.
* **ICS-8.1, tapered score (Dec 24, 2026).** At the owner's request Most in Favor blends 5, 15, 30 and 60 days (40/30/20/10) instead
  of using 5 days only (section 7d). First used for the Dec 29, 2026 list.
* **ICS-8.0, consensus ranking with shrinkage (Dec 22, 2026).** At the owner's request: breadth among the ETFs that traded,
  a confidence factor, votes capped at 1, clustered-buyer flags, three views, over a rolling 5-day period
  (section 7d). Replaces the 40/30/20/10 blend, which was never used for a locked list. `detail.json` became `signals.json`.
  Data is pulled three times a day, every day.
* **ICS-7.1, one score blended from four periods (Dec 22, 2026).** At the owner's request Stock Rankings shows 1, 5, 15 and 30
  days side by side instead of a period selector, and the score weighs shorter periods more (section 7d), as the score did
  before ICS-4.0. It replaces the 15-day score with a half-life, which was never used for a locked list.
* **ICS-7.0, Consensus is the only list (Dec 22, 2026).** At the owner's request the top 10, the Tuesday buy list and
  everything that reads them (`today.rows`, the order of `rankings.json`) use the Consensus score, first for the
  Dec 29, 2026 list. The separate Consensus 10 test line was dropped because it would be the same list.
* **Stale BlackRock files fixed (Dec 22, 2026).** The iShares site's cache kept serving an older day's holdings file after the
  new one was posted, so up to 15 ETFs looked a day late. Each request now carries a fresh query (`f_ishares`).
* **One benchmark (Dec 22, 2026).** At the owner's request every ETF is compared with the S&P 500 (SPY); the style
  benchmarks (IWF, IWD, IWM, EFA and others) were removed.
* **CA-1.1, every ETF votes in Consensus (Dec 22, 2026).** At the owner's request quant and factor ETFs vote too, so the
  score is measured across all 95 tracked ETFs instead of the 44 discretionary ones. Stock Rankings now shows only Consensus.
* **CA-1.0, Consensus Accumulation added beside the score (Dec 22, 2026).** At the owner's request a second, separate
  ranking of what most discretionary managers hold and keep adding to, recent trades counting more, tested side by side
  as the Consensus 10 (section 7d). The main score and strategy C are unchanged.
* **ICS-6.0, ETFs bought minus ETFs sold (Dec 21, 2026).** At the owner's request the score is now the plain count, with a period
  selector on the page (section 7). The weight-based scores tried earlier that evening (ICS-4.0 and 5.0) were dropped.
* **ICS-5.0, measured against each ETF's own holdings (Dec 21, 2026).** At the owner's request the 0.25% limit was removed and each
  ETF's change is divided by a full-size holding in that ETF (section 7).
* **ICS-4.0, the score is weight added (Dec 21, 2026).** At the owner's request the 0 to 100 score built from votes and trade size
  was replaced by one plain number, the weight ETFs chose to add. The 30-day part was dropped.
* **Trade capture fixed (Dec 21, 2026).** (1) Inflows are now measured from each ETF's own holdings, not its shares outstanding,
  which were a day late on 74 of 1,231 ETF-days and created false trades, such as ENHV appearing to buy 213 of 305 stocks on
  Dec 15. About 1,400 of 8,250 recorded trades disappeared. (2) A one-day price jump of about 50% is no longer mistaken for a
  reverse split. Lists already locked and daily scores already saved are unchanged. The first list locked under both is
  Dec 22, 2026.
* **ICS-3.1, dollars removed (Dec 21, 2026).** The net dollars part (25%) was dropped at the owner's request because it gave
  large ETFs more say: the 10 largest supplied 55% of it, and in 274 of 344 stocks traded by 3 or more ETFs one ETF was over
  half of it. The other two parts keep their 2 to 1 balance. On the 11 days before the change, 7 to 10 of the top 10 names
  were the same either way.
* **ICS-3.0, one vote per ETF (Dec 21, 2026).** At the owner's request ETFs are no longer grouped into teams and no ETF is
  weighted by its record. The Manager Leaderboard became the ETF Leaderboard. Two scales were widened to fit (section 7).
  Weekly lists already locked are unchanged; no list was locked under ICS-3.0 to 5.0.
* **Complete Value Score data (Dec 21, 2026).** Prices, market values and statements now come from Yahoo Finance for every
  ranked stock, with Nasdaq as the backup (section 7b). Scored stocks went from 779 of 1,061 to all but three.
* **Value Score VS-3.0 (Dec 21, 2026).** 70% free cash flow yield, return on invested capital and debt; 30% price.
* **Prices now come from Yahoo Finance (Dec 21, 2026).** Nasdaq's feed stopped answering after Dec 16. Benchmarks, daily
  stock closes and the Tuesday 9:00 AM buy prices now use Yahoo Finance, with Nasdaq as the backup. Before the switch the
  two agreed within about 0.01% on all 25 benchmarks. Closes for Dec 15, 17 and 18, which were never saved, were filled in.
  Prices and lists already recorded are unchanged. 
* **Manager Leaderboard columns (Dec 17, 2026).** Shows ETFs, trades tracked, 1-year return vs benchmark (price only) and
  YTD performance: the plain average of the team's counted ETFs, at market prices with dividends included, updated every run
  (`state/fundytd.json`). ETFs too new for a number are left out of that average. Fund price history now comes from Yahoo
  Finance, with Nasdaq as the fallback. Manager quality is still calculated.
* **TGLR added (Dec 17, 2026).** Wedbush Laffer Tengler New Era Value ETF, its own team. No earlier daily files are
  available, so its history starts with the Dec 16 file and its first trades appear with the next one.
* **Dimensional added (Dec 17, 2026).** 13 U.S. equity ETFs (DFAC, DCOR, DFVX, DXUV, DFUV, DFLV, DUHP, DFAT, DFSV, DFAS,
  DUSG, DFMC, DFSU), grouped as one factor team, with files loaded back to Nov 30 (marked `backfilled`, with their true
  fetch time, so they can never enter a list locked earlier). Daily scores already saved and lists already locked,
  including the Dec 17 one-off, are unchanged. Their files name some stocks inconsistently (LIN, LIN U; J, 2138301D), so
  stocks are matched by ISIN across all 13 files. The files carry no ETF shares outstanding, so inflows are removed with
  the median method.
* **One-off rebalance (Dec 17, 2026).** At the owner's request the tracked strategy made one extra switch on a Thursday,
  to that morning's top 10 at 9:35 AM Central prices (`rebalance.py --one-off`, prices from Yahoo Finance in one batch).
  It is saved like any other list (`state/weekly/2026-12-17.json`, marked `one_off`), pays normal trading costs, and does
  not count as a separate week in "weeks beat / lagged". The Tuesday schedule continues unchanged from Dec 22, 2026.
* **Diversified funds only (Dec 16, 2026).** 19 single-theme ETFs no longer count in the rankings, manager results,
  sector table or tracked strategy (section 3). Scoring formulas are unchanged. Weekly lists locked before this change
  are unchanged; the first list locked under it is Dec 22, 2026. The legacy Favor Score keeps its original funds.
* **Alger added (Dec 16, 2026).** ATFV, CNEQ, FRTY and ALAI, as one team. Alger has posted full daily holdings since
  these funds became transparent; the file is dated with the market close it describes (checked against other issuers'
  prices for Dec 15, 2026). Their first trades appear once a second daily file is saved. Restricted Anthropic shares are
  counted with ANT, so the end of a restriction is not read as a purchase. Private companies in these funds are kept in
  fund assets but are not scored. On Dec 16 the files were posted about 9:45 AM Central, which is after the Tuesday
  lock, so Alger's Monday changes may miss that week's list. Saved weekly lists are unchanged.
* **Sector ETF flows (Dec 14, 2026).** The Sector Rotation chart now shows year-to-date flows into the 11 Select
  Sector SPDR ETFs (section 7c), with 1, 5 and 30 day flows in the table beside the tracked managers' net buying.
* **Value Score VS-2.0 (Dec 14, 2026).** Rebuilt as five categories (undervaluation, bottom proximity, recovery
  momentum, financial quality, earnings recovery) with data coverage, a distress cap and a full breakdown (section 7b).
* **Value Score on fixed scales (Dec 14, 2026).** Each part now uses only the stock's own numbers on a fixed scale
  (P/E 10x to 40x, position in its own 52-week range, its own 1-month move) instead of ranking against other stocks.
* **Value Score (Dec 14, 2026).** New Value column in Stock Rankings (section 7b). Display only; the Conviction Score
  and the strategy are unchanged.
* **ICS-2.0 (Dec 14, 2026).** The score was simplified at the owner's request to three parts: managers buying minus
  selling (50%), trade size against each team's assets (25%) and net dollars against the company's market value
  (25%). Persistence, existing conviction and entries / exits no longer count. One team's contribution to size and
  dollars is capped so a single buyer cannot top the list. The composite (80% 5-day, 20% 30-day), team grouping, trade
  detection and the Tuesday process are unchanged. Weekly lists locked before this change are unchanged; the first
  list locked under ICS-2.0 is Dec 15, 2026.
* **Dec 11, 2026.** The daily update now runs several times a day (morning, midday, late afternoon Central) because
  BlackRock and Capital Group post their files later than the other managers. All 96 ETFs stay in the tracker. The
  header shows the last update time.
* **ICS-1.4 (Dec 11, 2026).** The 10-day window was removed everywhere. The composite is now 80% 5-day + 20% 30-day
  (was 50% 5-day, 30% 10-day, 20% 30-day). Team counts, firms buying, ETFs buying or selling, net bought, pattern,
  the team breakdown, eligibility and the tie-break all use 5 trading days. Persistence looks back at least 5 days
  (was 10). Manager results no longer show a 10-day horizon. The Confidence, Portfolio rules and Trend columns were
  removed from Stock Rankings. Weekly lists locked before this change are unchanged.
* **ICS-1.3 (Dec 10, 2026).** The Active Conviction 10 tab was removed. The tracked strategy now buys whatever the
  top 10 of the Stock Rankings is on Tuesday morning, with no eligibility rules, sector cap or coverage minimum.
  Weekly lists locked before this change are unchanged.
* **ICS-1.2 (Dec 8, 2026).** The Active Conviction 10 tab shows a list that updates daily. The strategy buys the
  Tuesday list at 9:00 AM Central prices. Performance shows only the Active Conviction 10 against SPY, from the
  first live week.
* **ICS-1.1 (Dec 8, 2026).** Buy day moved from Monday to Tuesday (signal = Monday's holdings). The two Monday lists
  made earlier that day during setup were never live and were replaced. Daily preview of next week's list removed.
* **ICS-1.0 (Dec 8, 2026).** First version: 96 ETFs, 31 teams, shares-outstanding inflow adjustment, validation,
  corporate actions, team consensus, ICS and composite, Manager Quality, Active Conviction 10 (strict and buffered),
  strategy engine with signal check, six-view dashboard. Favor Score kept as Strategy A.
