# The Active Fund Manager's Tool

Formerly the Active ETF Flow Tracker (the repository, site address and scheduled tasks keep that name).

Finds the stocks that the most active ETFs are choosing to buy, using the full
holdings files the funds post every night. Research tool only: it never places trades.

The main output is the **Stock Rankings** table. A tracked strategy buys its top 10 (equal weight, no extra rules)
as it stands each Tuesday morning, at 9:00 AM Central prices, and is compared with SPY.
Full method, formulas, sources and limitations: [METHODOLOGY.md](METHODOLOGY.md).

## Files

- `index.html`: the dashboard (Stock Rankings, ETF Leaderboard, Sector Rotation, Strategy
  Performance, ETF Universe). Reads `data/ics/`.
- `legacy.html` and `data/agg.json`: the original Favor Score view and data, kept unchanged.
- `pipeline/pipeline.py`: reads the holdings files and builds the Favor Score.
- `pipeline/ics/`: the conviction engine (trade detection, scores, ETF track records, weekly portfolio, performance).
- `src/lib/consensusRanking.ts`: the ranking engine. After editing it run `sh tools/build_engine.sh` (needs `tsc`), which
  updates `lib/` and the copy inside `index.html`. `pipeline/mandates.json` says what each ETF is built to buy.
- `pipeline/funds_config.json`, `pipeline/teams.json`: the funds tracked, and each one's company and style.
- `state/`: saved holdings snapshots, run health, daily scores and the locked weekly lists.
- `tests/`: automated checks.

## Daily update

```
python3 pipeline/run_daily.py
```

`python3 pipeline/rebalance.py` (Tuesdays, 9:00 AM Central) records the strategy's trade prices.

Fetches every fund's file, refreshes fund price history once a week, rebuilds everything and runs the tests. A failed
test stops the run so a broken build is never published. Vercel publishes the site on every push; only the pages and
`data/` are served.
