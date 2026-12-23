[FoMo](../../README.md) / Local desktop

# Run the desk

From a checkout, install `python -m pip install -e ".[ui,validation]"` then run `python -m uvicorn fomo_ui.app:app --host 127.0.0.1 --port 8000`. Open [the app](http://127.0.0.1:8000) or its [API schema](http://127.0.0.1:8000/docs).

**Offline check** — In the P&L workspace, upload [daily_close.csv](../../examples/daily_close.csv) as a daily close. Expect 90 USD of economic P&L and zero net residual. The gross residual is 4 USD.

![Trade-level residuals from the example daily close](../../docs/images/plots/close.png)

This import checks the supplied marks and contributions. It cannot reconstruct missing market snapshots.

Use the two offline challenges to investigate cashflows or price differences. For a live trade, check source, quote coverage and warnings before interpreting the price. Incomplete chains can prevent calibration. The [synthetic example](../../examples/desk.py) is reproducible without a vendor connection.

Local SQLite files default to `~/.fomo`. Set `FOMO_DATA_DIR` before startup to choose another writable directory. A new directory starts with an empty book. Older databases under an editor directory are left untouched. Back up existing data before testing a migration.

Use one worker on loopback. This build assumes one trusted local user. There is no public authentication or tenant isolation.
