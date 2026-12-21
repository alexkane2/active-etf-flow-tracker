# Methodology: Institutional Conviction Engine (ICS-2.0)

This is a research and recommendation tool. It never connects to a broker and never places trades. Every score here
is a hypothesis until the live track record on the Strategy Performance page says otherwise.

## 1. Audit of the earlier version (Favor Score)

| Area | Before | Now |
|---|---|---|
| Inflow adjustment | Median share change of kept holdings for every fund | Fund shares outstanding where the issuer publishes it, median as a checked fallback |
| Dates | Raw file date | Effective market-close date per issuer convention (ARK, Fundstrat, Thrivent and Gotham label files with the next morning's date) |
| Bad files | Used as-is | Stale, duplicate, truncated and missing files are detected and never read as sales |
| Corporate actions | Not handled | Splits, cash takeovers, ticker changes and mergers are detected and excluded |
| Counting | Each ETF counted separately | ETFs run by the same team are one vote |
| Score weights | Judgment only, no neutral guarantee | Documented formula, exactly 50 with no activity, separate confidence rating |
| Portfolio | Top 10 by score, no rules | Eligibility rules, sector cap, cash when short, locked weekly record |
| Testing | None | Point-in-time strategy simulation, walk-forward signal check, 19 automated tests |

The Favor Score and its history are kept unchanged (`pipeline/pipeline.py build`, `data/agg.json`, `legacy.html`) and
run every day as Strategy A.

## 2. Data sources

| Data | Source | Notes |
|---|---|---|
| Daily holdings | Each issuer's public holdings file (iShares CSV, JPMorgan XLSX, Capital Group, ARK CSV, Thrivent, Fundstrat, Baron CSV, Gotham CSV, Avantis page data, Alger CSV, Dimensional CSV, Wedbush page feed) | Read once per weekday night |
| ETF shares outstanding, NAV, net assets | iShares file header, JPMorgan product data, Baron price file, Avantis page data | Used for the inflow adjustment |
| Market cap, listing type, sector, name | Nasdaq stock screener | US-listed names only; the last saved values are kept when it is down |
| Daily close and volume of every US-listed stock | Yahoo Finance, Nasdaq as the backup | Fills any of the last 5 sessions that were missed (without volume) |
| Benchmarks and fund histories | Yahoo Finance, Nasdaq as the backup | SPY, QQQ, style and sector ETFs; up to 10 years per fund |

No private site connections, logins or paid feeds are used. No API keys are needed, so none are stored anywhere.

## 3. ETF universe

95 diversified ETFs, 27 independent teams, 12 companies vote in the rankings and the strategy
(`pipeline/funds_config.json`, `pipeline/teams.json`). Another 19 single-theme ETFs are saved but do not vote.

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

Each team is labelled discretionary, quant or factor. Quant and factor teams (BlackRock Systematic, JPMorgan Research
Enhanced Index and Disciplined, Fundstrat, Gotham, Avantis, Dimensional) are included but can be filtered out (Strategy E1 uses
discretionary teams only).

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

1. **Fund flow factor g.** With shares outstanding: `g = SO_today / SO_yesterday`. If the median holding moved in a
   tight band (interquartile range under 0.3%, at least 10 holdings) and disagrees with SO by more than 0.5%, the
   files are on different dates, so the median is used instead. Without SO: the median share ratio of holdings kept in
   both files (ratios outside 0.7 to 1.3 ignored).
2. **Splits.** If the price per share changed by a factor outside 0.7 to 1.4 and matches a standard split ratio
   within 6%, the previous share count is adjusted.
3. **Discretionary shares** = today's shares − g × yesterday's split-adjusted shares.
4. **Noise.** Ignored if within 0.2% of the expected count (minimum 2 shares) or under 0.5 basis points of fund assets.
5. **Dollars** = discretionary shares × today's price. **Size** = dollars ÷ fund net assets.
6. **New position / exit** only if the position is at least 0.10% of the fund; smaller ones count as adds or trims.
7. **Corporate actions.** Exits by at least 3 funds and 80% of holders on one day (or 2 funds and 60% for names no
   longer listed) are takeovers or delistings. An exit paired with a new position in the same funds on the same day
   is a ticker change or merger. Both are set to zero.
8. **Confidence per fund-day:** 1.0 with shares outstanding, 0.6 for a clean median, 0.35 for a noisy median, 0.25
   when there are too few holdings; times 0.8 for a 2 to 3 day gap and 0.6 for longer gaps.

Everything on the dashboard is an **estimate** of discretionary trading from public holdings, not a confirmed trade.

## 6. Teams and consensus

Hierarchy: company > investment team > strategy > ETF. Trades are summed per team first. A team counts as buying a
stock if its net discretionary dollars are at least 0.001% of the team's assets, selling if at most −0.001%.
Where shared management could not be fully verified, funds are grouped conservatively (marked "Assumed").

## 7. Institutional Conviction Score (`ics/score.py`)

Simplified in ICS-2.0. The score answers one question: which stocks are as many active ETF managers as possible
buying aggressively? For each stock and window of N trading days (1, 5, 20, 30, 60), with team quality weight q
(1.00 for all teams until they earn a track record):

| Part | Weight | Formula (each between −1 and +1) |
|---|---|---|
| Managers buying | 50% | tanh((Σq buying − Σq selling) ÷ 4). One net buyer gives 0.24, three 0.64, five 0.85 |
| Trade size | 25% | tanh(Σ q × team trade as a share of the team's assets, each capped at ±0.25% ÷ 0.5%) |
| Dollars | 25% | tanh(Σ q × team net dollars as a share of the company's market value, each capped at ±0.1% ÷ 0.2%) |

`ICS = clamp(50 + 50 × Σ weight × part, 0, 100)`. No activity gives exactly 50. Selling counts against a stock in
all three parts.

Because each team's contribution to trade size and dollars is capped, one team alone can supply at most about 0.46
of either part, so a single large buyer tops out near 67. Reaching the top of the list takes several teams.
Dollars are measured against the company's market value so the list is not simply the largest companies; a stock
with no known market value gets 0 for that part.

**Composite** = 80% × 5-day + 20% × 30-day. Windows longer than the history collected are marked incomplete.

The size scale (0.5%) comes from the distribution of team trade sizes (90th percentile 0.18%). The dollar scale
(0.2%) comes from the distribution of 5-day net buying against market value (median 0.005%, 90th percentile 0.07%,
99th percentile 0.38%, measured Dec 11, 2026). Neither has been tuned on returns.

Persistence, existing conviction and entries / exits (45% of the score before ICS-2.0) are still calculated and saved for reference, and the Pattern column still uses persistence, but
they no longer affect the score.

## 7b. Value Score VS-2.0 (`ics/value.py`, settings in `pipeline/value_config.json`, data from `pipeline/valuedata.py`)

Goal: find high-quality, undervalued companies at the earliest credible stage of a recovery, not simply the cheapest or
most beaten-down stocks. The score is independent of ETF buying, conviction and manager activity, and it does not change
the Stock Rankings order or the tracked strategy.

| Category | Weight | Metrics (sub-weights in the settings file) |
|---|---|---|
| Fundamental undervaluation | 30% | Forward P/E; forward P/E vs industry median; trailing P/E vs its own ~3-year median; free cash flow yield; EV/EBITDA vs industry median. Financials: price/book vs industry replaces FCF yield and EV/EBITDA. REITs: no own-history P/E (GAAP earnings understate REIT cash earnings). |
| Bottom proximity | 20% | Drop from the 52-week high and distance above the 52-week low, combined as a geometric mean so both are required: a real sell-off **and** still near the low. The sweet spot is 5% to 20% above the low; a stock sitting at its low scores less. |
| Recovery momentum | 20% | 5-day and 1-month change, price vs the 20- and 50-day averages, the 20-day average's slope over 5 days, higher lows (lowest close of the last 10 days vs the 20 before), and 1-month change vs SPY. Modest gains score best; falling stocks and very large rebounds score less. |
| Financial quality | 15% | Net margin, free cash flow margin, net debt/EBITDA, interest coverage, return on invested capital, operating margin vs industry. Financials: return on equity and profitable quarters. |
| Earnings recovery | 15% | Analyst EPS revisions over 4 weeks, change in our own record of the consensus over 90 days, expected EPS growth next fiscal year, actual revenue growth (last 4 quarters vs the prior 4), average earnings surprise, operating margin change vs a year earlier. |

Every metric maps its raw value to 0 to 100 along straight lines between fixed points listed in the settings file.
Industry medians use the Nasdaq industry when it has at least 8 scored peers, otherwise the sector, otherwise all
scored stocks. Losses, negative EBITDA and negative equity are real data and score 0, never neutral.

**Missing data.** A category is scored only from the metrics that have data; the share of weight with data is its
coverage, and the overall coverage is the weighted average. Below 50% overall coverage the stock gets no score
("Insufficient data"); below 75% it is marked partial (*). Nothing is filled in with a neutral value.

**Guards.** Financial quality under 30 caps the final score at 54 (Limited Value); under 45 caps it at 69. A stock with
no financial statements (mostly foreign ADRs and recent listings) is capped at 69, since its health cannot be checked.
A stock with partial data (under 75% coverage) is capped at 84, so it cannot be rated Exceptional.

Labels: 85 to 100 Exceptional Value, 70 to 84 Strong Value, 55 to 69 Moderate Value, 40 to 54 Limited Value, under 40
Poor Value. Each row in Stock Rankings opens a breakdown of the five categories and every metric with its reading.

**Data** (closes as in section 2, the rest from Nasdaq's public quote pages; refreshed within a time limit each run):

| Data | Refresh | Used for |
|---|---|---|
| Daily closes, about 300 trading days (split-adjusted, not dividend-adjusted) | daily | 52-week range, momentum |
| SPY closes | daily | relative strength |
| Last 4 quarters and last 4 fiscal years of income statement, balance sheet and cash flow | weekly | FCF, EV/EBITDA, margins, leverage, coverage, ROIC, ROE, margin trend |
| Consensus EPS by quarter and fiscal year, 4-week revision counts, last 4 earnings surprises | weekly | forward P/E, revisions, growth, surprises |
| Reported quarterly EPS and revenue for about 3 fiscal years, quarter-end closes | every 2 weeks | own P/E history, revenue growth |

**Not available, so not calculated:** a five-year valuation history (SEC EDGAR has it but requires a contact email in
every request; the own-history P/E uses about 3 years instead), forward revenue estimates (actual revenue growth is
used and labelled as such), EPS revisions over 90 days until our own weekly record of the consensus reaches 90 days
(from Dec 14, 2026; it counts as missing data until then), and REIT FFO history.

**Validation.** Weights and thresholds are hypotheses. Each day's scores are saved to `state/value_scores/D.json` so
they can be checked against 30, 90, 180 and 365 day forward returns once enough history exists; they should change
only after that evidence, with a new version number.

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

## 8. Manager Quality (`ics/quality.py`)

`Q = 0.30 × H + 0.20 × C + 0.50 × P`, each between −1 and +1.

* **H, history:** asset-weighted annualized excess return of the team's funds over a style benchmark (SPY, IWF, IWD,
  IWM, EFA, EEM, ACWI or a sector ETF) over up to 10 years, `tanh(excess ÷ 3%)`, shrunk by years ÷ (years + 2).
* **C, consistency:** share of rolling 63-day periods that beat the benchmark, scaled to −1..+1 and shrunk the same way.
* **P, predictive success:** each meaningful team buy (at least 0.02% of team assets, repeat buys within 20 trading
  days merged into one episode) is measured from the next trading day's close over 5, 20, 30, 60 and 90 days
  against SPY and a sector ETF. P uses the 20-day result: `tanh(t-stat × n ÷ (n + 50) ÷ 2)`. Only periods that have
  fully finished are used, so nothing looks ahead.

Multiplier: Exceptional (Q ≥ 0.5) 1.5x, Above average (≥ 0.2) 1.25x, Average 1.0x, Below average (< −0.2) 0.75x, Poor
(< −0.5) 0.5x. **Every team stays at 1.00x until it has 20 completed buy observations.**

## 9. Active Conviction 10 (`ics/portfolio.py`, `ics/build.py`)

**Eligibility** (all required): US-listed common stock or ADR; market cap at least $2B; at least 3 independent teams
buying over 5 trading days; positive net discretionary buying; data confidence not Low; average daily dollar volume
at least $20M (noted as unverified until the volume history exists).

**Rules:** the 10 highest composite scores, 10% each, at most 3 per sector (30%), benchmark SPY. If fewer than 10
qualify, the rest is cash. Rules are never relaxed to fill the list.

* **Strict:** always the current top 10.
* **Buffered:** last week's holdings stay while they remain in the eligible top 20, the composite stays at 50 or more
  and the 5-day score stays at 40 or more.

**From ICS-1.3 the tracked strategy does not use the rules above.** It buys the plain top 10 of the Stock Rankings
(the 10 highest composite scores, ties broken by 5-day net buying), 10% each, with no eligibility rules, no sector cap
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

Two lines only: the top 10 by score (manager-quality weighted) against the S&P 500 (SPY), each
starting with $10,000.

* The strategy rebalances once a week, on Tuesday at 9:00 AM Central, to that Tuesday's locked list. A scheduled task
  takes one snapshot of live prices (Yahoo Finance, Nasdaq as the backup) at 9:00 AM for every stock bought or sold and SPY
  (`pipeline/rebalance.py`, saved once to `state/fills/R.json`). If a price is missing, the close of R is used.
* Each day is then valued at the close. 0.10% cost per side on turnover; cash earns nothing; price returns only.
* Tracking starts with the first live list (Dec 15, 2026). Lists made after their buy time are never counted.
* Ratios such as annualized return and Sharpe appear only after 60 trading days.

The other test strategies from ICS-1.0 (old Favor Top 10, single-component and buffered versions) are no longer shown.
Their picks are still saved inside each weekly file.

## 11. Outputs

| File | Contents |
|---|---|
| `data/ics/summary.json` | Locked weekly list, next week's preview |
| `data/ics/rankings.json`, `detail.json` | All scored stocks, team breakdown |
| `data/ics/managers.json` | Team quality, forward results, fund records |
| `data/ics/sectors.json` | Sector rotation |
| `data/ics/performance.json` | Active Conviction 10 vs SPY values and stats |
| `data/ics/universe.json` | Fund status, coverage, run log |
| `data/agg.json` | Original Favor Score output (unchanged, used by other tools) |
| `state/scores/D.json` | Daily score history |
| `state/weekly/R.json` | Immutable weekly (Tuesday) lists |
| `state/daily/D.json` | Each day's top 10 |
| `state/fills/R.json` | 9:00 AM Tuesday trade prices |

## 12. Known limitations

* History starts Nov 27, 2026. 20, 30 and 60 day windows, manager quality and every performance number need weeks to
  months before they mean anything.
* Capital Group, ARK, Thrivent, Fundstrat, Gotham and Alger do not publish shares outstanding, so their inflow adjustment is
  estimated from the median.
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

* **Prices now come from Yahoo Finance (Dec 21, 2026).** Nasdaq's feed stopped answering after Dec 16. Benchmarks, daily
  stock closes and the Tuesday 9:00 AM buy prices now use Yahoo Finance, with Nasdaq as the backup. Before the switch the
  two agreed within about 0.01% on all 25 benchmarks. Closes for Dec 15, 17 and 18, which were never saved, were filled in.
  Prices and lists already recorded are unchanged. Company size, sectors and Value Score fundamentals still come from Nasdaq.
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
