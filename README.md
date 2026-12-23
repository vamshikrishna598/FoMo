# FoMo closing snapshots

Source credit belongs to post-no-preference on DoltHub for the
[option_chain](https://www.dolthub.com/repositories/post-no-preference/options)
and [ohlcv](https://www.dolthub.com/repositories/post-no-preference/stocks)
tables. FoMo selects seven symbols, filters out-of-the-money contracts and
recalculates midpoint implied volatilities and SVI fits. Discount rates are
interpolated from US Treasury daily par yields. Dividend yields are assumed zero.

The adapted dataset is shared under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
The source covers selected contracts only. The date is the historical valuation
date and prices may differ from execution prices. No warranty is provided.
