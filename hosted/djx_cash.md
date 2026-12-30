# DJX seasonal cash and intraday replay

This research module is independent of the production EOD collector. It takes
market inputs in memory. It needs no credentials, persistent disk or data feed
inside a Render request. It does not start a live recorder.

Use matched_replay with one timezone-aware DJX execution timestamp at a time.
Pass observations keyed by Dow (unscaled index), DIA (shares), and tuples of
(expiry date, DIA strike, lower-case call or put). Each series contains
(timestamp, value) pairs. For options the value is (bid, ask). Use the source
quote time or completed bar end, never retrieval time or last sale time for
a quote. The backward join excludes data older than 60 seconds, and requires
both sides at all bracketing strikes. The prior is a tuple of observation time,
stock spots by symbol, risk-free rate, 30 annualized volatilities and a 30 by
30 correlation matrix in DOW order. It must precede the execution. Relative
component weights are held fixed intraday. Compare the returned price with
the sale only after calibration.

For offline closing studies use replay with a dict of per-symbol chains
(expiry, strike, side, bid, ask), a 30 by 60 array of adjusted log returns
and an ex-date schedule of lists of (date, amount per share). The escrowed
cash approximation uses ex-date drops for American exercise and DJX forwards.
DIA and the Dow stocks have separate distributions. Validate schedule coverage
and announcement dates before supplying it. Update the divisor guard for any
index change. A frozen calibration changes spot and clock only.

The Dec 17, 18, 21, 22 and 29 2026 study held Jan 15 2027 505C and 500P fixed.
Stock drops were CSCO Jan 4 0.42, JPM Jan 6 1.65 and AXP Jan 8 0.95.
DIA Dec 18 and Jan 15 projections used prior-year amounts 1.04445 and 0.17862.
Prices used FRED DJIA, Treasury one-month yields, StockAnalysis histories,
DoltHub option_chain quotes and the existing same-day stock book fallback.
Dec 22 used Jan 8 and Jan 22 DIA total variance interpolation and up to
seven-day offsets for components. All ten results are EOD. The Dec 29 put
sensitivity used the 15:26 ET start-labelled Sina Dow and DIA bars and
OptionCharts last trade time, with EOD calibration. This uses later data
and cannot be treated as an executable backtest.
