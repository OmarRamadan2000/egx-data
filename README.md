# egx-data

Financial figures for Egyptian Exchange stocks. The EGX Market app downloads `fundamentals.json` from here and uses it to fill the gaps in the live market feed (EPS, book value, P/E, P/B, ROE, dividend yield).

## How it is kept up to date

A GitHub Action (`.github/workflows/update.yml`) runs `scripts/update_fundamentals.py` every day. The script reads each company's latest figures from Mubasher and commits the file only when a figure has changed:

- trailing-twelve-month net income (`periodMonths: 12`), equity and revenue, at the latest quarter Mubasher has;
- for stocks the live feed has no market cap for: a share count and the last yearly dividend per share. These come from a slow Mubasher endpoint, so they are fetched once per new period, and for at most 15 minutes per run.

Amounts are in full currency units. A company is skipped when Mubasher can't value it itself (no P/E or P/B, usually because it reports in another currency), or when its figures don't match Mubasher's own P/E and P/B at the live price. If Mubasher fails for a company, its previous entry is kept. An entry is never replaced by figures for an older period. If most companies fail, nothing is written and the run fails, and GitHub emails the repository owner.

Run it by hand:

```sh
python3 scripts/update_fundamentals.py --only COMI,SUGR --dry-run
python3 scripts/update_fundamentals.py
```

Or start it from the repository's **Actions** tab with **Run workflow**.
