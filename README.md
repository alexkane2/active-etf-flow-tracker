# Active ETF Flow Tracker

Finds the stocks that the most independent, successful active ETF managers are choosing to buy, using the full
holdings files the funds post every night. Research tool only: it never places trades.

The main output is the **Active Conviction 10**, a 10-stock equal-weight list that updates daily. A tracked strategy
buys the Tuesday list every week at 9:00 AM Central and is compared with SPY.
Full method, formulas, sources and limitations: [METHODOLOGY.md](METHODOLOGY.md).

## Files

- `index.html`: the dashboard (Active Conviction 10, Stock Rankings, Manager Leaderboard, Sector Rotation, Strategy
  Performance, ETF Universe). Reads `data/ics/`.
- `legacy.html` and `data/agg.json`: the original Favor Score view and data, kept unchanged.
- `pipeline/pipeline.py`: reads the holdings files and builds the Favor Score.
- `pipeline/ics/`: the conviction engine (trade detection, scores, manager quality, weekly portfolio, performance).
- `pipeline/funds_config.json`, `pipeline/teams.json`: the funds tracked and how they group into teams.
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
