#!/usr/bin/env python3
"""Active ETF buy/sell tracker pipeline.

  python3 pipeline.py fetch  <data_dir>   # pull today's holdings files, save snapshot(s)
  python3 pipeline.py build  <data_dir>   # diff snapshots -> <data_dir>/agg.json for the page

Snapshots: <data_dir>/snap/YYYY-MM-DD.json  {"date":..,"funds":{FUND:[[key,shares,mv],...]},"meta":{FUND:{...}}}
           Keyed by the date printed on the issuer's file. "meta" holds shares outstanding, NAV, total net assets,
           the fetch time and the file's date convention (see METHODOLOGY.md). Snapshots are kept forever.
Security master: <data_dir>/sec.json        {key:{t,n,s,i,c,m}}
Fund master: <data_dir>/funds.json          {FUND:{issuer,name}}
"""
import csv, io, json, os, re, sys, time, datetime, subprocess, warnings

warnings.simplefilter("ignore")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "funds_config.json")))
KEEP_DAYS = None           # keep every snapshot: history is needed for backtests and forward returns
LEGACY_DAYS = 45          # the legacy Favor build only needs the last 30 trading days

ISO2 = {"US": "United States", "JP": "Japan", "GB": "United Kingdom", "FR": "France", "DE": "Germany", "CH": "Switzerland",
        "NL": "Netherlands", "CA": "Canada", "TW": "Taiwan", "KR": "South Korea", "CN": "China", "HK": "Hong Kong",
        "IN": "India", "DK": "Denmark", "SE": "Sweden", "ES": "Spain", "IT": "Italy", "AU": "Australia", "BR": "Brazil",
        "MX": "Mexico", "IE": "Ireland", "SG": "Singapore", "NO": "Norway", "FI": "Finland", "BE": "Belgium", "IL": "Israel",
        "ZA": "South Africa", "ID": "Indonesia", "TH": "Thailand", "KY": "Cayman Islands", "BM": "Bermuda", "LU": "Luxembourg",
        "AT": "Austria", "PT": "Portugal", "PL": "Poland", "GR": "Greece", "SA": "Saudi Arabia", "AE": "United Arab Emirates",
        "PH": "Philippines", "MY": "Malaysia", "CL": "Chile", "PE": "Peru", "TR": "Turkey", "HU": "Hungary", "NZ": "New Zealand",
        "JE": "Jersey", "PA": "Panama", "KZ": "Kazakhstan", "VN": "Vietnam", "AR": "Argentina", "CO": "Colombia"}
CNORM = {"korea (south)": "South Korea", "korea": "South Korea", "republic of korea": "South Korea", "usa": "United States",
         "u.s.": "United States", "us": "United States", "uk": "United Kingdom", "great britain": "United Kingdom",
         "taiwan, province of china": "Taiwan", "korea, republic of": "South Korea", "taiwan (republic of china)": "Taiwan", "hong kong sar china": "Hong Kong", "russian federation": "Russia"}
NASDAQ_SECTOR = {"Technology": "Information Technology", "Health Care": "Health Care", "Finance": "Financials",
                 "Consumer Discretionary": "Consumer Discretionary", "Consumer Staples": "Consumer Staples",
                 "Industrials": "Industrials", "Energy": "Energy", "Utilities": "Utilities", "Real Estate": "Real Estate",
                 "Basic Materials": "Materials", "Telecommunications": "Communication Services", "Miscellaneous": "Other"}


def get(url, tries=3):
    for i in range(tries):
        r = subprocess.run(["curl", "-s", "-L", "-m", "60", "-A", UA, "-H", "Accept: */*", url], capture_output=True)
        if r.returncode == 0 and len(r.stdout) > 200:
            return r.stdout
        time.sleep(2 + 2 * i)
    raise RuntimeError("fetch failed: " + url[:90])


def num(x):
    if x is None:
        return 0.0
    if isinstance(x, (int, float)):
        return float(x)
    s = re.sub(r"[,$%\s]", "", str(x))
    if s in ("", "-", "--"):
        return 0.0
    neg = s.startswith("(") and s.endswith(")")
    try:
        v = float(s.strip("()"))
    except ValueError:
        return 0.0
    return -v if neg else v


def pdate(s):
    s = s.strip()
    for f in ("%m/%d/%Y", "%b %d, %Y", "%Y-%m-%d", "%d-%b-%Y", "%B %d, %Y"):
        try:
            return datetime.datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    raise ValueError("bad date " + s)


def country(c):
    c = (c or "").strip()
    return CNORM.get(c.lower(), c.title() if c.isupper() else c)


def mkkey(ticker, ctry):
    t = re.sub(r"^(\d+)\.0$", r"\1", str(ticker).strip().upper().split(" ")[0])   # 8308.0 -> 8308
    t = t.replace(".", "/") if ctry == "United States" else t
    return t if ctry in ("United States", "") else t + "|" + ctry


BAD_T = re.compile(r"^(|-|--|N/A|NONE|CASH|USD|XTSLA|MARGIN_.*|.*_USD)$")


def rows_xlsx(blob):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(blob), read_only=True)
    return [[list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets]


# ---- issuer adapters: each returns (asof, name, [dict(t,n,sh,mv,c,s,i)]) ----
def f_capital(f):
    blob = get("https://www.capitalgroup.com/api/investments/investment-service/v1/etfs/%s/download/daily-holdings?audience=advisor&redirect=true" % f["id"].lower())
    rows = rows_xlsx(blob)[-1]
    hi = next(i for i, r in enumerate(rows) if r and r[0] == "Security Name")
    head = " ".join(str(x) for x in rows[0] if x)
    asof = pdate(re.search(r"As Of (\S+)", head).group(1))
    name = re.search(r"- (.*?) As Of", head).group(1).strip() if " - " in head else f["id"]
    H = {h: j for j, h in enumerate(rows[hi])}
    out = []
    for r in rows[hi + 1:]:
        if not r or not r[0] or str(r[H["Asset Type"]]).strip() != "Equity":
            continue
        isin = str(r[H["ISIN"]] or "")
        out.append(dict(t=r[H["Ticker"]], n=str(r[0]).split(" COMMON STOCK")[0].split(" ADR")[0], sh=num(r[H["Shares or Principal Amount"]]),
                        mv=num(r[H["Market Value"]]), c=ISO2.get(isin[:2], ""), s="", i=""))
    return asof, name, out


def f_jpm(f):
    blob = get("https://am.jpmorgan.com/FundsMarketingHandler/excel?type=dailyETFHoldings&cusip=%s&country=us&role=adv&fundType=N_ETF&locale=en-US&isUnlistedOnshore=false" % f["cusip"])
    rows = rows_xlsx(blob)[0]
    hi = next(i for i, r in enumerate(rows) if r and r[0] == "Ticker")
    head = " ".join(str(x) for x in rows[hi - 2] if x)
    asof = pdate(re.search(r"As of Date:\s*(\S+)", head).group(1))
    name = re.search(r"Holdings (.*?) - ", head).group(1)
    H = {h: j for j, h in enumerate(rows[hi])}
    out = []
    for r in rows[hi + 1:]:
        if not r or not r[0]:
            continue
        typ = str(r[H["Security Type"]] or "").upper()
        if not any(k in typ for k in ("COMMON STOCK", "ADR", "REIT", "DEPOSITARY", "GDR", "PREFERRED STOCK")):
            continue
        out.append(dict(t=r[0], n=re.sub(r"\s+(COMMON( STOCK)?|ADR|REIT).*$", "", str(r[H["Security Description"]])), sh=num(r[H["Shares/Par"]]),
                        mv=num(r[H["Market Value (USD)"]]), c=country(r[H["Country"]]), s=str(r[H["Sector"]] or ""), i=str(r[H["Industry"]] or "")))
    try:                                           # shares outstanding, NAV and net assets (same data the fund page shows)
        pd_ = json.loads(get("https://am.jpmorgan.com/FundsMarketingHandler/product-data?cusip=%s&country=us&role=adv&language=en" % f["cusip"]))["fundData"]
        sc = pd_["shareClass"]
        if (sc.get("nav") or {}).get("navEffectiveDate") == asof and sc.get("sharesOutstanding"):
            f["_meta"] = {"so": float(sc["sharesOutstanding"]), "nav": (sc.get("nav") or {}).get("marketValueNavPrice"),
                          "tna": (pd_.get("aum") or {}).get("netAsset")}
    except Exception:
        pass
    return asof, name, out


def f_ishares(f):
    # the site's cache can keep serving an older day's file for hours after a new one is posted; a query it has not seen
    # before gets the current file
    url = "https://www.ishares.com%s/latest-holdings.csv?t=%d" % (f["path"], int(datetime.datetime.now().timestamp()))
    txt = get(url).decode("utf-8-sig", "replace")
    lines = txt.splitlines()
    name = lines[0].strip().strip('"')
    asof = pdate(next(csv.reader([lines[1]]))[1])
    for l in lines[:12]:
        if l.startswith("Shares Outstanding"):
            f["_meta"] = {"so": num(next(csv.reader([l]))[1])}
    hi = next(i for i, l in enumerate(lines) if l.startswith("Ticker,"))
    out = []
    for r in csv.DictReader(lines[hi:]):
        qty = r.get("Quantity") or r.get("Shares")          # BlackRock uses either column name
        if (r.get("Asset Class") or "") != "Equity" or not qty:
            continue
        out.append(dict(t=r["Ticker"], n=r["Name"].title(), sh=num(qty), mv=num(r["Market Value"]),
                        c=country(r.get("Location")), s=r.get("Sector") or "", i=""))
    return asof, name, out


def f_ark(f):
    txt = get("https://assets.ark-funds.com/fund-documents/funds-etf-csv/" + f["file"]).decode("utf-8-sig", "replace")
    out, asof = [], None
    for r in csv.DictReader(io.StringIO(txt)):
        if not r.get("ticker") or not r.get("shares") or not re.match(r"\d+/\d+/\d+", r.get("date") or ""):
            continue
        asof = pdate(r["date"])
        out.append(dict(t=r["ticker"], n=r["company"].title(), sh=num(r["shares"]), mv=num(r["market value ($)"]), c="United States", s="", i=""))
    return asof, f["name"], out


def clean_name(n):
    return re.sub(r"\s+(COMMON STOCK|REIT|ADR|SPONSORED ADR|CL [A-Z] COMMON|DEPOSITARY).*$", "", str(n)).title()


def f_thrivent(f):
    txt = get("https://www.thriventfunds.com/content/dam/thrivent/fund-data/csv/daily-holdings-%s.csv" % f["id"].lower()).decode("latin-1")
    out, asof = [], None
    for r in csv.DictReader(io.StringIO(txt)):
        if r.get("ETFTicker") != f["id"] or not r.get("Ticker") or not r.get("ISIN") or r.get("MaturityDate"):
            continue
        asof = pdate(r["AsOfDate"])
        out.append(dict(t=r["Ticker"], n=clean_name(r["SecurityName"]), sh=num(r["Quantity"]), mv=num(r["MarketValue"]), c=ISO2.get(r["ISIN"][:2], ""), s="", i=""))
    return asof, f["name"], out


def f_fundstrat(f):
    html = get(f["url"]).decode("utf-8", "replace")
    asof = pdate(re.search(r"Holdings as of ([A-Za-z]+ \d+, \d{4})", html).group(1))
    out = []
    for row in re.findall(r"<tr>(.*?)</tr>", html, re.S):
        c = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x)).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(c) >= 7 and re.match(r"^[A-Z.]{1,6}$", c[0]) and re.match(r"^[\d,]+$", c[5]):
            out.append(dict(t=c[0], n=c[2], sh=num(c[5]), mv=num(c[6]), c="United States", s=c[3], i=""))
    return asof, f["name"], out


def f_baron(f):
    page = get(f["url"]).decode("utf-8", "replace")
    m = re.search(r"/api/product/media/csv/%s-HOLDINGS-\d{8}-\d+\.csv" % f["id"], page)
    txt = get("https://www.baroncapitalgroup.com" + m.group(0)).decode("utf-8-sig", "replace")
    lines = txt.splitlines()
    hi = next(i for i, l in enumerate(lines) if l.startswith("Holding,"))
    asof = pdate(re.search(r'"?as of date"?,\s*"?(\d{4}-\d{2}-\d{2})', txt).group(1))
    out, tna = [], 0.0
    for r in csv.DictReader(lines[hi:]):
        tna += num(r.get("Market Value ($)"))
        if not r.get("Ticker") or not r.get("ISIN") or not r.get("Quantity"):
            continue
        out.append(dict(t=r["Ticker"], n=clean_name(r["Holding"]), sh=num(r["Quantity"]), mv=num(r["Market Value ($)"]), c=ISO2.get(r["ISIN"][:2], ""), s="", i=""))
    m2 = re.search(r"/api/product/media/csv/%s-PRICES-\d{8}-\d+\.csv" % f["id"], page)
    if m2 and tna > 0:                            # shares outstanding = total net assets / NAV on the same date
        try:
            for r in csv.reader(get("https://www.baroncapitalgroup.com" + m2.group(0)).decode("utf-8-sig", "replace").splitlines()[2:]):
                if r and r[0] == asof and num(r[1]) > 0:
                    f["_meta"] = {"so": round(tna / num(r[1])), "nav": num(r[1]), "tna": round(tna)}
                    break
        except Exception:
            pass
    return asof, f["name"], out


def f_gotham(f):
    txt = get("https://www.gothametfs.com/%s/DownloadHoldings" % f["id"].lower()).decode("utf-8-sig", "replace")
    out, asof = [], None
    for r in csv.DictReader(io.StringIO(txt)):
        if not r.get("Ticker") or not r.get("Shares Held") or not re.match(r"\d+/\d+/\d+", r.get("As Of Date") or ""):
            continue
        asof = pdate(r["As Of Date"])
        out.append(dict(t=r["Ticker"], n=r["Name"], sh=num(r["Shares Held"]), mv=num(r["Market Value"]), c="United States", s="", i=""))
    return asof, f["name"], out


AV_SECTOR = {"INFORMATION TECHNOLOGY": "Information Technology", "HEALTH CARE": "Health Care", "FINANCIALS": "Financials",
             "CONSUMER DISCRETIONARY": "Consumer Discretionary", "CONSUMER STAPLES": "Consumer Staples", "INDUSTRIALS": "Industrials",
             "ENERGY": "Energy", "UTILITIES": "Utilities", "REAL ESTATE": "Real Estate", "MATERIALS": "Materials",
             "COMMUNICATION SERVICES": "Communication Services"}


def f_avantis(f):
    """Avantis fund pages embed the full daily holdings list (etfHoldings) and shares outstanding."""
    s = get("https://www.avantisinvestors.com/avantis-investments/en-us/%s/" % f["slug"]).decode("utf-8", "replace")
    if 'a.ticker="%s"' % f["id"] not in s:
        raise RuntimeError("page does not belong to " + f["id"])
    asof = pdate(re.search(r'etfHoldingsAsOfDate:"([^"]+)"', s).group(1))
    i = s.index("etfHoldings:[")
    blk = s[i:s.index("}]", i) + 2]

    def fld(o, k):
        m = re.search(k + r':"([^"]*)"', o)
        return m.group(1) if m else ""
    out = []
    for o in re.findall(r"\{([^{}]*)\}", blk):
        typ = fld(o, "securityType")
        if typ != "COMMON STOCK" and "ADR" not in typ:
            continue
        isin = fld(o, "isin")
        out.append(dict(t=fld(o, "ticker"), n=clean_name(fld(o, "name")), sh=num(fld(o, "shareQuantity")), mv=num(fld(o, "baseMarketValue")),
                        c=ISO2.get(isin[:2], "") if isin else "United States", s=AV_SECTOR.get(fld(o, "sector"), ""), i=""))
    so = re.search(r'sharesOutstanding="([^"]+)"', s)
    if so:
        f["_meta"] = {"so": num(so.group(1))}
    name = re.search(r'a\.productName="([^"]+)"', s)
    return asof, (name.group(1) if name else f["id"]), out


ALGER_ALIAS = {"2156478D": "FTAI", "ANTHROP": "ANT"}   # placeholder ticker; restricted shares of a listed stock (counted with it)
ALGER_LOCAL = {"KRW": "South Korea", "JPY": "Japan", "TWD": "Taiwan", "HKD": "Hong Kong"}


def f_alger(f):
    txt = get("https://www.alger.com/AlgerETFDailyHoldings/" + f["file"]).decode("utf-8-sig", "replace")
    out, asof, tna = [], None, 0.0
    for r in csv.DictReader(io.StringIO(txt)):
        if r.get("Product Short Name") != f["id"] or not re.match(r"\d+/\d+/\d+", r.get("Effective Date") or ""):
            continue
        asof = pdate(r["Effective Date"])
        tna += num(r["Market Value"])                        # every line, cash included
        t, d = (r["Ticker"] or "").strip(), re.sub(r"\s+", " ", r["Security Description"] or "").strip()
        if not t:
            continue
        cur = re.search(r"\b([A-Z]{3}) ?[\d.]+( ADR)?$", d)
        ctry = ALGER_LOCAL.get(cur.group(1), "") if cur and t.isdigit() else "United States"
        nm = re.sub(r"( COM)? ([A-Z]{3} ?[\d.]+( ADR)?|NPV)$", "", d)
        out.append(dict(t=ALGER_ALIAS.get(t, t), n=clean_name(nm), sh=num(r["Quantity"]), mv=num(r["Market Value"]), c=ctry, s="", i=""))
    if not asof:
        raise RuntimeError("no %s rows in the file" % f["id"])
    f["_meta"] = {"tna": round(tna)}
    return asof, f["name"], out


DIM_URL = "https://tools-blob.dimensional.com/etf/%s/%s.csv"
DIM_FILES = {}                                         # (day, fund) -> rows, so each file is downloaded once per run


def dim_file(day, fid):
    """Rows of one Dimensional daily file, or None if that day's file is not posted."""
    if (day, fid) not in DIM_FILES:
        r = None
        for i in range(3):
            r = subprocess.run(["curl", "-s", "-m", "60", "-A", UA, "-w", "\n%{http_code}", DIM_URL % (day.replace("-", ""), fid)],
                               capture_output=True).stdout.decode("utf-8-sig", "replace").rsplit("\n", 1)
            if r[-1] in ("200", "404"):
                break
            time.sleep(2 + 2 * i)
        if r[-1] not in ("200", "404"):
            raise RuntimeError("fetch failed: Dimensional %s %s (%s)" % (fid, day, r[-1]))
        DIM_FILES[(day, fid)] = list(csv.DictReader(io.StringIO(r[0]))) if r[-1] == "200" else None
    return DIM_FILES[(day, fid)]


def dim_labels(files):
    """{ISIN: ticker}. Dimensional's files label one stock differently (LIN, LIN US, LIN U; J, 2138301D; CRH, CRHCF U), so
    every fund uses the same label: the most common plain ticker, else the most common one with an exchange suffix."""
    cnt = {}
    for rows in files:
        for r in rows:
            raw = (r["ticker"] or "").strip().upper()
            t = re.sub(r" U?S?$", "", raw)
            if r["isin"] and t and not re.match(r"\d", t):
                c = cnt.setdefault(r["isin"], {})
                c[t] = c.get(t, 0) + (1000 if t == raw else 1)
    return {i: max(sorted(c), key=c.get) for i, c in cnt.items()}


def dim_parse(rows, labels):
    """Equity rows and net assets (every line, cash included). Lines without an ISIN are cash, futures and leftovers."""
    out = []
    for r in rows:
        t = labels.get(r["isin"]) if r["isin"] else None
        if t:
            nm = re.sub(r"\s+(COMMON STOCK|ADR|REIT|TRACKING STK)\b.*$", "", re.sub(r"\s+", " ", r["description"] or ""))
            out.append(dict(t=t, n=clean_name(nm), sh=num(r["shares"]), mv=num(r["market_value"]), c="United States", s="", i=""))
    return out, round(sum(num(r["market_value"]) for r in rows))


def f_dimensional(f, day=None):
    """U.S. funds only (every stock is the U.S. listing). Takes the newest posted file, or the given day's."""
    d = et_now().date()
    for _ in range(1 if day else 8):
        asof = day or d.isoformat()
        rows = dim_file(asof, f["id"])
        if rows:
            break
        d -= datetime.timedelta(days=1)
    if not rows or rows[0]["etf_ticker"] != f["id"]:
        raise RuntimeError("no %s file posted" % f["id"])
    sibs = [dim_file(asof, x["id"]) for x in CFG["funds"] if x["issuer"] == "Dimensional"]
    out, tna = dim_parse(rows, dim_labels([x for x in sibs if x]))
    f["_meta"] = {"tna": tna}
    return rows[0]["date"], f["name"], out


def f_wedbush(f):
    """Fund page feed: [ticker, name, SEDOL, shares, market value, weight] rows, shares outstanding and net assets."""
    d = json.loads(get("https://wedbushfunds.com/assets/feeds/feeds.php?fund=" + f["id"]).decode("utf-8-sig"))
    if d.get("ticker") != f["id"]:
        raise RuntimeError("feed does not belong to " + f["id"])
    h, s = d["holdings"], d.get("summary") or {}
    out = [dict(t=r[0], n=clean_name(re.sub(r" (USD ?[\d.]+|NPV)$", "", r[1] or "")), sh=num(r[3]), mv=num(r[4]), c="United States", s="", i="")
           for r in h["rows"] if r[0] and not re.match(r"[A-Z]{3}XX$", r[0])]           # five letters ending in XX: money market fund
    if s.get("asof") == h["asof"]:                       # only when both describe the same day
        f["_meta"] = {k: v for k, v in (("so", num(s.get("shares"))), ("tna", round(num(s.get("netAssets"))))) if v}
    return pdate(h["asof"]), f["name"], out


ADAPTERS = {"Capital Group": f_capital, "JPMorgan": f_jpm, "BlackRock": f_ishares, "ARK": f_ark,
            "Thrivent": f_thrivent, "Fundstrat": f_fundstrat,
            "Baron": f_baron, "Gotham": f_gotham, "Avantis": f_avantis, "Alger": f_alger,
            "Dimensional": f_dimensional, "Wedbush": f_wedbush}


def load(p, default):
    return json.load(open(p)) if os.path.exists(p) else default


def save(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(o, open(p, "w"), separators=(",", ":"))


BENCH = ["SPY", "QQQ", "IWF", "IWD", "IWM", "IWN", "IWO", "IWR", "EFA", "EEM", "ACWI", "VNQ", "ITA", "MCHI",
         "XLK", "XLV", "XLF", "XLY", "XLP", "XLE", "XLI", "XLB", "XLU", "XLRE", "XLC"]


def et_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("America/New_York"))
    except Exception:                                  # no time zone data: US Eastern standard/daylight by month
        u = datetime.datetime.utcnow()
        return u - datetime.timedelta(hours=4 if 3 < u.month < 11 else 5)


def session_date():
    """The last completed US market session at fetch time, or None while the market is open."""
    sys.path.insert(0, HERE)
    from ics import cal
    n = et_now()
    d = n.date().isoformat()
    mins = n.hour * 60 + n.minute
    if cal.is_trading(d) and mins >= 16 * 60 + 30:
        return d
    if cal.is_trading(d) and mins >= 9 * 60 + 30:
        return None
    return cal.prev_td(d)


def bench_closes(sym):
    """About six months of daily closes for one ETF: Yahoo Finance, else Nasdaq."""
    import quotes
    try:
        return {d: round(p, 4) for d, p in quotes.history(sym, "6mo")[0].items()}
    except Exception:
        return nasdaq_history(sym, 130, tries=1)


def nasdaq_history(sym, days, tries=3):
    frm = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    url = "https://api.nasdaq.com/api/quote/%s/historical?assetclass=etf&fromdate=%s&todate=%s&limit=9999" % (
        sym, frm, datetime.date.today().isoformat())
    rows = json.loads(get(url, tries))["data"]["tradesTable"]["rows"]
    return {pdate(r["date"]): num(r["close"]) for r in rows if num(r["close"]) > 0}


def same_holdings(a, b):
    return len(a) == len(b) and all(x == y for x, y in zip(sorted(map(tuple, a)), sorted(map(tuple, b))))


def last_entry(D, fid):
    """Most recent saved snapshot rows for a fund: (date, rows) or (None, None)."""
    for name in sorted(os.listdir(D + "/snap"), reverse=True)[:15]:
        s = load("%s/snap/%s" % (D, name), {})
        if fid in s.get("funds", {}):
            return name[:10], s["funds"][fid]
    return None, None


def fetch(D):
    sec = load(D + "/sec.json", {})
    funds = load(D + "/funds.json", {})
    health = load(D + "/health.json", {"funds": {}, "runs": []})
    os.makedirs(D + "/snap", exist_ok=True)
    snaps, ok, bad, flags = {}, 0, [], []
    now = datetime.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"

    def one(f):
        f.pop("_meta", None)
        asof, name, rows = ADAPTERS[f["issuer"]](f)
        if (datetime.date.today() - datetime.date.fromisoformat(asof)).days > 10:
            raise RuntimeError("file is stale (as of %s)" % asof)
        agg = {}
        for r in rows:
            if r["s"] == "Communication": r["s"] = "Communication Services"
            t = re.sub(r"^(\d+)\.0$", r"\1", str(r["t"] or "").strip().upper())
            if BAD_T.match(t) or r["sh"] <= 0 or r["mv"] <= 0:
                continue
            k = mkkey(t, r["c"] or "United States")
            a = agg.setdefault(k, [0.0, 0.0])
            a[0] += r["sh"]; a[1] += r["mv"]
            m = sec.setdefault(k, {"t": t.split(" ")[0], "n": r["n"][:48], "s": "", "i": "", "c": r["c"] or "United States", "m": 0})
            if r["s"] and not m["s"]: m["s"] = r["s"]
            if r["i"] and not m["i"]: m["i"] = r["i"]
        if len(agg) < 5:
            raise RuntimeError("only %d equity rows" % len(agg))
        out = [[k, round(v[0], 2), round(v[1])] for k, v in agg.items()]
        # validation against the fund's previous saved file
        pd_, prev = last_entry(D, f["id"])
        if prev and pd_ and pd_ < asof and same_holdings(prev, out):
            raise RuntimeError("duplicate of the %s file (stale)" % pd_)
        if prev and len(prev) >= 10 and len(out) < 0.5 * len(prev):
            raise RuntimeError("incomplete file: %d holdings vs %d before" % (len(out), len(prev)))
        meta = dict(f.pop("_meta", None) or {}, fetched=now, conv=f.get("conv", "close"), rows=len(out))
        funds[f["id"]] = {"issuer": f["issuer"], "name": name}
        snaps.setdefault(asof, {})[f["id"]] = (out, meta)
        return asof

    failed = []
    for f in CFG["funds"]:
        try:
            one(f); ok += 1
        except Exception as e:
            failed.append((f, str(e)[:90]))
    retry, failed = failed, []
    for f, err in retry:                               # one more try for anything that failed (network blips)
        if "stale" in err or "incomplete" in err or "duplicate" in err:
            failed.append((f, err)); continue
        time.sleep(3)
        try:
            one(f); ok += 1
        except Exception as e:
            failed.append((f, str(e)[:90]))
    for f, err in failed:
        bad.append("%s: %s" % (f["id"], err))
    for d, fs in snaps.items():
        p = "%s/snap/%s.json" % (D, d)
        cur = load(p, {"date": d, "funds": {}})
        cur.setdefault("meta", {})
        for fid, (rows, meta) in fs.items():
            if fid in cur["funds"]:
                # the first version seen of a file is kept, with its original fetch time (point-in-time record)
                old = cur["meta"].get(fid, {})
                meta = dict(meta, rows=len(cur["funds"][fid]))
                if old.get("fetched"):
                    meta["fetched"] = old["fetched"]
                else:
                    meta.pop("fetched", None)
                if not same_holdings(cur["funds"][fid], rows):
                    meta["revised_later"] = now
                cur["meta"][fid] = dict(old, **{k: v for k, v in meta.items() if k not in old or k == "revised_later"})
                continue
            cur["funds"][fid] = rows
            cur["meta"][fid] = meta
        save(p, cur)
    # source health
    hf = health.setdefault("funds", {})
    for d, fs in snaps.items():
        for fid in fs:
            h = hf.setdefault(fid, {})
            h.update(last_ok=now, last_file=max(d, h.get("last_file", "")), fails=0, last_error="")
    for f, err in failed:
        h = hf.setdefault(f["id"], {})
        h.update(fails=h.get("fails", 0) + 1, last_error=err, last_fail=now)
    # market data: cap, sector, industry for US-listed names (Nasdaq; when it is down the last saved values stay)
    sess, mk = session_date(), {}
    try:
        nd = json.loads(get("https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=25&download=true"))["data"]["rows"]
        us = {}
        for r in nd:
            nm = r.get("name") or ""
            kind = "x" if re.search(r"\b(Warrants?|Rights?|Units?)\b", nm) else "p" if re.search(r"Preferred|Depositary Shares? [Rr]epresenting|Notes due|Debentures", nm) else "c"
            us[r["symbol"].strip().upper().replace("^", "/")] = [round(num(r.get("marketCap"))), country(r.get("country")), kind,
                                                                 NQ_SECTOR.get((r.get("sector") or "").strip(), ""), clean_name(nm)]
        save(D + "/us.json", us)
        for r in nd:
            k = r["symbol"].strip().upper().replace("^", "/")
            m = sec.get(k)
            if not m:
                continue
            m["m"] = round(num(r.get("marketCap")))
            if not m["s"] and r.get("sector"): m["s"] = NASDAQ_SECTOR.get(r["sector"], r["sector"])
            if not m["i"] and r.get("industry"): m["i"] = r["industry"].split(":")[0][:40]
            if sess:
                mk[k] = [num(r.get("lastsale")), round(num(r.get("volume")))]
    except Exception as e:
        bad.append("nasdaq market data: " + str(e)[:60])
    # market value of every stock the funds hold: Yahoo Finance, else the Nasdaq figure (read above, or the last saved one)
    try:
        import fundamentals
        us = load(D + "/us.json", {})
        got = fundamentals.caps([k for k in us if k in sec])
        for k, x in got.items():
            us[k][0] = sec[k]["m"] = round(x["cap"])
        if got:
            save(D + "/us.json", us)
        print("market values: %d of %d stocks" % (len(got), sum(k in us for k in sec)))
    except Exception as e:
        bad.append("yahoo market values: " + str(e)[:60])
    # closing price and volume of every US-listed stock: Yahoo Finance, else the Nasdaq prices read above
    import quotes
    try:
        got = quotes.save_market(D, [k for k in load(D + "/us.json", {}) if k in sec])
    except Exception as e:
        got = 0
        bad.append("yahoo closing prices: " + str(e)[:60])
    if not got and sess and mk:
        save("%s/market/%s.json" % (D, sess), mk)
    # benchmark ETF closes (SPY, sectors, styles): last ~4 months each run, merged into one file
    bench = load(D + "/bench.json", {})
    for s in BENCH:
        try:
            bench.setdefault(s, {}).update(bench_closes(s))
        except Exception as e:
            bad.append("benchmark %s: %s" % (s, str(e)[:40]))
    save(D + "/bench.json", bench)
    save(D + "/sec.json", sec); save(D + "/funds.json", funds)
    cfg_ids = [f["id"] for f in CFG["funds"]]
    run = {"ran": now, "ok": ok, "total": len(cfg_ids), "failed": [b.split(":")[0] for b in bad if b.split(":")[0] in cfg_ids],
           "dates": sorted(snaps)}
    health["runs"] = (health.get("runs", []) + [run])[-250:]
    save(D + "/health.json", health)
    print("fetched %d of %d funds, %d failed; snapshot dates %s" % (ok, len(cfg_ids), len(failed), sorted(snaps)))
    for b in bad: print("  FAIL", b)
    keep = load(D + "/last_run.json", {}).get("top10", [])          # day-by-day Top 10 history, carried forward
    json.dump({"ok": ok, "bad": bad, "ran": now, "top10": keep}, open(D + "/last_run.json", "w"))


NQ_SECTOR = {"Technology": "Information Technology", "Finance": "Financials", "Health Care": "Health Care",
             "Consumer Discretionary": "Consumer Discretionary", "Consumer Staples": "Consumer Staples", "Industrials": "Industrials",
             "Energy": "Energy", "Basic Materials": "Materials", "Utilities": "Utilities", "Real Estate": "Real Estate",
             "Telecommunications": "Communication Services"}


def clean_name(nm):
    """'Agnico Eagle Mines Limited Common Stock' -> 'Agnico Eagle Mines Limited'."""
    nm = re.sub(r"\s+(Class [A-Z] )?(Common Stock|Ordinary Shares|American Depositary Shares?|Sponsored ADR|ADS|ADR)\b.*$", "", nm, flags=re.I)
    return nm.strip()[:60]


def fundperf(D, force=False):
    """Weekly: each fund's daily closes (up to 10 years) against the S&P 500 (SPY) -> state/fundperf.json.
    Between refreshes only funds with no saved history (newly added ones) are looked up."""
    sys.path.insert(0, HERE)
    from ics import quality
    import quotes
    cur = load(D + "/fundperf.json", {})
    stamp = cur.get("_updated", "")
    if not force and stamp and (datetime.date.today() - datetime.date.fromisoformat(stamp)).days < 6:
        todo, out = [f for f in CFG["funds"] if f["id"] not in cur], dict(cur)
        print("fund history is fresh (%s), %d new funds to look up" % (stamp, len(todo)))
    else:
        todo, out = CFG["funds"], {"_updated": datetime.date.today().isoformat()}
    names = load(D + "/funds.json", {})
    cache, bad = {}, []

    def hist(s):
        if s not in cache:
            try:
                cache[s] = quotes.history(s)[0]
            except Exception:
                cache[s] = nasdaq_history(s, 3700)
        return cache[s]
    for f in todo:
        nm = (names.get(f["id"]) or {}).get("name") or f.get("name") or f["id"]
        b = quality.fund_benchmark(nm)                   # always SPY
        try:
            st = quality.perf_stats(hist(f["id"]), hist(b))
            if st:
                st["bench"] = b
                out[f["id"]] = st
        except Exception as e:
            bad.append("%s: %s" % (f["id"], str(e)[:50]))
            if f["id"] in cur:
                out[f["id"]] = cur[f["id"]]              # keep last week's numbers
        time.sleep(0.1)
    save(D + "/fundperf.json", out)
    print("fund history: %d funds, %d failed %s" % (len(out) - 1, len(bad), bad[:5]))


def spct(vals):
    """Signed percentile: positives ranked among positives (0..1], negatives among negatives [-1..0), zero stays 0."""
    out = [0.0] * len(vals)
    for sign in (1, -1):
        idx = sorted((i for i, v in enumerate(vals) if v is not None and v * sign > 0), key=lambda i: abs(vals[i]))
        for rank, i in enumerate(idx, 1):
            out[i] = sign * rank / len(idx)
    return out


TOP_N = 10


def make_trades(series, latest):
    """Every holding change between two nightly files: (pos, fund, key, usd, kind, date, active_usd).
    pos 1 = that fund's latest day. active_usd is the manager's own choice, with investor money stripped out."""
    trades = []
    for fid, ser in series.items():
        if (datetime.date.fromisoformat(latest) - datetime.date.fromisoformat(ser[-1][0])).days > 5:
            continue                              # fund has stopped updating: leave it out of flows
        pairs = list(zip(ser, ser[1:]))
        for pos, ((d0, a), (d1, b)) in enumerate(reversed(pairs), 1):
            # g: how much the whole fund grew or shrank from investor money that day (median share change of holdings kept)
            ratios = sorted(b[k][0] / a[k][0] for k in a if k in b and a[k][0] and 0.7 < b[k][0] / a[k][0] < 1.3)
            g = ratios[len(ratios) // 2] if len(ratios) >= 5 else 1.0
            for k in set(a) | set(b):
                s0, m0 = a.get(k, (0, 0)); s1, m1 = b.get(k, (0, 0))
                if s0 == s1:
                    continue
                p1 = (m1 / s1 if s1 and m1 else m0 / s0 if s0 else 0)
                if s0 and s1 and m0 and m1:
                    p0 = m0 / s0
                    rs, rp = s1 / s0, p1 / p0
                    if abs(rs - 1) > 0.3 and abs(rs * rp - 1) < 0.06:   # share count jumped, price moved inversely: a split
                        continue
                kind = "new" if not s0 else "exit" if not s1 else "add" if s1 > s0 else "trim"
                act = s1 - g * s0                                       # the manager's own choice, with investor money stripped out
                if abs(act) <= max(2.0, 0.002 * s0):
                    act = 0.0
                trades.append((pos, fid, k, (s1 - s0) * p1, kind, d1, act * p1))
    return trades


def score_window(trades, n, aum, sec):
    """Rows for one window (each fund's last n trading days) with the Favor Score. Same formula as the page (index.html compute())."""
    win = {t[5] for t in trades if t[0] <= n}
    per = {}                                      # key -> fund -> [usd, kinds, active_usd]
    for pos, fid, k, usd, kind, d, act in trades:
        if pos <= n:
            x = per.setdefault(k, {}).setdefault(fid, [0.0, set(), 0.0])
            x[0] += usd; x[1].add(kind); x[2] += act
    rows = []
    for k, fm in per.items():
        net = sum(v[0] for v in fm.values()); act = sum(v[2] for v in fm.values())
        buy = sum(1 for v in fm.values() if v[2] > 0); sell = sum(1 for v in fm.values() if v[2] < 0)
        new = sum(1 for v in fm.values() if "new" in v[1] and v[2] > 0); ex = sum(1 for v in fm.values() if "exit" in v[1] and v[2] < 0)
        mc = sec.get(k, {}).get("m", 0)
        conv = sum(v[2] / aum[fid] for fid, v in fm.items() if aum.get(fid))
        fl = sorted(([fid, round(v[0]), 1 if ("new" in v[1] and v[2] > 0) else 2 if ("exit" in v[1] and v[2] < 0) else 0, round(v[2])]
                     for fid, v in fm.items() if round(v[2])), key=lambda z: -abs(z[3]))
        if not fl:
            continue                              # flow-only buying or selling: not a manager's choice, so not shown
        rows.append({"k": k, "net": round(act), "act": round(act), "b": buy, "s": sell, "nw": new, "ex": ex,
                     "imp": round(act / mc * 1e4, 3) if mc else None, "_c": conv, "f": fl})
    # Favor Score: 50 is neutral.
    pc = spct([r["_c"] for r in rows]); pi = spct([r["imp"] for r in rows]); pd = spct([r["net"] for r in rows])
    for r, c, i, d in zip(rows, pc, pi, pd):
        nn = r["b"] + r["s"]
        B = (r["b"] - r["s"]) / nn * nn / (nn + 2) if nn else 0.0
        N = max(-1.0, min(1.0, (r["nw"] - r["ex"]) / nn)) if nn else 0.0
        parts = [(0.35, B), (0.25, c), (0.15, d), (0.05, N)] + ([(0.20, i)] if r["imp"] is not None else [])
        r["sc"] = round(50 + 50 * sum(w * v for w, v in parts) / sum(w for w, v in parts), 1)
        del r["_c"]
    return {"days": sorted(win), "rows": rows}


def top_lists(rows, funds):
    """Top 10 in favor: highest Favor Scores above 50, among stocks that 2+ funds (f) or 2+ different managers (m) chose to buy."""
    good = sorted((r for r in rows if r["sc"] > 50), key=lambda r: (-r["sc"], -r["net"]))
    mgrs = lambda r: len({funds.get(x[0], {}).get("issuer", x[0]) for x in r["f"] if x[3] > 0})
    return {"f": [r["k"] for r in good if r["b"] >= 2][:TOP_N], "m": [r["k"] for r in good if mgrs(r) >= 2][:TOP_N]}


def build(D):
    sec = load(D + "/sec.json", {}); funds = load(D + "/funds.json", {})
    last = load(D + "/last_run.json", {})
    # Legacy Favor Score (v1, frozen): runs on its original fund universe so its record stays comparable over time.
    legacy = {f["id"] for f in CFG["funds"] if f.get("legacy")}
    dates = sorted(x[:-5] for x in os.listdir(D + "/snap") if x.endswith(".json"))[-LEGACY_DAYS:]
    series = {}                                   # fund -> [(date, {key:(sh,mv)})]
    for d in dates:
        for fid, rows in json.load(open("%s/snap/%s.json" % (D, d)))["funds"].items():
            if fid in legacy:
                series.setdefault(fid, []).append((d, {r[0]: (r[1], r[2]) for r in rows}))
    funds = {k: v for k, v in funds.items() if k in legacy}
    aum = {fid: sum(m for s, m in ser[-1][1].values()) for fid, ser in series.items()}   # whole fund, incl. foreign
    us = load(D + "/us.json", None) or {k: [v.get("m", 0), ""] for k, v in sec.items() if "|" not in k and v.get("m")}

    def us_key(k):
        if k in us:
            return k
        if "|" in k:
            t, c = k.split("|", 1)
            if t in us and us[t][1] and us[t][1].lower() == c.lower():      # same ticker and home country: the US-listed line
                return t
        return None
    for fid, ser in series.items():
        for n_, (d, pos_) in enumerate(ser):
            m2 = {}
            for k, (s, m) in pos_.items():
                u = us_key(k)
                if not u:
                    continue
                if u not in sec:
                    sec[u] = dict(sec.get(k, {"n": u, "s": "", "i": ""}), t=u)
                sec[u]["m"] = us[u][0] or sec[u].get("m", 0)
                a = m2.setdefault(u, [0.0, 0.0]); a[0] += s; a[1] += m
            ser[n_] = (d, {k: (v[0], v[1]) for k, v in m2.items()})
    latest = dates[-1] if dates else None
    trades = make_trades(series, latest) if latest else []
    tdates = sorted({t[5] for t in trades})
    held = {}
    for fid, ser in series.items():
        for k, (s, m) in ser[-1][1].items():
            h = held.setdefault(k, [0, 0.0]); h[0] += 1; h[1] += m
    out_w = {label: score_window(trades, n, aum, sec) for label, n in (("1D", 1), ("5D", 5), ("30D", 30))}

    # Top 10 in favor (30D). One list per day is kept in last_run.json, so the page can show what changed and for how long.
    hist = {h["d"]: h for h in last.get("top10", [])}
    if trades:
        hist[latest] = dict(d=latest, **top_lists(out_w["30D"]["rows"], funds))
    for d in dates[:-1]:
        if d in hist and d not in dates[-5:]:
            continue                              # older days are settled: keep the list as recorded
        ser_d = {fid: [x for x in ser if x[0] <= d] for fid, ser in series.items()}
        ser_d = {fid: s for fid, s in ser_d.items() if s}
        tr_d = make_trades(ser_d, d)
        if tr_d:                                  # recent days are redone, since late holdings files can fill them in
            aum_d = {fid: sum(m for s, m in s[-1][1].values()) for fid, s in ser_d.items()}
            hist[d] = dict(d=d, **top_lists(score_window(tr_d, 30, aum_d, sec)["rows"], funds))
    past = [h for h in sorted(hist.values(), key=lambda h: h["d"]) if not latest or h["d"] <= latest][-400:]
    last["top10"] = past
    save(D + "/last_run.json", last)

    def top_view(key):
        if not past or past[-1]["d"] != latest:
            return {"rows": [], "dropped": []}
        cur, prev = past[-1].get(key, []), (past[-2].get(key, []) if len(past) > 1 else None)
        rows = []
        for i, k in enumerate(cur, 1):
            streak = 0
            for h in reversed(past):
                if k not in h.get(key, []):
                    break
                streak += 1
            rows.append({"k": k, "rank": i, "prev": prev.index(k) + 1 if prev and k in prev else None, "streak": streak})
        return {"rows": rows, "dropped": [{"k": k, "prev": j} for j, k in enumerate(prev or [], 1) if k not in cur]}
    top10 = {"prevDate": past[-2]["d"] if len(past) > 1 else None, "days": len(out_w["30D"]["days"]),
             "f": top_view("f"), "m": top_view("m")}

    used = {r["k"] for w in out_w.values() for r in w["rows"]} | set(held) | {x["k"] for v in ("f", "m") for x in top10[v]["dropped"]}
    out = {"asof": latest, "snapDates": dates, "tradeDates": tdates, "top10": top10,
           "built": datetime.datetime.utcnow().isoformat() + "Z", "run": {k: v for k, v in last.items() if k != "top10"},
           "funds": {fid: dict(funds.get(fid, {}), n=len(ser[-1][1]), aum=round(aum[fid]), asof=ser[-1][0], days=len(ser))
                     for fid, ser in series.items()},
           "sec": {k: dict(sec[k], h=held.get(k, [0, 0])[0], hv=round(held.get(k, [0, 0])[1])) for k in used if k in sec},
           "win": out_w}
    save(D + "/agg.json", out)
    print("built: %d funds, %d snapshot days, %d trade days, %d trades, %d securities" % (len(series), len(dates), len(tdates), len(trades), len(used)))


if __name__ == "__main__":
    {"fetch": fetch, "build": build, "fundperf": fundperf}[sys.argv[1]](sys.argv[2].rstrip("/"))
