# Active ETF Flow Tracker

Shows which US-listed stocks active ETF managers are choosing to buy and sell, based on the full holdings files the funds post every night.

- `index.html`: the page. It reads `data/agg.json`.
- `data/agg.json`: the numbers the page shows. Rebuilt every morning.
- `pipeline/`: the daily update code and the list of funds tracked.
- `state/`: saved daily holdings, used to work out each day's trades.

## Daily update

```
python3 pipeline/pipeline.py fetch <data_dir>
python3 pipeline/pipeline.py build <data_dir>
```

`<data_dir>` holds `sec.json`, `funds.json`, `last_run.json` and `snap/` (the contents of `state/`). The build writes `<data_dir>/agg.json`, which is copied to `data/agg.json`.

Vercel publishes the site on every push. Only `index.html` and `data/` are served.
