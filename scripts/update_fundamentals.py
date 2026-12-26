#!/usr/bin/env python3
"""Refresh fundamentals.json from Mubasher (english.mubasher.info).

For every EGX company Mubasher lists, takes the trailing-twelve-month net
income and revenue (now and a year earlier, for growth), the latest equity,
and, where the live feed lacks them, the last dividend per share and the
last year-end total debt, and writes them in the format the EGX Market app reads
(lib/core/models/statement_figures.dart in the app's repository).

Runs unattended (see .github/workflows/update.yml); standard library only.

Safety rules, so a bad run can never make the published file worse:
  * a company Mubasher fails for keeps its previous entry;
  * an entry is only replaced by figures for the same or a later period;
  * when most companies fail (Mubasher down, API changed, blocked), nothing
    is written and the script exits non-zero, so GitHub emails the owner;
  * the file (and its `updated` date) only changes when a figure does.

Usage:
    python3 scripts/update_fundamentals.py [--only COMI,SUGR] [--dry-run]
"""
import argparse
import concurrent.futures
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "fundamentals.json")

MUBASHER = "https://english.mubasher.info/api/v1/tadawuly"
TRADINGVIEW = "https://scanner.tradingview.com/egypt/scan"
HEADERS = {
    # Cloudflare answers 403 without a browser-like User-Agent.
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/140.0 Safari/537.36"),
    "Accept": "application/json",
    "Referer": "https://english.mubasher.info/",
}
PAUSE = 0.4            # seconds between one worker's Mubasher requests
WORKERS = 4
SOURCE = "https://english.mubasher.info/markets/EGX/stocks/%s"
MIN_SUCCESS = 0.5      # below this share of companies, publish nothing
MAX_AGE_YEARS = 2      # older figures are dropped rather than shown
# The slow yearly-figures calls stop this long after the start; the rest
# are picked up by the next run.
REFRESH = False  # --refresh: fetch the yearly figures again
SLOW_DEADLINE = time.monotonic() + 15 * 60


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def http_json(url, data=None, tries=3, timeout=30, headers=None):
    body = json.dumps(data).encode() if data is not None else None
    headers = dict(headers or HEADERS)
    if body is not None:
        headers["Content-Type"] = "application/json"
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, data=body, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            if attempt == tries - 1:
                raise
            # 4xx other than 429 won't get better by waiting.
            if isinstance(e, urllib.error.HTTPError) and e.code < 500 and e.code != 429:
                raise
            time.sleep(2 * (attempt + 1))


class NoData(Exception):
    """Mubasher has no figures for this company (not an error)."""


def mubasher(path, timeout=30, tries=3, **params):
    url = MUBASHER + path + ("?" + urllib.parse.urlencode(params) if params else "")
    time.sleep(PAUSE)
    res = http_json(url, timeout=timeout, tries=tries)
    if res.get("data") is None:
        message = str(res.get("message"))
        if "not available" in message:
            raise NoData(message)
        raise ValueError("no data: %s" % message)
    return res["data"]


def num(v):
    """Mubasher prints negatives in parentheses: '(3.70)' -> -3.7."""
    if v is None:
        return None
    s = str(v).strip().replace(",", "")
    if s in ("", "--", "-"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1]
    try:
        x = float(s)
    except ValueError:
        return None
    return -x if neg else x


def period_end(label):
    """'Q3 2026' -> 2026-09-30; '2025' -> 2025-12-31."""
    parts = label.split()
    if len(parts) == 2 and parts[0][:1] == "Q":
        q, y = int(parts[0][1:]), int(parts[1])
    else:
        q, y = 4, int(parts[0])
    month = q * 3
    nxt = dt.date(y + (month == 12), month % 12 + 1, 1)
    return nxt - dt.timedelta(days=1)


def series(rows):
    """[{time, value}] -> {period end: value}."""
    out = {}
    for r in rows or []:
        try:
            end = period_end(r["time"])
        except (KeyError, ValueError, IndexError):
            continue
        v = num(r.get("value"))
        if v is not None:
            out[end] = v
    return out


def tradingview():
    """symbol -> {'currency' (of the statements), 'trading' (currency),
    'has_cap', 'price', 'shares', 'has_debt', 'eps'}. Empty if TradingView
    fails. Its EPS is only used to check Mubasher's units, never published."""
    try:
        res = http_json(TRADINGVIEW, {
            "range": [0, 2000],
            "columns": ["name", "fundamental_currency_code", "market_cap_basic",
                        "close", "total_shares_outstanding", "debt_to_equity",
                        "currency", "earnings_per_share_basic_ttm",
                        "earnings_per_share_basic_fy"],
        })
        return {
            r["d"][0]: {"currency": r["d"][1] or "EGP", "has_cap": bool(r["d"][2]),
                        "price": r["d"][3], "shares": r["d"][4],
                        "has_debt": r["d"][5] is not None,
                        "trading": r["d"][6] or "EGP",
                        "eps": r["d"][7] if r["d"][7] is not None else r["d"][8]}
            for r in res.get("data", [])
        }
    except Exception as e:  # noqa: BLE001 - optional source
        log("TradingView unavailable (%s); share counts written for all" % e)
        return {}


def usd_egp():
    """Egyptian pounds per US dollar, or None when TradingView fails."""
    try:
        res = http_json("https://scanner.tradingview.com/forex/scan", {
            "symbols": {"tickers": ["FX_IDC:USDEGP"]}, "columns": ["close"]})
        rate = res["data"][0]["d"][0]
        return rate if rate and 10 < rate < 500 else None
    except Exception as e:  # noqa: BLE001 - optional source
        log("USD/EGP rate unavailable (%s)" % e)
        return None


def figures(symbol, cid, today, tv, prev, fx=None):
    """The app's entry for one company, or None if Mubasher has nothing.
    [prev] is the entry the file has now."""
    start = today.year - 3
    try:
        fin = mubasher(
            "/companyFinancials/financials/%d" % cid,
            **{"from": "%d-01-01" % start, "to": "%d-12-31" % today.year,
               "viewType": "T",            # trailing twelve months, per quarter
               "amountScaleEnum": "ONE", "periodBasis": "C"})
    except NoData:
        return None
    income = series(fin.get("netIncome"))
    if not income:
        return None
    end = max(income)
    if (today - end).days > 365 * MAX_AGE_YEARS:
        return None
    equity = series(fin.get("totalEquity"))
    revenue = series(fin.get("operatingIncomeRevenue"))
    drop = suspect(fin, income[end], equity.get(end), tv, fx)
    if drop == REJECT:
        return REJECT
    # Statements in US dollars (ORAS, VLMR): published in pounds, like the
    # rest, so the app can compare them with the price.
    scale = fx if "usd" in drop else 1
    if scale != 1:
        income = {k: v * scale for k, v in income.items()}
        equity = {k: v * scale for k, v in equity.items()}
        revenue = {k: v * scale for k, v in revenue.items()}
    parent_equity = None
    if "equity" in drop:
        # The total includes minority interests: no good for BVPS or the
        # share count. The parent's share follows from Mubasher's ratios:
        # P/E / P/B = BVPS / EPS = parent equity / net income.
        equity = {}
        pe, pb = num(fin.get("pe_Ratio")), num(fin.get("pb_Ratio"))
        if pe and pb:
            parent_equity = round(income[end] * pe / pb)

    entry = {
        "currency": "EGP" if scale != 1 else tv.get("currency", "EGP"),
        "periodEnd": end.isoformat(),
        "periodMonths": 12,
        "consolidated": True,
    }
    if "netIncome" not in drop:
        entry["netIncome"] = income[end]
    if end in equity:
        entry["equity"] = equity[end]
    elif parent_equity:
        entry["equity"] = parent_equity
    if end in revenue:
        entry["revenue"] = revenue[end]
    if scale != 1:
        entry["convertedFromUsd"] = fx
    # Traded in another currency than it reports in (EGBE, TRTO trade in
    # US dollars): the app can't turn the market cap into a share count.
    if (tv.get("trading", entry["currency"]) != entry["currency"]
            and tv.get("shares")):
        entry["shares"] = round(tv["shares"])
    # The same trailing twelve months a year earlier, for growth.
    ago = year_before(end)
    if "netIncome" in entry and ago in income:
        entry["netIncomeYearAgo"] = income[ago]
    if "revenue" in entry and ago in revenue:
        entry["revenueYearAgo"] = revenue[ago]

    # The yearly figures below come from a slow endpoint (6-30 s a call), so
    # it is only asked for stocks the live feed lacks figures for: a share
    # count (no market cap, and then none of its other figures either), or
    # debt. The live feed covers the rest.
    needs_shares = not tv.get("has_cap")
    if not needs_shares and tv.get("has_debt"):
        return entry
    # When the yearly figures give no share count (the endpoint fails for
    # some fiscal-year companies, e.g. TWSA), fall back on Mubasher's live
    # P/E and P/B.
    fallback = (shares_from_ratios(fin, income[end], equity.get(end),
                                   tv.get("price"))
                if needs_shares else None)

    def done(entry):
        if fallback and "shares" not in entry:
            entry["shares"] = fallback
        return entry

    # Yearly figures only change with a new statement: reuse what the last
    # run found for this period.
    if (prev and prev.get("source") == SOURCE % symbol
            and prev.get("yearlyChecked") == entry["periodEnd"] and not REFRESH):
        for k in ("dividendPerShare", "shares", "totalDebt", "yearlyChecked"):
            if k in prev:
                entry[k] = prev[k]
        return done(entry)
    if time.monotonic() > SLOW_DEADLINE:
        return done(entry)

    # (The ratios endpoint errors on short ranges, hence ten years.)
    # Yearly per-share figures: dividend, and the share count when the
    # live feed can't give one (it is derived from a full year, so a bonus
    # issue since then would make it stale: the feed's count is better).
    ratios = {}
    fetched = False
    try:
        data = mubasher(
            "/companyFinancials/v2/financials/ratio-and-growth-rates",
            timeout=60, tries=1, companyId=cid, viewType="A", periodBasis="C", amountScaleEnum="ONE",
            comparativeAverage="MARKET_AVERAGE", ratioAverageBasis="MEDIAN",
            periods="All", **{"from": today.year - 10, "to": today.year})
        for section in data:
            for row in section.get("values", []):
                ratios[row.get("name")] = row.get("values") or []
        fetched = True
    except Exception as e:  # noqa: BLE001 - optional figures
        log("  ratios failed for %s: %s" % (cid, e))
    years = [int(y) for y in ratios.get("Calendar Year", []) if str(y).isdigit()]
    by_year = {name: dict(zip(years, (num(v) for v in vals)))
               for name, vals in ratios.items() if name != "Calendar Year"}

    if years:
        latest = max(years)
        if needs_shares:
            dps = by_year.get("Dividend Per Share", {}).get(latest)
            if dps is not None and dps >= 0:
                entry["dividendPerShare"] = dps * scale
            shares = share_count(latest, years, by_year, income, equity)
            if shares:
                entry["shares"] = round(shares)
        # Year-end borrowings; the app divides them by the latest equity.
        debt = by_year.get("Total Debt", {}).get(latest)
        debt = debt * scale if debt is not None else None
        if (debt is not None and debt >= 0
                and (today - dt.date(latest, 12, 31)).days <= 365 * MAX_AGE_YEARS):
            entry["totalDebt"] = debt
    if fetched:
        # Marks the yearly figures as looked up for this period, so later
        # runs reuse them (or their absence) instead of asking again.
        entry["yearlyChecked"] = entry["periodEnd"]
    return done(entry)


def year_before(d):
    """The same quarter end a year earlier (quarter ends are never Feb 29)."""
    return d.replace(year=d.year - 1)


REJECT = "reject"
# Our symbol -> Mubasher's, where they differ.
RENAMED = {"AIH": "AIHC"}
# A second listing of a company's shares -> the company's main symbol.
SHARE_CLASSES = {"FAITA": "FAIT", "VLMRA": "VLMR"}
AGREE = (0.6, 1.6)
# Net income per share against the feed's EPS: outside this, a unit mix-up.
UNITS = (1 / 25, 50)


def suspect(fin, net_income, equity, tv, fx=None):
    """Which figures look wrong: a set that may hold "equity" (drop it) and
    "usd" (the statements are in US dollars), or REJECT for the company.

    * Equity / net income must equal P/E / P/B (the price cancels out).
      When it doesn't, the total equity holds minority interests that the
      per-share book value leaves out (NAPR, TMGH), so it is dropped rather
      than give a wrong P/B and ROE.
    * Units, against the live feed's EPS (used only for this check: the
      published earnings are Mubasher's, however much the two disagree,
      as for DAPH or OFH): about the USD/EGP rate off means statements in
      dollars (ORAS, EGSA, SAIB); within [UNITS] is the same currency and
      unit; anything further (1000x) is a unit mix-up.
    * Without the feed's EPS, Mubasher's own P/E and P/B at the live price
      and share count: none at all means Mubasher can't value it either."""
    pe, pb = num(fin.get("pe_Ratio")), num(fin.get("pb_Ratio"))
    bad = set()
    if pe and pb and equity and net_income:
        if not 0.8 < (equity / net_income) / (pe / pb) < 1.25:
            bad.add("equity")
    shares, feed_eps = tv.get("shares"), tv.get("eps")
    if shares and feed_eps and net_income:
        r = abs(net_income / shares) / abs(feed_eps)
        if fx and tv.get("currency", "EGP") == "EGP" and 0.5 < r * fx < 2:
            return bad | {"usd"}
        if UNITS[0] < r < UNITS[1]:
            return bad
        return REJECT

    if pe is None and pb is None:
        return REJECT
    price = tv.get("price")
    if not price or not shares or tv.get("trading") != tv.get("currency"):
        return bad
    r_income = (net_income / shares) / (price / pe) if pe else None
    r_equity = ((equity / shares) / (price / pb)
                if pb and equity and "equity" not in bad else None)
    known = [r for r in (r_income, r_equity) if r is not None]
    if any(not 0.1 < r < 10 for r in known):
        return REJECT
    if r_income and r_equity and 0.8 < r_income / r_equity < 1.25:
        return bad
    if r_income is not None and not AGREE[0] < r_income < AGREE[1]:
        return REJECT
    if r_equity is not None and not AGREE[0] < r_equity < AGREE[1]:
        bad.add("equity")
    return bad


def shares_from_ratios(fin, income, equity, price):
    """Shares from Mubasher's live P/E and P/B at today's price: income /
    (price / P/E), and equity / (price / P/B). Used only when the two agree
    within 10% (they don't when the equity includes minority interests or
    the ratios are for another period), and rounded to the nearest 100k
    since the ratios may be a day older than the price."""
    pe, pb = num(fin.get("pe_Ratio")), num(fin.get("pb_Ratio"))
    if not (pe and pb and price and income and equity) or pe <= 0 or pb <= 0:
        return None
    by_income, by_equity = income * pe / price, equity * pb / price
    if by_income <= 0 or abs(by_income / by_equity - 1) > 0.1:
        return None
    return int(round((by_income + by_equity) / 2, -5))


def share_count(latest, years, by_year, income, equity):
    """Shares from the latest full year: net income / EPS.

    Not equity / BVPS: Mubasher's total equity includes minority interests
    that its BVPS leaves out, which overcounts (NAPR 2025: 268M that way,
    against the 211.7M its IPO prospectus gives and income / EPS matches).
    BVPS is only the fallback. Per-share figures under 0.05 are skipped:
    their 2-decimal rounding is too coarse."""
    for y in sorted(years, reverse=True):
        q4 = dt.date(y, 12, 31)
        for name, amounts in (("EPS", income), ("BVPS", equity)):
            per_share = by_year.get(name, {}).get(y)
            if not per_share or abs(per_share) < 0.05 or q4 not in amounts:
                continue
            if name == "BVPS" and not clean_equity(y, by_year, income, equity):
                continue
            shares = amounts[q4] / per_share
            if shares > 0:
                return shares
    return None


def clean_equity(y, by_year, income, equity):
    """Year y's equity / income matches its P/E / P/B, so the equity has
    no minority interests the BVPS leaves out (see [suspect])."""
    q4 = dt.date(y, 12, 31)
    pe = by_year.get("P/E Ratio (x)", {}).get(y)
    pb = by_year.get("P/B Ratio (x)", {}).get(y)
    ni, eq = income.get(q4), equity.get(q4)
    return bool(pe and pb and ni and eq
                and 0.8 < (eq / ni) / (pe / pb) < 1.25)


def same(a, b):
    """Equal apart from the date the entry was written."""
    strip = lambda e: {k: v for k, v in e.items() if k != "reviewedAt"}
    return strip(a) == strip(b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated symbols")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--refresh", action="store_true",
                    help="fetch yearly figures again, not reusing the file's")
    args = ap.parse_args()
    global REFRESH
    REFRESH = args.refresh

    today = dt.date.today()
    with open(OUT, encoding="utf-8") as f:
        current = json.load(f)
    old = current.get("companies", {})

    ids = {r["symbol"]: r["id"]
           for r in mubasher("/lookup/companyProfiles", page=0, size=1000)
           if r.get("symbol")}
    for ours, theirs in RENAMED.items():
        if theirs in ids and ours not in ids:
            ids[ours] = ids.pop(theirs)
    if args.only:
        wanted = {s.strip().upper() for s in args.only.split(",")}
        ids = {s: i for s, i in ids.items() if s in wanted}
    tv = tradingview()
    fx = usd_egp()

    done = [0]

    def fetch(item):
        symbol, cid = item
        try:
            result = symbol, figures(symbol, cid, today, tv.get(symbol, {}),
                                     old.get(symbol), fx), None
        except Exception as e:  # noqa: BLE001
            result = symbol, None, e
        done[0] += 1
        if done[0] % 25 == 0:
            log("... %d/%d" % (done[0], len(ids)))
        return result

    new = dict(old)
    ok = failed = changed = 0
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(fetch, sorted(ids.items())))
    for n, (symbol, entry, error) in enumerate(results, 1):
        if error is not None:
            failed += 1
            log("%3d %-6s failed: %s" % (n, symbol, error))
            continue
        ok += 1
        prev = old.get(symbol)
        if entry == REJECT:
            log("%3d %-6s rejected: figures disagree with Mubasher's ratios"
                % (n, symbol))
            if prev and prev.get("source") == SOURCE % symbol:
                del new[symbol]
                changed += 1
            continue
        if entry is None:
            continue
        if prev and prev.get("periodEnd", "") > entry["periodEnd"]:
            continue  # never go back to an older period
        entry["source"] = SOURCE % symbol
        entry["reviewedAt"] = today.isoformat()
        if prev and same(prev, entry):
            continue
        new[symbol] = entry
        changed += 1
        log("%3d %-6s %s  net income %s" % (n, symbol, entry["periodEnd"],
                                             entry.get("netIncome")))

    # A second share class has its company's figures. Earnings per share
    # are over both classes' shares: TradingView gives each class's own
    # count (FAIT 226M + FAITA 412M) or, when they match, the company's
    # (VLMR, VLMRA 831M each).
    for line, company in SHARE_CLASSES.items():
        if company not in new or (args.only and line not in wanted):
            continue
        counts = {tv.get(s, {}).get("shares") for s in (line, company)}
        if None in counts or 0 in counts:
            continue
        total = round(counts.pop() if len(counts) == 1 else sum(counts))
        for symbol, base in ((company, new[company]), (line, new[company])):
            entry = dict(base, shares=total)
            if old.get(symbol) != entry:
                new[symbol] = entry
                changed += 1
                log("    %-6s %s shares over both classes"
                    % (symbol, format(total, ",")))

    total = ok + failed
    log("done: %d ok, %d failed, %d changed" % (ok, failed, changed))
    if total and ok / total < MIN_SUCCESS:
        log("too many failures: nothing written")
        return 1
    if not changed:
        log("no changes")
        return 0
    if args.dry_run:
        return 0
    out = {"version": current.get("version", 1),
           "updated": today.isoformat(),
           "companies": dict(sorted(new.items()))}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
