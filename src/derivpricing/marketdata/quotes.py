"""Spot, futures, and option-chain quote loading."""
import time

import pandas as pd

try:
    import yfinance as yf
except ModuleNotFoundError:
    yf = None  # Optional desktop source, unused by the hosted desk.

from derivpricing.marketdata.quality import clean_option_chain_with_funnel


class YahooFinanceQuotes:
    @staticmethod
    def get_stock_price(ticker: str) -> float:
        stock = yf.Ticker(ticker)
        return stock.fast_info.last_price

    @staticmethod
    def get_stock_observation(ticker: str) -> dict:
        stock = yf.Ticker(ticker)
        price = float(stock.fast_info.last_price)
        timestamp = None
        try:
            raw = stock.info.get("regularMarketTime")
            if raw is not None:
                timestamp = pd.Timestamp(float(raw), unit="s", tz="UTC")
        except Exception:
            timestamp = None
        return {
            "price": price,
            "observation_timestamp": timestamp.isoformat() if timestamp else None,
            "source": "Yahoo Finance fast info",
        }

    @staticmethod
    def get_futures_price(ticker: str) -> float:
        future = yf.Ticker(ticker)
        return future.fast_info.last_price

    @staticmethod
    def get_dividend_yield(ticker: str) -> float:
        """Return Yahoo's continuous yield, or raise when it is unavailable."""
        info = yf.Ticker(ticker).info
        trailing = info.get("trailingAnnualDividendRate")
        price = info.get("currentPrice") or info.get("regularMarketPrice")
        if trailing is not None and price is not None and float(price) > 0:
            yield_value = float(trailing) / float(price)
        else:
            raw_yield = info.get("dividendYield")
            if raw_yield is None:
                raise ValueError(
                    f"Dividend yield is unavailable for {ticker}; "
                    "pass dividend_yield explicitly, including 0.0 when zero is confirmed."
                )
            # Yahoo/yfinance reports this field in percentage points.
            yield_value = float(raw_yield) / 100.0
        if not pd.notna(yield_value) or yield_value < 0:
            raise ValueError(f"Invalid dividend yield returned for {ticker}")
        return yield_value
    
    @staticmethod
    def clean_option_chain(df, as_of):
        clean, _ = clean_option_chain_with_funnel(df, as_of)
        return clean.reset_index(drop=True)
    
    @staticmethod
    def get_option_chain(ticker: str) -> dict:
        option = yf.Ticker(ticker)
        chain = option.option_chain()
        # return pd.DataFrame(chain.calls),pd.DataFrame(chain.puts)
        calls = YahooFinanceQuotes.clean_option_chain(
            pd.DataFrame(chain.calls), pd.Timestamp.today()
        )
        puts = YahooFinanceQuotes.clean_option_chain(
            pd.DataFrame(chain.puts), pd.Timestamp.today()
        )
        return calls, puts

    @staticmethod
    def get_dividend_calendar(ticker: str) -> dict:
        """Return {ex_date: cash dividend per share} for Yahoo-listed dividends."""
        stock = yf.Ticker(ticker)
        dividends = {
            date.date().isoformat(): float(amount)
            for date, amount in stock.get_dividends().dropna().items()
        }

        if hasattr(stock, "get_corporate_actions"):
            events = stock.get_corporate_actions()
            if not events.empty:
                is_dividend = events["Type"].str.contains("dividend", case=False, na=False)
                for date, amount in events.loc[is_dividend, "Amount"].items():
                    ex_date = pd.Timestamp(date).date().isoformat()
                    dividends.setdefault(ex_date, float(amount) if pd.notna(amount) else None)
        else:
            # Older yfinance versions may report an upcoming ex-date without an amount.
            calendar = stock.calendar
            if isinstance(calendar, pd.DataFrame):
                calendar = calendar.iloc[:, 0].to_dict() if not calendar.empty else {}
            ex_date = (calendar or {}).get("Ex-Dividend Date")
            if pd.notna(ex_date):
                dividends.setdefault(pd.Timestamp(ex_date).date().isoformat(), None)

        return dict(sorted(dividends.items()))

    @staticmethod
    def get_dividend_market_data(ticker: str) -> dict:
        stock = yf.Ticker(ticker)
        try:
            info = stock.info
        except Exception:
            info = {}
        try:
            calendar = YahooFinanceQuotes.get_dividend_calendar(ticker)
        except Exception:
            calendar = {}
        trailing = info.get("trailingAnnualDividendRate")
        price = info.get("currentPrice") or info.get("regularMarketPrice")
        trailing_rate = None
        trailing_yield = None
        if trailing is not None:
            trailing_rate = float(trailing)
            if price is not None and float(price) > 0:
                trailing_yield = trailing_rate / float(price)
        if trailing_yield is None:
            trailing_yield = YahooFinanceQuotes.get_dividend_yield(ticker)
        raw_time = info.get("regularMarketTime")
        try:
            split_dates = [
                pd.Timestamp(item).date().isoformat()
                for item in stock.splits.dropna().index
            ]
        except Exception:
            split_dates = []
        timestamp = (
            pd.Timestamp(float(raw_time), unit="s", tz="UTC").isoformat()
            if raw_time is not None
            else None
        )
        return {
            "calendar": calendar,
            "trailing_annual_dividend": trailing_rate,
            "trailing_annual_dividend_yield": trailing_yield,
            "observation_timestamp": timestamp,
            "source": "Yahoo Finance dividends and corporate actions",
            "adjustment": "Vendor history; split adjustment convention is provider-dependent.",
            "split_dates": split_dates,
        }

    @staticmethod
    def get_full_options_chain(ticker, max_expiries=20, as_of=None) -> pd.DataFrame:
        symbol = str(ticker).strip().upper()
        ticker = yf.Ticker(symbol)
        expirations = ticker.options
        if not expirations:
            print(f"No options data found for {ticker}")
            return pd.DataFrame()

        # Optional: Limit to the first N expiration dates to avoid rate limiting
        if expirations:
            expirations = expirations[:max_expiries]

        all_chains = []

        # 2. Loop through each expiration date
        for exp_date in expirations:
            chain = ticker.option_chain(exp_date)

            # Extract calls and puts DataFrames
            calls = chain.calls.copy()
            puts = chain.puts.copy()

            # Add identifying columns before merging
            calls["optionType"] = "call"
            puts["optionType"] = "put"

            combined = pd.concat([calls, puts], ignore_index=True)
            combined["expirationDate"] = exp_date
            combined["underlyingSymbol"] = symbol

            all_chains.append(combined)

            # Brief pause to prevent Yahoo Finance from blocking your IP
            time.sleep(0.5)

        
        master_df = pd.concat(all_chains, ignore_index=True)
        raw_df = master_df.copy(deep=True)
        full_clean_df = YahooFinanceQuotes.clean_option_chain(
            raw_df,
            pd.Timestamp.today() if as_of is None else as_of,
        )
        # lastTradeDate identifies the last transaction, not the age of the
        # current bid/ask.  Filtering to its latest date can therefore remove
        # every usable quote while retaining only rows with no executable market.
        # Apply the financial quote checks to all vendor rows and retain warnings
        # such as wide_spread without discarding quotes based on trade recency.
        clean_snapshot = full_clean_df.copy(deep=True)
        clean_snapshot.attrs = {}
        full_clean_df.attrs["raw_option_chain"] = raw_df
        full_clean_df.attrs["clean_option_chain"] = clean_snapshot
        full_clean_df.attrs["quote_funnel"] = full_clean_df.attrs.get(
            "quote_funnel", clean_snapshot.attrs.get("quote_funnel")
        )
        return full_clean_df