#!/usr/bin/env python3
"""Active ETF buy/sell tracker pipeline.

  python3 pipeline.py fetch  <data_dir>   # pull today's holdings files, save snapshot(s)
  python3 pipeline.py build  <data_dir>   # diff snapshots -> <data_dir>/agg.json for the page

Snapshots: <data_dir>/snap/YYYY-MM-DD.json  {"date":..,"funds":{FUND:[[key,shares,mv],...]}}
Security master: <data_dir>/sec.json        {key:{t,n,s,i,c,m}}
Fund master: <data_dir>/funds.json          {FUND:{issuer,name}}
"""
import csv, io, json, os, re, sys, time, datetime, subprocess, warnings

warnings.simplefilter("ignore")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "funds_config.json")))
KEEP_DAYS = 32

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
    return asof, name, out


def f_ishares(f):
    txt = get("https://www.ishares.com" + f["path"] + "/latest-holdings.csv").decode("utf-8-sig", "replace")
    lines = txt.splitlines()
    name = lines[0].strip().strip('"')
    asof = pdate(next(csv.reader([lines[1]]))[1])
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


def f_principal(f):
    rows = rows_xlsx(get("https://api.assetmgmt.principalam.com/public/files?key=%s.xlsx" % f["id"]))[0]
    asof = pdate(re.search(r"As of:\s*(\S+)", str(rows[0][0])).group(1))
    hi = next(i for i, r in enumerate(rows) if r and r[0] == "% of Net Assets")
    H = {h: j for j, h in enumerate(rows[hi])}
    out = []
    for r in rows[hi + 1:]:
        if not r or r[H["Security Type"]] != "Equity" or not r[H["Ticker"]]:
            continue
        isin = str(r[H["ISIN"]] or "")
        out.append(dict(t=r[H["Ticker"]], n=clean_name(r[H["Description"]]), sh=num(r[H["Par Value/Quantity/Notional"]]), mv=num(r[H["Market Value"]]), c=ISO2.get(isin[:2], ""), s="", i=""))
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
    out = []
    for r in csv.DictReader(lines[hi:]):
        if not r.get("Ticker") or not r.get("ISIN") or not r.get("Quantity"):
            continue
        out.append(dict(t=r["Ticker"], n=clean_name(r["Holding"]), sh=num(r["Quantity"]), mv=num(r["Market Value ($)"]), c=ISO2.get(r["ISIN"][:2], ""), s="", i=""))
    return asof, f["name"], out


ADAPTERS = {"Capital Group": f_capital, "JPMorgan": f_jpm, "BlackRock": f_ishares, "ARK": f_ark,
            "Thrivent": f_thrivent, "Principal": f_principal, "Fundstrat": f_fundstrat,
            "Baron": f_baron}


def load(p, default):
    return json.load(open(p)) if os.path.exists(p) else default


def save(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(o, open(p, "w"), separators=(",", ":"))


def fetch(D):
    sec = load(D + "/sec.json", {})
    funds = load(D + "/funds.json", {})
    snaps, ok, bad = {}, 0, []
    for f in CFG["funds"]:
        try:
            asof, name, rows = ADAPTERS[f["issuer"]](f)
        except Exception as e:
            bad.append("%s: %s" % (f["id"], str(e)[:70]))
            continue
        if (datetime.date.today() - datetime.date.fromisoformat(asof)).days > 10:
            bad.append("%s: file is stale (as of %s)" % (f["id"], asof))
            continue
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
            bad.append("%s: only %d equity rows" % (f["id"], len(agg)))
            continue
        funds[f["id"]] = {"issuer": f["issuer"], "name": name}
        snaps.setdefault(asof, {})[f["id"]] = [[k, round(v[0], 2), round(v[1])] for k, v in agg.items()]
        ok += 1
    for d, fs in snaps.items():
        p = "%s/snap/%s.json" % (D, d)
        cur = load(p, {"date": d, "funds": {}})
        cur["funds"].update(fs)
        save(p, cur)
    # market cap, sector, industry for US-listed names
    try:
        nd = json.loads(get("https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=25&download=true"))["data"]["rows"]
        save(D + "/us.json", {r["symbol"].strip().upper().replace("^", "/"): [round(num(r.get("marketCap"))), country(r.get("country"))] for r in nd})
        for r in nd:
            k = r["symbol"].strip().upper().replace("^", "/")
            m = sec.get(k)
            if not m:
                continue
            m["m"] = round(num(r.get("marketCap")))
            if not m["s"] and r.get("sector"): m["s"] = NASDAQ_SECTOR.get(r["sector"], r["sector"])
            if not m["i"] and r.get("industry"): m["i"] = r["industry"].split(":")[0][:40]
    except Exception as e:
        bad.append("nasdaq market caps: " + str(e)[:60])
    save(D + "/sec.json", sec); save(D + "/funds.json", funds)
    names = sorted(os.listdir(D + "/snap"))
    for old in names[:-KEEP_DAYS]:
        os.remove(D + "/snap/" + old)
    print("fetched %d funds, %d failed; snapshot dates %s" % (ok, len(bad), sorted(snaps)))
    for b in bad: print("  FAIL", b)
    keep = load(D + "/last_run.json", {}).get("top10", [])          # day-by-day Top 10 history, carried forward
    json.dump({"ok": ok, "bad": bad, "ran": datetime.datetime.utcnow().isoformat() + "Z", "top10": keep}, open(D + "/last_run.json", "w"))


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
    dates = sorted(x[:-5] for x in os.listdir(D + "/snap"))
    series = {}                                   # fund -> [(date, {key:(sh,mv)})]
    for d in dates:
        for fid, rows in json.load(open("%s/snap/%s.json" % (D, d)))["funds"].items():
            series.setdefault(fid, []).append((d, {r[0]: (r[1], r[2]) for r in rows}))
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
    {"fetch": fetch, "build": build}[sys.argv[1]](sys.argv[2].rstrip("/"))
