# December 2026 DJX capture

The two UTC schedules overlap around midday to fit GitHub runner time limits.
The New York allowlist in djx.py is authoritative. Only Dec 31 and Jan 4-7
are eligible. Jobs can start late. The free, delayed feeds are sampled
and may be cached or unavailable. No response is assumed to be a full tape.
Use Python 3.11+ and OpenSSL 3. No Render worker, API key or broker login.

* Public.com DIA Jan 15, 2027 option chain. Snapshot times come from buy
  and sell, not the last transaction. They do not prove an executable NBBO.
* OptionCharts DJX 505 call and 500 put. Polls capture the latest reported
  trade for each contract. Repeated identical prints at the same second
  collapse to one. The same timestamp and different price may be a correction.
* Sina DIA and .DJI minutes. Use bar ends and never match a forming bar.
* Data may arrive after the event. The report uses source times, not retrieval
  times. These are research observations, not live trading signals.

Each run retains an encrypted artifact for 30 days. Download and extract
the two artifact ZIPs for each session. From a private directory run
`python /path/to/capture/read_study.py /private/FoMo_DJX_Reader.pem *.cms`.
Never upload the reader key or the extracted data. The reader combines
overlaps and writes one JSON per day without replacing previous results.
The files include both matched and unmatched trades, chain data and levels.
Raw archives also contain retrieval times and request status. A match
requires prior DIA and Dow bars plus two-sided DIA call and put quotes
around approximate moneyness, no more than 60 seconds old. Recheck exact
dividend-adjusted bracketing in the valuation step. No sales or stale inputs
are gaps, never model passes. A time match is not a valuation.
