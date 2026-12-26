# egx-data

Financial figures for Egyptian Exchange stocks. The EGX Market app downloads `fundamentals.json` from here and uses it to fill the gaps in the live market feed (EPS, P/E, ROE and earnings growth come only from here; book value, P/B and dividend yield where the feed has none).

## How it is kept up to date

A GitHub Action (`.github/workflows/update.yml`) runs `scripts/update_fundamentals.py` every day. The script reads each company's latest figures from Mubasher and commits the file only when a figure has changed:

- trailing-twelve-month net income (`periodMonths: 12`), equity and revenue, at the latest quarter Mubasher has, and the same net income and revenue a year earlier (`netIncomeYearAgo`, `revenueYearAgo`) for growth;
- for stocks the live feed has no market cap for: a share count and the last yearly dividend per share; for stocks it has no debt/equity for: the last year-end total debt. These come from a slow Mubasher endpoint, so they are fetched once per new period (`yearlyChecked`), and for at most 15 minutes per run.

Amounts are in full Egyptian pounds. Statements Mubasher gives in US dollars (ORAS, EGSA, SAIB…) are converted at the day's USD/EGP rate, recorded in `convertedFromUsd`. Stocks that trade in dollars (EGBE, TRTO) get a share count, and a second share class (FAITA, VLMRA) gets its company's figures with the shares of both classes.

The app takes earnings (EPS, P/E, ROE, earnings growth) from this file only. TradingView's EPS is used here just to check units: net income per share about the exchange rate away from it means dollar statements, and more than 50 times away a unit mix-up, and the company is skipped. Without TradingView's EPS, a company is skipped when Mubasher can't value it itself (no P/E or P/B) or its figures don't match Mubasher's own P/E and P/B at the live price. If Mubasher fails for a company, its previous entry is kept. An entry is never replaced by figures for an older period. If most companies fail, nothing is written and the run fails, and GitHub emails the repository owner.

The same job writes `names.json` (each company's Arabic name on Mubasher, which the app matches news headlines against) with `scripts/update_names.py`, and `logos.json` with `scripts/update_logos.py`.

The same job runs `scripts/update_indices.py`, which writes `indices.json`: the stocks in each index (EGX30, EGX70, EGX100, EGX33 Shariah), for the app's index pages. A list whose size is far from the index's is not published (Mubasher's EGX35-LV list currently has about 54 stocks, so it is left out), EGX30 stocks are removed from EGX70, and a list Mubasher fails for keeps its previous version.

`ai_summaries.json` holds a short AI summary of each stock, in Arabic and English, that the app shows on the stock's AI tab. It is not written here: a workflow in the app's repository (`.github/workflows/ai_summaries.yml`, running `tool/ai_summaries.dart`) builds it after the close, Sunday to Thursday, from the same figures the app shows, and commits it to this repository. One Gemini request per stock that has a new trading session serves every user. If a request fails, that stock keeps its previous summary.

Run them by hand:

```sh
python3 scripts/update_fundamentals.py --only COMI,SUGR --dry-run
python3 scripts/update_fundamentals.py
python3 scripts/update_indices.py --dry-run
```

Or start it from the repository's **Actions** tab with **Run workflow**.
