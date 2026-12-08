"""US equity trading calendar (NYSE full-day closures)."""
import datetime as dt
from functools import lru_cache

HOLIDAYS = {
    # 2025
    "2025-01-01", "2025-01-09", "2025-01-20", "2025-02-17", "2025-04-18", "2025-05-26", "2025-06-19", "2025-07-04",
    "2025-09-01", "2025-11-27", "2025-12-25",
    # 2026
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07",
    "2026-11-26", "2026-12-25",
    # 2027
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06",
    "2027-11-25", "2027-12-24",
    # 2028
    "2028-01-17", "2028-02-21", "2028-04-14", "2028-05-29", "2028-06-19", "2028-07-04", "2028-09-04", "2028-11-23",
    "2028-12-25",
}


def _d(s):
    return dt.date.fromisoformat(s)


@lru_cache(maxsize=None)
def is_trading(s):
    d = _d(s)
    return d.weekday() < 5 and s not in HOLIDAYS


@lru_cache(maxsize=None)
def prev_td(s):
    d = _d(s) - dt.timedelta(days=1)
    while not is_trading(d.isoformat()):
        d -= dt.timedelta(days=1)
    return d.isoformat()


@lru_cache(maxsize=None)
def next_td(s):
    d = _d(s) + dt.timedelta(days=1)
    while not is_trading(d.isoformat()):
        d += dt.timedelta(days=1)
    return d.isoformat()


def on_or_before(s):
    return s if is_trading(s) else prev_td(s)


def back(end, n):
    """The n trading days ending on `end` (inclusive), oldest first."""
    out, d = [], on_or_before(end)
    while len(out) < n:
        out.append(d)
        d = prev_td(d)
    return out[::-1]


def add(s, n):
    d = on_or_before(s) if n >= 0 else s
    for _ in range(abs(n)):
        d = next_td(d) if n > 0 else prev_td(d)
    return d


def count_between(a, b):
    """Trading days in (a, b]."""
    if b <= a:
        return 0
    n, d = 0, a
    while d < b:
        d = next_td(d)
        if d <= b:
            n += 1
    return n


REBALANCE_WEEKDAY = 1          # Tuesday (Monday = 0); the owner buys on Tuesdays


def rebalance_day(s):
    """The buy day of the calendar week containing s: Tuesday, or the next trading day if Tuesday is a holiday."""
    d = _d(s)
    t = (d - dt.timedelta(days=d.weekday()) + dt.timedelta(days=REBALANCE_WEEKDAY)).isoformat()
    return t if is_trading(t) else next_td(t)


def rebalance_dates(first, last):
    """Buy day of each week from the week of `first` through `last`."""
    out, d = [], rebalance_day(first)
    while d <= last:
        out.append(d)
        d = rebalance_day((_d(d) + dt.timedelta(days=7 - _d(d).weekday())).isoformat())
    return out
