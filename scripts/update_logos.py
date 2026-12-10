#!/usr/bin/env python3
"""Refresh logos.json: each EGX company's logo URL on Mubasher, by symbol.

The app shows these logos beside stocks. Mubasher's API refuses requests
without a browser Referer, so phones read this file instead of the API.

Safety rules, so a bad run can never make the published file worse:
  * a logo URL that doesn't serve an image is left out (the app then
    falls back to TradingView's logo or the symbol's initials);
  * a symbol missing from this run keeps its previous URL;
  * when Mubasher's company list can't be read, nothing is written and
    the script exits non-zero, so GitHub emails the owner.

Usage:
    python3 scripts/update_logos.py [--dry-run]
"""
import argparse
import concurrent.futures
import datetime as dt
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from update_fundamentals import HEADERS, log, mubasher  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "logos.json")


def is_image(url):
    req = urllib.request.Request(url, method="HEAD", headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            return (res.status == 200 and
                    res.headers.get("Content-Type", "").startswith("image/"))
    except Exception:  # noqa: BLE001
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    current = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            current = json.load(f)
    old = current.get("logos", {})

    try:
        rows = mubasher("/lookup/companyProfiles", page=0, size=1000)
    except Exception as e:  # noqa: BLE001
        log("company list failed: %s" % e)
        return 1
    listed = {r["symbol"]: r["logoUrl"] for r in rows
              if r.get("symbol") and r.get("logoUrl")}
    if not listed:
        log("company list has no logos: nothing written")
        return 1

    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        ok = dict(zip(listed, pool.map(is_image, listed.values())))
    new = dict(old)
    for symbol, url in listed.items():
        if ok[symbol]:
            new[symbol] = url
        else:
            log("%-6s no image at %s" % (symbol, url))
    log("%d logos (%d listed, %d without an image)"
        % (len(new), len(listed), sum(not v for v in ok.values())))

    if new == old:
        log("no changes")
        return 0
    if args.dry_run:
        return 0
    out = {"version": 1,
           "updated": dt.date.today().isoformat(),
           "source": "https://english.mubasher.info/markets/EGX/stocks",
           "logos": dict(sorted(new.items()))}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
