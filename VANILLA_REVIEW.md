# Pricing validation checklist • 30 December 2026

- [x] Hold out the full target strike, both sides, across five sessions.
- [x] Separate daily observations from executions with contemporaneous underlying marks.
- [x] Reprice eligible SPY fills and flag opposite-side calibration.
- [x] Check individual trade errors, weighted error and bid–ask coverage separately.
- [ ] Capture five complete sessions of SPY trade-time inputs and validate on new dates.
- [ ] Source timestamped NIFTY trades and nearby option books. Keep daily last sales unverified.
- [ ] Investigate call/put carry differences with independent forward and dividend inputs.
- [ ] Review binary underpricing and basket timing, then barrier, variance and lookback coverage.
- [ ] Verify volatility surfaces, scenario risks, P&L reconciliation and snapshot reliability before strategy development.

## How to reproduce

Run `python -m hosted.vanilla_replay 2026-12-29 2027-01-29 736` in the
publisher environment with development dependencies installed. Change the session date
to one within the free ChartExchange option flow window. The endpoint can roll off
or change. The dashboard ships the dated summary in hosted/vanilla_history.json.
The publisher runs separately from the web worker and retains the regular snapshot
when executions cannot be matched. No new service, account or token is required.

SPY uses up to 25 recent prints per contract. Keep qualifying single-leg fills during
the stock session, with the underlying mark supplied alongside each print. Interpolate
in log strike between two independent American tree IVs. Each quote uses its own spot
and time. Require earlier quotes within 60 seconds, ask at most 1.02 times bid,
and prefer same-side brackets. Nearby SPY peer strikes are 730–735, 737–742, 725 and 745.
Exclude both 736 sides. Assume zero dividend and use the previous available Treasury
curve. Bid–ask comparisons use the target execution's book after pricing only.
Aggregate by contract count. One execution can account for several contracts.
The archive stores summaries and the latest matched inputs, not the full tape.
The free window excluded December 23 and 30. Rechecking a historical URL after
rolloff may return no data. This sample informed the method and is in-sample.

NIFTY uses hosted.public_sources.nifty with strike 25250 and expiry 2027-01-25.
Peer strikes 25200 and 25300 supply parity and IV at an assumed 6% INR rate.
The NSE daily archive has no execution timestamps. The event adapter accepts
pre-grouped same-session, same-expiry books with ms, k, side, bid and ask.
It requires both call and put observations within one second of one another.
A timestamped provider is still needed.

## SPY call and put IV adjustment

For a missing same-side bracket, estimate the call IV minus put IV from other
strikes of the same expiry. Use a rolling 30-minute window before the execution.
Keep the latest pair per strike whose legs are at most 60 seconds apart.
Reprice each leg using its own spot, remaining time, rate and the American tree.
Take the median across strikes. Add this difference to put IVs when pricing calls
and subtract it from call IVs when pricing puts. Leave same-side IVs unchanged.
This is an empirical adjustment. It cannot isolate funding, dividends or microstructure.

The two pricing quotes still have a 60-second maximum age. If the initial peer
sample contains no usable pair, retrieve at most one additional public page per
peer for the adjustment only. For opening fills use the earliest page, otherwise
the second most recent page. A missing adjustment is flagged and left in the totals.
No target price, bid, ask, direction of price error or fitted target IV enters the fit.

Across the same 40 sampled 736 executions on December 24, 28 and 29, 18 used the
same side and 22 used adjusted quotes. Absolute percentage error averaged 0.247%
versus 0.989% before. 32 were inside the displayed spread versus 16 before.
All 40 met 1.5% versus 27 before. This is an in-sample diagnostic.
