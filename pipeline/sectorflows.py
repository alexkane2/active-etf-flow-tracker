"""Daily sector ETF flows from State Street's published history for the 11 Select Sector SPDR ETFs.

For each fund State Street posts every trading day's NAV, shares outstanding and net assets
(navhist-us-en-<ticker>.xlsx). A day's flow = change in shares outstanding x that day's NAV: money investors put into
(or took out of) the fund, separate from price moves. Saved to state/sector_flows.json as
{ticker: {date: [nav, shares outstanding, net assets]}}. Errors never stop the daily update.
"""
import datetime
import io
import json

import openpyxl

import pipeline as P

ETFS = {"XLK": "Information Technology", "XLV": "Health Care", "XLF": "Financials", "XLI": "Industrials",
        "XLC": "Communication Services", "XLY": "Consumer Discretionary", "XLE": "Energy", "XLP": "Consumer Staples",
        "XLB": "Materials", "XLU": "Utilities", "XLRE": "Real Estate"}
URL = "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/navhist-us-en-%s.xlsx"
KEEP_DAYS = 800


def _one(t):
    wb = openpyxl.load_workbook(io.BytesIO(P.get(URL % t.lower())), read_only=True)
    out = {}
    for r in wb.active.iter_rows(values_only=True):
        if not r or not isinstance(r[0], str) or not isinstance(r[2], (int, float)):
            continue
        try:
            d = datetime.datetime.strptime(r[0].strip(), "%d-%b-%Y").date().isoformat()
        except ValueError:
            continue
        out[d] = [float(r[1]), float(r[2]), float(r[3] or 0)]
    if len(out) < 20:
        raise ValueError("too few rows")
    return out


def update(D):
    cur = P.load(D + "/sector_flows.json", {})
    cut = (datetime.date.today() - datetime.timedelta(days=KEEP_DAYS)).isoformat()
    bad = []
    for t in ETFS:
        try:
            h = cur.get(t, {})
            h.update(_one(t))
            cur[t] = {d: v for d, v in sorted(h.items()) if d >= cut}
        except Exception as e:
            bad.append("%s: %s" % (t, str(e)[:50]))
    P.save(D + "/sector_flows.json", cur)
    last = max((max(h) for h in cur.values() if h), default=None)
    print("sector ETF flows: %d of %d funds, latest %s %s" % (len(ETFS) - len(bad), len(ETFS), last, bad or ""))
