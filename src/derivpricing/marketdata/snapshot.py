"""Timestamped market-data snapshots shared by pricing engines."""

import re
from copy import deepcopy
from datetime import datetime, timezone
from math import isfinite
from uuid import uuid4

import pandas as pd


class MarketSnapshot:
    """One consistent set of spot, rate, dividend and option-chain inputs."""

    def __init__(
        self,
        ticker,
        *,
        spot=None,
        option_chain=None,
        rate_curve=None,
        dividend_yield=None,
        as_of=None,
        data_sources=None,
        mode=None,
        snapshot_id=None,
        valuation_timestamp=None,
        retrieval_timestamp=None,
        source_timestamps=None,
        discount_curve=None,
        dividend_curve=None,
        dividend_schedule=None,
        calibration_settings=None,
        market_overrides=None,
        correlations=None,
        include_sofr=False,
    ):
        if not isinstance(ticker, str) or not ticker.strip():
            raise ValueError("ticker must be a non-empty string")

        self.ticker = ticker.strip().upper()
        self.as_of = (
            pd.Timestamp(as_of).normalize()
            if as_of is not None
            else pd.Timestamp.now(tz="UTC").normalize()
        )
        selected_mode = str(mode or "LIVE").upper()
        if selected_mode == "SCENARIO":
            selected_mode = "DEMO"
        supported_modes = {
            "LIVE",
            "LAST_KNOWN_GOOD",
            "ARCHIVED",
            "MANUAL",
            "DEMO",
        }
        if selected_mode not in supported_modes:
            raise ValueError(
                "mode must be LIVE, LAST_KNOWN_GOOD, ARCHIVED, MANUAL or DEMO"
            )
        self.mode = selected_mode
        self.snapshot_id = str(snapshot_id or uuid4().hex)
        self.valuation_timestamp = (
            str(valuation_timestamp)
            if valuation_timestamp is not None
            else (
                datetime.now(timezone.utc).isoformat()
                if self.mode == "LIVE"
                else str(self.as_of)
            )
        )
        self.retrieval_timestamp = retrieval_timestamp
        self.source_timestamps = dict(source_timestamps or {})
        self.calibration_settings = dict(calibration_settings or {})
        self.market_overrides = dict(market_overrides or {})
        self.correlation_inputs = {}
        for key, value in (correlations or {}).items():
            names = (
                tuple(key)
                if isinstance(key, tuple)
                else tuple(str(key).split("|"))
            )
            self.correlation_inputs[
                tuple(str(name).strip().upper() for name in names)
            ] = deepcopy(value)
            if isinstance(value, dict):
                self._validate_correlation_metadata(
                    {
                        **value,
                        "source": value.get("source", "archived_supplied"),
                    }
                )
        self.data_quality_warnings = []
        self.discount_curve = discount_curve
        self.dividend_curve = dividend_curve
        self._supplied_dividend_schedule = (
            list(dividend_schedule) if dividend_schedule is not None else None
        )
        complete_archived = (
            spot is not None
            and option_chain is not None
            and rate_curve is not None
            and (
                dividend_yield is not None
                or dividend_curve is not None
                or dividend_schedule is not None
            )
        )
        if (
            self.mode == "LIVE"
            and as_of is not None
            and pd.Timestamp(as_of).date() < pd.Timestamp.now(tz="UTC").date()
        ):
            if complete_archived:
                self.mode = "ARCHIVED"
            else:
                missing = [
                    name
                    for name, present in (
                        ("spot", spot is not None),
                        ("option_chain", option_chain is not None),
                        ("rates", rate_curve is not None or discount_curve is not None),
                        (
                            "dividends",
                            dividend_yield is not None
                            or dividend_curve is not None
                            or dividend_schedule is not None,
                        ),
                    )
                    if not present
                ]
                raise ValueError(
                    "Historical MarketSnapshot data is unavailable: missing "
                    + ", ".join(missing)
                    + ". Provide ARCHIVED/MANUAL complete inputs; live data is not "
                    "substituted into a historical cutoff."
                )
        if self.mode in {"LAST_KNOWN_GOOD", "ARCHIVED", "MANUAL", "DEMO"} and not complete_archived:
            if not (
                self.mode in {"LAST_KNOWN_GOOD", "ARCHIVED"}
                and discount_curve is not None
            ):
                raise ValueError(
                    f"{self.mode} snapshot requires spot, option chain, rates and "
                    "an explicit dividend assumption."
                )
        self._spot_override = None if spot is None else float(spot)
        self._chain_override = None if option_chain is None else option_chain.copy()
        self._rate_override = None if rate_curve is None else rate_curve.copy()
        self._dividend_override = (
            None if dividend_yield is None else float(dividend_yield)
        )
        self.dividend_yield = self._dividend_override
        self.data_sources = dict(data_sources or {})
        self.quote_timestamps = {}
        self.resolved_market_inputs = {}

        self._validate_dividend_yield()
        self.include_sofr = bool(include_sofr)
        self.sofr_anchor = None
        self.spot = None
        self.rates_df = None
        self.option_chain = None
        self.raw_option_chain = None
        self.clean_option_chain = None
        self.vol_engine = None
        self.vols_df = None
        self._forward_cache = {}
        self._iv_cache = {}
        self._heston_cache = None
        self._load_market_data()

    def _validate_dividend_yield(self):
        if self.dividend_yield is not None and (
            not isfinite(self.dividend_yield) or self.dividend_yield < 0
        ):
            raise ValueError("dividend_yield must be finite and nonnegative or None")

    def _load_market_data(self):
        from derivpricing.analytics.implied_vol import volEngine
        from derivpricing.marketdata.quotes import YahooFinanceQuotes

        now = datetime.now(timezone.utc)
        observation_now = now
        if self.mode != "LIVE":
            historical = pd.Timestamp(self.as_of)
            if historical.tzinfo is None:
                historical = historical.tz_localize("UTC")
            else:
                historical = historical.tz_convert("UTC")
            observation_now = historical.to_pydatetime()
        if self.retrieval_timestamp is None:
            self.retrieval_timestamp = now

        if self._spot_override is not None:
            if not isfinite(self._spot_override) or self._spot_override <= 0:
                raise ValueError("spot must be a finite positive decimal")
            self.spot = self._spot_override
            self.quote_timestamps["spot"] = self.source_timestamps.get(
                "spot", observation_now
            )
            self.data_sources.setdefault("spot", "override")
        else:
            observation = YahooFinanceQuotes.get_stock_observation(self.ticker)
            self.spot = float(observation["price"])
            if observation.get("observation_timestamp"):
                self.source_timestamps["spot"] = observation["observation_timestamp"]
            self.quote_timestamps["spot"] = (
                observation.get("observation_timestamp") or now
            )
            self.data_sources.setdefault("spot", "Yahoo Finance")

        if not isfinite(self.spot) or self.spot <= 0:
            raise ValueError("spot must be a finite positive value")

        if self._chain_override is not None:
            self.option_chain = self._chain_override.copy()
            self.quote_timestamps["option_chain"] = self.source_timestamps.get(
                "option_chain", observation_now
            )
            self.data_sources.setdefault("option_chain", "override")
        else:
            self.option_chain = YahooFinanceQuotes.get_full_options_chain(
                self.ticker,
                as_of=self.as_of,
            )
            self.data_sources.setdefault("option_chain", "Yahoo Finance")
            observed = None
            if isinstance(self.option_chain, pd.DataFrame) and "lastTradeDate" in self.option_chain:
                stamps = pd.to_datetime(
                    self.option_chain["lastTradeDate"], errors="coerce", utc=True
                )
                if stamps.notna().any():
                    observed = stamps.max()
                    self.source_timestamps["option_chain"] = observed.isoformat()
            self.quote_timestamps["option_chain"] = observed or now

        if self.option_chain is not None and not isinstance(self.option_chain, pd.DataFrame):
            raise TypeError("option_chain must be a pandas DataFrame")
        if self.option_chain is None:
            self.option_chain = pd.DataFrame()
        self.raw_option_chain = (
            self.option_chain.attrs.get("raw_option_chain")
            if isinstance(self.option_chain, pd.DataFrame)
            else None
        )
        self.clean_option_chain = (
            self.option_chain.attrs.get("clean_option_chain", self.option_chain)
            if isinstance(self.option_chain, pd.DataFrame)
            else None
        )
        if isinstance(self.raw_option_chain, pd.DataFrame):
            self.raw_option_chain = self.raw_option_chain.copy(deep=True)
        if isinstance(self.clean_option_chain, pd.DataFrame):
            self.clean_option_chain = self.clean_option_chain.copy(deep=True)
        self._append_option_last_trade_warning()
        self._validate_historical_cutoff()

        if self.discount_curve is not None:
            self.rates_df = (
                self._rate_override.copy()
                if self._rate_override is not None
                else {
                    label: self.discount_curve.zero_rate(day)
                    for label, day in zip(
                        self.discount_curve.labels, self.discount_curve.days
                    )
                }
            )
            self.data_sources.setdefault("rates", self.discount_curve.source)
        elif self._rate_override is not None:
            self.rates_df = self._rate_override.copy()
            self.quote_timestamps["rates"] = self.source_timestamps.get(
                "rates", observation_now
            )
            self.data_sources.setdefault("rates", "override")
        else:
            from derivpricing.marketdata.rates import fetch_treasury_yield_curve
            from derivpricing.termstructures.discount_curve import DiscountCurve

            self.rates_df, rate_metadata = fetch_treasury_yield_curve(
                lookback_days=5,
                valuation_date=self.as_of,
                return_metadata=True,
            )
            self.quote_timestamps["rates"] = rate_metadata["observation_timestamp"]
            self.source_timestamps["rates"] = rate_metadata["observation_timestamp"]
            self.data_sources.setdefault(
                "rates", "U.S. Treasury:par-yield discounting proxy"
            )
            self.discount_curve = DiscountCurve.from_treasury_par_yields(
                self.rates_df,
                source=self.data_sources["rates"],
                valuation_date=str(self.as_of.date()),
                source_timestamps={"rates": rate_metadata["observation_timestamp"]},
            )
        if self.discount_curve is None:
            from derivpricing.termstructures.discount_curve import DiscountCurve

            # Explicit manual curves preserve the historical public behaviour:
            # caller-supplied rates are continuous zero-rate equivalents.
            self.discount_curve = DiscountCurve.from_zero_rates(
                self.rates_df,
                source=self.data_sources.get("rates", "manual rate curve"),
                valuation_date=str(self.as_of.date()),
            )
        if self.include_sofr and self.mode == "LIVE":
            from derivpricing.marketdata.rates import fetch_sofr_overnight_anchor

            try:
                self.sofr_anchor = fetch_sofr_overnight_anchor(self.as_of)
                self.data_sources["sofr_anchor"] = self.sofr_anchor["source"]
                self.source_timestamps["sofr_anchor"] = (
                    self.sofr_anchor["observation_date"]
                )
            except (OSError, ValueError) as exc:
                warning = (
                    "SOFR overnight anchor unavailable; Treasury discount proxy "
                    f"is retained: {exc}"
                )
                self.data_quality_warnings.append(warning)

        if self._dividend_override is not None:
            self.data_sources.setdefault("dividend_yield", "manual_override")
            self.quote_timestamps["dividend_yield"] = self.source_timestamps.get(
                "dividend_yield", now
            )
            from derivpricing.termstructures.dividend_curve import DividendCurve

            self.dividend_curve = DividendCurve.from_continuous_yield(
                self.as_of,
                self._dividend_override,
                source="manual_override",
            )
            self.dividend_yield = self._dividend_override
        elif self.dividend_curve is not None:
            self.data_sources.setdefault(
                "dividend_yield", self.dividend_curve.source
            )
            self.quote_timestamps["dividend_yield"] = self.source_timestamps.get(
                "dividend_yield", now
            )
        elif self._supplied_dividend_schedule is not None:
            from derivpricing.termstructures.dividend_curve import DividendCurve

            self.dividend_curve = DividendCurve.from_schedule(
                self.as_of,
                self._supplied_dividend_schedule,
                source="manual_schedule",
            )
            self.quote_timestamps["dividend_yield"] = self.source_timestamps.get(
                "dividend_yield", now
            )
        else:
            try:
                from derivpricing.termstructures.dividend_curve import DividendCurve

                trailing_yield = YahooFinanceQuotes.get_dividend_yield(self.ticker)
                dividend_market = YahooFinanceQuotes.get_dividend_market_data(
                    self.ticker
                )
                if dividend_market["calendar"] or dividend_market[
                    "trailing_annual_dividend"
                ] == 0:
                    self.dividend_curve = DividendCurve.from_market_calendar(
                        self.as_of,
                        dividend_market["calendar"],
                        source=dividend_market["source"],
                        trailing_annual_dividend=dividend_market[
                            "trailing_annual_dividend"
                        ],
                        split_dates=dividend_market.get("split_dates", ()),
                    )
                else:
                    trailing_yield = dividend_market[
                        "trailing_annual_dividend_yield"
                    ]
                    if trailing_yield is None:
                        raise ValueError(
                            f"Dividend yield is unavailable for {self.ticker}; "
                            "provide an explicit yield or schedule."
                        )
                    self.dividend_curve = DividendCurve.from_continuous_yield(
                        self.as_of,
                        trailing_yield,
                        source=dividend_market["source"],
                    )
                self.source_timestamps["dividend_yield"] = dividend_market[
                    "observation_timestamp"
                ]
                self.dividend_yield = trailing_yield
            except ValueError:
                self.data_sources["dividend_yield"] = "unavailable"
                self.quote_timestamps["dividend_yield"] = now
                raise
            self.data_sources.setdefault(
                "dividend_yield", "Yahoo Finance"
            )
            self.data_sources["dividend_schedule"] = (
                "Yahoo Finance:announced/projected cash dividends"
            )
            self.quote_timestamps["dividend_yield"] = now
            self._validate_dividend_yield()
        if self.dividend_yield is None and self.dividend_curve is not None:
            self.dividend_yield = self.dividend_curve.dividend_yield(
                self.spot, 365, self.discount_curve
            )

        # Build the existing volatility engine without repeating the spot/chain fetch.
        self.vol_engine = volEngine(
            self.ticker,
            spot=self.spot,
            option_chain=self.option_chain,
            as_of=self.as_of,
            rate_curve=self.rates_df,
            dividend_yield=self.dividend_yield,
            discount_curve=self.discount_curve,
            dividend_curve=self.dividend_curve,
        )
        self.vols_df = self.vol_engine.vols_df
        self.quote_funnel = self.vol_engine.quote_funnel
        self.resolved_market_inputs = {
            "spot": {"value": self.spot, "source": self.data_sources.get("spot")},
            "rate_curve": {
                "value": self.rates_df,
                "source": self.data_sources.get("rates"),
            },
            "dividend_yield": {
                "value": self.dividend_yield,
                "source": self.data_sources.get("dividend_yield"),
            },
            "discount_curve": {
                "value": self.discount_curve,
                "source": self.data_sources.get("rates"),
            },
            "dividend_curve": {
                "value": self.dividend_curve,
                "source": self.data_sources.get("dividend_yield"),
            },
        }

    def _append_option_last_trade_warning(self):
        if self.mode != "LIVE" or not isinstance(self.option_chain, pd.DataFrame):
            return
        if self.option_chain.empty or "lastTradeDate" not in self.option_chain:
            return
        observed = pd.to_datetime(
            self.option_chain["lastTradeDate"], errors="coerce", utc=True
        ).dropna()
        if observed.empty:
            return
        latest = observed.max()
        retrieval = pd.Timestamp(self.retrieval_timestamp)
        if retrieval.tzinfo is None:
            retrieval = retrieval.tz_localize("UTC")
        else:
            retrieval = retrieval.tz_convert("UTC")
        if retrieval - latest > pd.Timedelta(days=7):
            warning = (
                "Latest option lastTradeDate is more than seven days old; "
                "retained bid/ask rows are not rejected on that transaction "
                "timestamp, but their current quote age cannot be established."
            )
            if warning not in self.data_quality_warnings:
                self.data_quality_warnings.append(warning)

    def _validate_historical_cutoff(self):
        if self.mode not in {
            "LAST_KNOWN_GOOD",
            "ARCHIVED",
            "MANUAL",
            "DEMO",
        }:
            return
        cutoff = (
            self.as_of.tz_convert("UTC").tz_localize(None).normalize()
            if self.as_of.tzinfo is not None
            else self.as_of.normalize()
        )
        cutoff_end = cutoff + pd.Timedelta(days=1)
        if isinstance(self.option_chain, pd.DataFrame) and "lastTradeDate" in self.option_chain:
            observed = pd.to_datetime(
                self.option_chain["lastTradeDate"], errors="coerce", utc=True
            )
            future = observed[observed.notna() & (observed >= cutoff_end.tz_localize("UTC"))]
            if not future.empty:
                raise ValueError("Archived option chain contains observations after cutoff")
        if isinstance(self._rate_override, pd.DataFrame) and not self._rate_override.empty:
            index = pd.to_datetime(self._rate_override.index, errors="coerce")
            if index.notna().any() and index.max() > cutoff:
                raise ValueError("Archived rate quotes contain information after cutoff")
        for name, observed in self.source_timestamps.items():
            if observed is None:
                continue
            stamp = pd.to_datetime(observed, errors="coerce", utc=True)
            if pd.notna(stamp) and stamp >= cutoff_end.tz_localize("UTC"):
                raise ValueError(
                    f"Archived {name} observation is after the requested cutoff"
                )

    def refresh(self):
        """Invalidate caches and reload all market inputs."""
        if self.mode in {"LAST_KNOWN_GOOD", "ARCHIVED"}:
            raise ValueError("ARCHIVED snapshots are immutable; restore another run")
        if self.mode == "LIVE":
            if self._rate_override is None:
                self.discount_curve = None
            if (
                self._dividend_override is None
                and self._supplied_dividend_schedule is None
            ):
                self.dividend_curve = None
                self.dividend_yield = None
        self._forward_cache.clear()
        self._iv_cache.clear()
        self._heston_cache = None
        self.vol_engine = None
        self.vols_df = None
        self.raw_option_chain = None
        self.clean_option_chain = None
        self._load_market_data()

    def get_rate(self, days):
        """Return continuously compounded annual rate for calendar days."""
        days = float(days)
        if not isfinite(days) or days < 0:
            raise ValueError("days must be a finite nonnegative number")
        rate, extrapolated = self._rate_value_with_source(days)
        if extrapolated:
            import warnings

            warnings.warn(
                f"Interest rate extrapolated to {days:g} days using an endpoint tenor.",
                RuntimeWarning,
                stacklevel=2,
            )
        return rate

    def _rate_value_with_source(self, days):
        day = float(days)
        value = float(self.discount_curve.zero_rate(day))
        extrapolated = (
            day < float(self.discount_curve.days[0])
            or day > float(self.discount_curve.days[-1])
        )
        return value, extrapolated

    def get_rate_with_source(self, days):
        rate, extrapolated = self._rate_value_with_source(days)
        if extrapolated:
            import warnings

            warnings.warn(
                f"Interest rate extrapolated to {days:g} days using an endpoint tenor.",
                RuntimeWarning,
                stacklevel=2,
            )
        source = (
            "manual_override"
            if self._rate_override is not None
            else self.data_sources.get("rates", "market_curve")
        )
        if extrapolated:
            source = f"{source}:extrapolated"
        elif self._rate_requires_interpolation(days):
            source = f"{source}:interpolated"
        return float(rate), source

    def _rate_requires_interpolation(self, days):
        if isinstance(self.rates_df, dict):
            tenors = self.rates_df
        elif hasattr(self.rates_df, "empty") and not self.rates_df.empty:
            tenors = self.rates_df.iloc[-1].to_dict()
        else:
            return False
        units = {"m": 365 / 12, "mo": 365 / 12, "month": 365 / 12,
                 "y": 365, "yr": 365, "year": 365}
        values = []
        for tenor in tenors:
            match = re.fullmatch(
                r"\s*(\d+(?:\.\d+)?)\s*(m|mo|month|y|yr|year)\s*",
                str(tenor).lower(),
            )
            if match:
                values.append(float(match.group(1)) * units[match.group(2)])
        return bool(values) and not any(abs(value - float(days)) < 1e-9 for value in values)

    def get_dividend_yield(self, days):
        """Return maturity-equivalent continuous yield for calendar days."""
        if self.dividend_curve is None:
            raise ValueError(
                "Dividend assumptions are unavailable; provide an explicit yield, "
                "including 0.0 only when confirmed."
            )
        return float(
            self.dividend_curve.dividend_yield(
                self.spot, float(days), self.discount_curve
            )
        )

    def get_dividend_yield_with_source(self, days):
        if self.dividend_curve.continuous_yield is not None:
            source = self.dividend_curve.source
        else:
            source = f"{self.dividend_curve.source}:maturity_equivalent"
        return (
            self.get_dividend_yield(days),
            source,
        )

    def get_resolved_market_inputs(self):
        """Return the latest resolved market inputs and their source labels."""
        return deepcopy(self.resolved_market_inputs)

    def get_forward(self, days):
        """Return the prepaid-forward price under the snapshot dividend curve."""
        days = int(days)
        if days < 0:
            raise ValueError("days must be nonnegative")
        if days not in self._forward_cache:
            self._forward_cache[days] = float(
                self.dividend_curve.forward_price(
                    self.spot, days, self.discount_curve
                )
            )
        return self._forward_cache[days]

    def get_discount_factor(self, days):
        return float(self.discount_curve.discount_factor(days))

    def get_curve_diagnostics(self):
        return self.discount_curve.diagnostics(
            max_days=float(getattr(self.option_chain, "days", pd.Series()).max())
            if isinstance(self.option_chain, pd.DataFrame)
            and "days" in self.option_chain
            and not self.option_chain.empty
            else None
        )

    def get_dividend_schedule(self):
        return self.dividend_curve.get_dividend_schedule()

    def get_discrete_dividends(self, days):
        if self.dividend_curve.continuous_yield is not None:
            return []
        origin = pd.Timestamp(self.as_of).normalize()
        return [
            (
                float((pd.Timestamp(item["ex_date"]) - origin).days),
                float(item["amount"]),
            )
            for item in self.dividend_curve._cash_events(float(days))
        ]

    def get_market_diagnostics(self):
        dividend_days = []
        if self.dividend_curve is not None:
            for day in (1, 7, 30, 90, 180, 365):
                try:
                    dividend_days.append(
                        {
                            "days": day,
                            "pv_dividends": self.dividend_curve.pv_dividends(
                                day, self.discount_curve
                            ),
                            "equivalent_yield": self.get_dividend_yield(day),
                            "forward": self.get_forward(day),
                        }
                    )
                except ValueError as exc:
                    dividend_days.append(
                        {"days": day, "error": str(exc), "unavailable": True}
                    )
        repricing_errors = list(
            self.discount_curve.repricing_residuals.values()
        )
        valuation_time = pd.to_datetime(
            self.valuation_timestamp, errors="coerce", utc=True
        )
        age_days = (
            max(
                float(
                    (
                        pd.Timestamp.now(tz="UTC") - valuation_time
                    ).total_seconds()
                )
                / 86400.0,
                0.0,
            )
            if pd.notna(valuation_time)
            else None
        )
        return {
            "snapshot_id": self.snapshot_id,
            "mode": self.mode,
            "ticker": self.ticker,
            "valuation_timestamp": self.valuation_timestamp,
            "retrieval_timestamp": str(self.retrieval_timestamp)
            if self.retrieval_timestamp is not None
            else None,
            "as_of": str(self.as_of),
            "age_days": age_days,
            "stale": bool(age_days is not None and age_days > 1.0),
            "resolution_mode": getattr(self, "resolution_mode", self.mode),
            "resolution_warnings": list(
                getattr(self, "resolution_warnings", ())
            ),
            "data_sources": deepcopy(self.data_sources),
            "source_timestamps": deepcopy(self.source_timestamps),
            "warnings": [
                *self.data_quality_warnings,
                *self.discount_curve.warnings,
                *self.dividend_curve.warnings,
            ],
            "discount_curve": self.get_curve_diagnostics(),
            "dividend_curve": self.dividend_curve.diagnostics(self.spot),
            "dividend_forward": dividend_days,
            "sofr_anchor": deepcopy(self.sofr_anchor),
            "max_curve_repric_error": (
                max(abs(float(value)) for value in repricing_errors)
                if repricing_errors
                else None
            ),
            "curve_basis": "USD Treasury CMT/par discounting proxy; not an OIS curve",
            "quote_funnel": deepcopy(getattr(self, "quote_funnel", None)),
            "volatility_capabilities": self.get_volatility_capabilities(),
        }

    def get_volatility_capabilities(self, manual_volatility=None):
        """Return source eligibility from the same function used by volEngine."""
        from derivpricing.marketdata.quality import volatility_capability_matrix

        params = getattr(self.vol_engine, "svi_params", None)
        return volatility_capability_matrix(
            self.vols_df,
            svi_params=params,
            manual_volatility=manual_volatility,
        )

    def get_iv(
        self,
        strike,
        days,
        model="svi",
        option_type=None,
        max_extrapolation_days: float = 30,
        *,
        event_day=None,
    ):
        """Get IV using market, linear smile, SVI, Heston or local-vol lookup."""
        model = model.lower()
        max_extrapolation_days = float(max_extrapolation_days)
        if not isfinite(max_extrapolation_days) or max_extrapolation_days < 0:
            raise ValueError("max_extrapolation_days must be finite and nonnegative")
        if event_day is not None and (model != "svi" or not isfinite(event_day) or event_day <= 0):
            raise ValueError("event_day requires SVI and a positive finite event time")
        key = (
            float(strike),
            float(days),
            model,
            option_type,
            max_extrapolation_days,
            event_day,
        )
        if key in self._iv_cache:
            return self._iv_cache[key]

        if model == "manual":
            raise ValueError("manual volatility requires an explicit volatility input")
        if model == "market_iv":
            frame = self.option_chain
            if frame is None or frame.empty:
                raise ValueError("No option quotes are available")
            candidates = frame[
                (frame["days"] == float(days))
                & (frame["strike"] == float(strike))
            ]
            if option_type is not None:
                candidates = candidates[
                    candidates["option_type"].str.lower() == option_type.lower()
                ].copy()
            if candidates.empty:
                raise ValueError("No market quote is available at that strike and expiry")
            sides = candidates["option_type"].str.lower().unique()
            if len(sides) != 1:
                raise ValueError(
                    "Exact market IV requires an option side when both call and put "
                    "quotes exist at the strike and expiry."
                )
            row = candidates.iloc[0]
            iv = self.vol_engine.implied_volatility(
                self.spot,
                float(strike),
                float(days) / 365,
                str(row["option_type"]),
                float(row["mid"]),
                self.get_rate(float(days)),
                self.get_dividend_yield(float(days)),
            )
        elif model == "linear":
            from derivpricing.analytics.linear_call import pricing_iv

            iv = pricing_iv(self.vol_engine, float(days), float(strike))
        elif model == "svi":
            from derivpricing.marketdata.quality import require_volatility_source

            eligible_frame = getattr(self, "vols_df", None)
            if eligible_frame is None:
                eligible_frame = getattr(self.vol_engine, "vols_df", None)
            params = getattr(self.vol_engine, "svi_params", None)
            has_observation_schema = (
                eligible_frame is not None
                and "option_type" in getattr(eligible_frame, "columns", ())
            )
            if has_observation_schema or params is None:
                require_volatility_source(eligible_frame, "SVI")
            iv = self.vol_engine.get_svi_iv(
                float(days),
                float(strike),
                max_extrapolation_days=max_extrapolation_days,
                **({"event_day": event_day} if event_day is not None else {}),
            )
        elif model == "heston":
            iv = self.vol_engine.get_heston_iv(float(days), float(strike), self.get_heston_params())
        elif model == "local_vol":
            iv = self.vol_engine.dupire_vol(float(strike), float(days))
        else:
            raise ValueError(
                f"Unsupported volatility model: {model}. "
                "Use market_iv, linear, svi, local_vol, heston or manual."
            )

        if iv is not None:
            iv = float(iv)
            if not isfinite(iv) or iv <= 0:
                iv = None
        if iv is None:
            raise ValueError(f"No {model} volatility is available for strike={strike}, days={days}")

        self._iv_cache[key] = iv
        return iv

    def get_local_vol(self, stock, days):
        return float(self.vol_engine.dupire_vol(float(stock), float(days)))

    def get_heston_params(self):
        if self._heston_cache is None:
            self._heston_cache = self.vol_engine.calibrate_heston()
            self._heston_snapshot = self.vols_df
        return self._heston_cache

    def calibrate_heston(self, **kwargs):
        result = self.vol_engine.calibrate_heston(**kwargs)
        self._iv_cache.clear()
        self._heston_cache = result
        self._heston_snapshot = self.vols_df
        return result

    def calibrate_svi(self):
        from time import perf_counter

        started = perf_counter()
        result = self.vol_engine.calibrate_svi()
        self._iv_cache.clear()
        self.calibration_runtime_ms = (
            perf_counter() - started
        ) * 1000.0
        return result

    def _ensure_svi(self):
        from time import perf_counter

        started = perf_counter()
        result = self.vol_engine._ensure_svi()
        elapsed = (perf_counter() - started) * 1000.0
        if elapsed > 0:
            self.calibration_runtime_ms = elapsed
        return result

    def dupire_vol(self, stock, days):
        return self.vol_engine.dupire_vol(float(stock), float(days))

    def historical_correlation(self, other_markets, lookback=252):
        return self.estimate_historical_correlation(other_markets, lookback=lookback)

    def get_historical_correlation(self, other_markets, lookback=252):
        return self.estimate_historical_correlation(other_markets, lookback=lookback)

    def estimate_correlation(self, other_markets, lookback=252):
        return self.estimate_historical_correlation(other_markets, lookback=lookback)

    def get_correlation(self, other_markets, lookback=252):
        return self.estimate_historical_correlation(other_markets, lookback=lookback)

    def estimate_historical_correlation(self, other_markets, lookback=252):
        """Estimate historical correlation for this snapshot and other tickers."""
        if isinstance(other_markets, dict):
            names = [self.ticker] + [
                str(ticker).strip().upper()
                for ticker in other_markets
                if str(ticker).strip().upper() != self.ticker
            ]
        else:
            snapshots = list(other_markets)
            if not all(hasattr(item, "ticker") for item in snapshots):
                raise ValueError("other_markets must contain MarketSnapshot objects")
            names = [self.ticker] + [item.ticker for item in snapshots]

        key = tuple(str(name).strip().upper() for name in names)
        if key in self.correlation_inputs:
            import numpy as np

            from derivpricing.instruments.equity.market_adapter import (
                validate_correlation,
            )

            stored = self.correlation_inputs[key]
            if isinstance(stored, dict):
                ticker_order = stored.get("ticker_order") or stored.get("tickers")
                if ticker_order is not None and tuple(
                    str(name).strip().upper() for name in ticker_order
                ) != key:
                    raise ValueError(
                        "Archived correlation ticker order does not match tickers"
                    )
                value = stored.get("matrix", stored.get("value"))
                details = {str(name): deepcopy(item) for name, item in stored.items()}
            else:
                value = stored
                details = {}
            matrix = np.asarray(value, dtype=float)
            matrix = validate_correlation(matrix, expected_size=len(key))
            details = {
                **details,
                "value": matrix,
                "source": details.get("source", "archived_supplied"),
                "ticker_order": key,
            }
            self.resolved_market_inputs["correlation"] = details
            self._validate_correlation_metadata(details)
            return matrix
        if self.mode in {"LAST_KNOWN_GOOD", "ARCHIVED", "MANUAL", "DEMO"}:
            raise ValueError(
                "Historical correlation is unavailable in this snapshot; "
                "non-LIVE modes never fetch current correlation history."
            )
        from derivpricing.instruments.equity.market_adapter import (
            estimate_historical_correlation,
        )

        matrix, details = estimate_historical_correlation(
            names,
            lookback=lookback,
            as_of=self.as_of,
            return_metadata=True,
        )
        self.resolved_market_inputs["correlation"] = {
            **details,
            "value": matrix,
        }
        return matrix

    def _validate_correlation_metadata(self, details):
        if self.mode not in {"LAST_KNOWN_GOOD", "ARCHIVED", "MANUAL", "DEMO"}:
            return
        source = str(details.get("source") or "")
        if not source:
            raise ValueError(
                "Historical correlation requires an explicit provenance source"
            )
        cutoff = pd.Timestamp(self.as_of).normalize()
        if cutoff.tzinfo is None:
            cutoff = cutoff.tz_localize("UTC")
        else:
            cutoff = cutoff.tz_convert("UTC")
        cutoff_end = cutoff + pd.Timedelta(days=1)
        for label in ("window_end", "observation_end", "timestamp"):
            observed = details.get(label)
            if observed is None:
                continue
            stamp = pd.to_datetime(observed, errors="coerce", utc=True)
            if pd.isna(stamp):
                raise ValueError(f"Correlation {label} must be a parseable timestamp")
            if stamp >= cutoff_end:
                raise ValueError(
                    "Historical correlation contains observations after cutoff"
                )
