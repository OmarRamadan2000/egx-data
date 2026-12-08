#!/usr/bin/env python3
"""Refresh indices.json: which stocks make up each EGX index, from Mubasher.

The app shows these lists on each index's page. Index members change at the
exchange's reviews (EGX70/EGX100 four times a year), so the job runs daily
and the file only changes when a list does.

Safety rules, so a bad run can never make the published file worse:
  * a list whose size is far from the index's (Mubasher sometimes keeps
    stale members; its EGX35-LV list has ~54) is not published, and the
    previous one is kept;
  * an index Mubasher fails for keeps its previous list;
  * when every index fails, nothing is written and the script exits
    non-zero, so GitHub emails the owner.

Usage:
    python3 scripts/update_indices.py [--dry-run]
"""
import argparse
import datetime as dt
import json
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from update_fundamentals import http_json, log  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "indices.json")
URL = ("https://english.mubasher.info/api/v1/tadawuly/marketIndex/EGX/"
       "constituents/%s")

# The app's index symbol -> (Mubasher's index name, members it should have).
INDICES = {
    "EGX30": ("EGX30", 30),
    "EGX70": ("EGX70 EWI", 70),
    "EGX100": ("EGX100 EWI", 100),
    "EGX35LV": ("EGX35-LV", 35),
    "SHARIAH": ("SHARIAH", 33),
}
# Allowed distance from the expected size: a few companies list two share
# lines (EGP and USD), and the exchange can add or drop one at a review.
TOLERANCE = 0.1


def members(name):
    res = http_json(URL % urllib.parse.quote(name))
    rows = res.get("data")
    if not isinstance(rows, list):
        raise ValueError("no data: %s" % res.get("message"))
    return sorted({r["symbol"] for r in rows if r.get("symbol")})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    current = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            current = json.load(f)
    old = current.get("indices", {})
    new = dict(old)

    fetched = {}
    for symbol, (name, size) in INDICES.items():
        try:
            fetched[symbol] = members(name)
        except Exception as e:  # noqa: BLE001
            log("%-8s failed: %s" % (symbol, e))
    # EGX70 is by definition the 70 after EGX30: drop any EGX30 stock
    # Mubasher still lists in it.
    if "EGX70" in fetched and "EGX30" in fetched:
        fetched["EGX70"] = [s for s in fetched["EGX70"]
                            if s not in set(fetched["EGX30"])]

    for symbol, (name, size) in INDICES.items():
        got = fetched.get(symbol)
        if got is None:
            continue
        if abs(len(got) - size) > size * TOLERANCE:
            log("%-8s skipped: %d members, expected about %d"
                % (symbol, len(got), size))
            continue
        if old.get(symbol) != got:
            log("%-8s %d members%s" % (symbol, len(got),
                                       "" if symbol in old else " (new)"))
        new[symbol] = got

    if not fetched:
        log("every index failed: nothing written")
        return 1
    if new == old:
        log("no changes")
        return 0
    if args.dry_run:
        return 0
    out = {"version": 1,
           "updated": dt.date.today().isoformat(),
           "source": "https://english.mubasher.info/markets/EGX/indices",
           "indices": dict(sorted(new.items()))}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
