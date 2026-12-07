# egx-data

Financial-statement figures for Egyptian Exchange stocks that the live market feed has no figures for. The EGX Market app downloads `fundamentals.json` from here and uses it to fill those gaps.

Each entry is read from the company's published financial statements and checked by hand before it is added. Amounts are in full currency units. Interim results are scaled to a full year in the app.

Entries are added with the app's `tool/fundamentals.dart extract` command; see `docs/statement-figures.md` in the app's repository.
