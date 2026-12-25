#!/usr/bin/env python3
"""Refresh names.json: each EGX company's Arabic name on Mubasher, by symbol.

The app finds a stock's news by looking for its name in Mubasher's Arabic
headlines, and those headlines use Mubasher's own short names ("توسع
للتخصيم", "ايبيكو", "المطورون العرب القابضة"). TradingView, the app's
other source of Arabic names, lacks a third of them and keeps some
companies' former names, so this file gives the app Mubasher's.

Safety rules, so a bad run can never make the published file worse:
  * a name without Arabic letters is left out;
  * a symbol missing from this run keeps its previous name;
  * when Mubasher's company list can't be read, nothing is written and
    the script exits non-zero, so GitHub emails the owner.

Usage:
    python3 scripts/update_names.py [--dry-run]
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from update_fundamentals import HEADERS, http_json, log  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "names.json")
# The Arabic site's API answers in Arabic when asked to; the English one
# (used for the other files) only has English names.
URL = ("https://www.mubasher.info/api/v1/tadawuly/lookup/companyProfiles"
       "?page=0&size=1000")
ARABIC = re.compile("[\u0600-\u06FF]")


def fetch():
    headers = dict(HEADERS, **{"Accept-Language": "ar",
                               "Referer": "https://www.mubasher.info/"})
    res = http_json(URL, headers=headers)
    rows = res.get("data")
    if not isinstance(rows, list):
        raise ValueError("no data: %s" % res.get("message"))
    return {r["symbol"]: " ".join(r["companyName"].split())
            for r in rows
            if r.get("symbol") and ARABIC.search(r.get("companyName") or "")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    current = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            current = json.load(f)
    old = current.get("names", {})

    try:
        listed = fetch()
    except Exception as e:  # noqa: BLE001
        log("company list failed: %s" % e)
        return 1
    if not listed:
        log("company list has no Arabic names: nothing written")
        return 1

    new = {**old, **listed}
    log("%d names (%d listed now)" % (len(new), len(listed)))
    if new == old:
        log("no changes")
        return 0
    if args.dry_run:
        return 0
    out = {"version": 1,
           "updated": dt.date.today().isoformat(),
           "source": "https://www.mubasher.info/countries/eg/companies",
           "names": dict(sorted(new.items()))}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
