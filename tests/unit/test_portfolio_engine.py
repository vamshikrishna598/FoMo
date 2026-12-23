
import pytest

from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from derivpricing.portfolio import (
    FrozenMarketContext,
    Portfolio,
    PortfolioEngine,
    PortfolioStore,
    Trade,
    import_trades_csv,
    registered_instruments,
)


class FrozenMockMarket:
    def __init__(self, ticker, spot, rate=0.02, dividend_yield=0.01):
        self.ticker = ticker.upper()
        self.spot = float(spot)
        self.rate = float(rate)
        self.dividend_yield = float(dividend_yield)
        self.data_sources = {"spot": "mock"}
        self.resolved_market_inputs = {}

    def get_rate_with_source(self, days):
        del days
        return self.rate, "mock"

    def get_dividend_yield_with_source(self, days):
        del days
        return self.dividend_yield, "mock"


def european_trade(**changes):
    values = {
        "trade_id": "eu-1",
        "instrument": "european",
        "ticker": "SPY",
        "quantity": 1,
        "terms": {"strike": 100.0, "days": 30, "option_type": "call"},
        "pricing": {
            "engine": "bsm",
            "vol_model": "manual",
            "vol": 0.20,
        },
    }
    values.update(changes)
    return Trade(**values)


def test_registry_covers_equity_products_cash_and_equity():
    names = registered_instruments()
    assert {
        "european",
        "american",
        "digital",
        "asian",
        "barrier",
        "lookback",
        "basket",
        "variance_swap",
        "autocallable",
        "convertible",
        "equity",
        "cash",
    } == set(names)


def test_cash_and_equity_are_signed_and_scaled():
    portfolio = Portfolio(
        portfolio_id="cash-equity",
        trades=[
            Trade("cash-long", "cash", quantity=1_000),
            Trade("stock-long", "equity", "SPY", quantity=2),
            Trade("stock-short", "equity", "SPY", quantity=0.5, side="short"),
        ],
    )

    value = portfolio.valuation(markets={"SPY": FrozenMockMarket("SPY", 125)})

    assert value.total == pytest.approx(1_187.5)
    assert {item.instrument: item.market_value for item in value.positions} == {
        "cash": 1_000.0,
        "equity": 187.5,
    }


def test_european_routes_through_market_adapter_with_contract_multiplier():
    market = FrozenMockMarket("SPY", 100)
    trade = european_trade()
    expected_unit = EuropeanOption(100, 30, "call").price_bsm(
        100, 0.02, 0.20, q=0.01
    )

    valuation = PortfolioEngine(markets={"SPY": market}).valuation(trade)

    assert trade.multiplier == 100.0
    assert valuation.total == pytest.approx(expected_unit * 100.0)
    assert market.resolved_market_inputs["volatility"]["value"] == 0.20


def test_long_short_offset_is_flat_and_still_does_not_revalue():
    market = FrozenMockMarket("SPY", 100)
    portfolio = Portfolio(
        trades=[
            european_trade(),
            european_trade(trade_id="eu-2", side="short"),
        ]
    )
    engine = PortfolioEngine(markets={"SPY": market})

    assert portfolio.positions() == []
    assert engine.value(portfolio) == 0.0
    assert engine.valuation(portfolio).positions == ()


def test_frozen_context_downloads_each_ticker_only_once():
    calls = {}

    def factory(ticker):
        calls[ticker] = calls.get(ticker, 0) + 1
        return FrozenMockMarket(ticker, 100)

    context = FrozenMarketContext(market_factory=factory)
    engine = PortfolioEngine(context).freeze(european_trade())

    engine.value(european_trade())
    engine.value(european_trade())

    assert calls == {"SPY": 1}
    assert context.load_calls == {"SPY": 1}


def test_trade_lifecycle_changes_status_without_mutating_original():
    draft = european_trade(status="draft")
    portfolio = Portfolio(portfolio_id="desk", trades=[draft])

    booked = portfolio.book_trade(draft.trade_id)
    closed = portfolio.close_trade(draft.trade_id)

    assert draft.status == "draft"
    assert booked.status == "open"
    assert closed.status == "closed"
    assert portfolio.positions() == []
    with pytest.raises(ValueError):
        closed.amend(quantity=2)


def test_sqlite_round_trip_keeps_json_safe_terms_and_scaling(tmp_path):
    database = tmp_path / "portfolio.sqlite3"
    trade = european_trade(
        terms={
            "strike": 100.0,
            "days": 30,
            "option_type": "call",
            "schedule": [1, 2, 3],
        },
        metadata={"desk": "vol", "tags": ["risk"]},
    )
    # Remove the unrelated constructor value to keep this a valid option.
    trade = trade.amend(
        terms={"strike": 100.0, "days": 30, "option_type": "call"}
    )
    portfolio = Portfolio(portfolio_id="persisted", trades=[trade])

    with PortfolioStore(database) as store:
        store.save_portfolio(portfolio)
        restored = store.load_portfolio("persisted")

    assert restored.to_dict() == portfolio.to_dict()
    assert restored.positions()[0].multiplier == 100.0


def test_csv_round_trip_preserves_ticket_terms(tmp_path):
    trades = [
        european_trade(metadata={"source": "csv"}),
        Trade("cash-1", "cash", quantity=250, currency="EUR", terms={"unit_value": 1}),
    ]
    path = tmp_path / "trades.csv"

    portfolio = Portfolio(portfolio_id="csv", trades=trades)
    portfolio.to_csv(path)
    restored = import_trades_csv(path)

    assert [item.to_dict() for item in restored] == [
        item.to_dict() for item in portfolio.trades
    ]


def test_csv_import_accepts_flat_product_columns(tmp_path):
    path = tmp_path / "flat.csv"
    path.write_text(
        "trade_id,instrument,ticker,quantity,side,strike,days,option_type,"
        "vol_model,vol\n"
        "flat,european,SPY,2,long,100,30,call,manual,0.2\n",
        encoding="utf-8",
    )

    trade = import_trades_csv(path)[0]
    valuation = PortfolioEngine(
        markets={"SPY": FrozenMockMarket("SPY", 100)}
    ).value(trade)

    assert trade.terms == {"strike": 100, "days": 30, "option_type": "call"}
    assert trade.pricing == {"vol_model": "manual", "vol": 0.2}
    assert valuation > 0


def test_basket_dispatches_manual_multi_asset_volatility():
    trade = Trade(
        instrument="basket",
        tickers=("SPY", "QQQ"),
        terms={
            "strike": 100.0,
            "days": 30,
            "option_type": "call",
            "weights": (0.5, 0.5),
            "average": "geometric",
        },
        pricing={
            "vol_model": "manual",
            "vol": 0.2,
            "correlation": [[1.0, 0.0], [0.0, 1.0]],
        },
    )
    engine = PortfolioEngine(
        markets={
            "SPY": FrozenMockMarket("SPY", 100),
            "QQQ": FrozenMockMarket("QQQ", 100),
        }
    )

    assert engine.value(trade) > 0


def test_json_round_trip_accepts_text_and_file(tmp_path):
    portfolio = Portfolio(trades=[european_trade()])
    restored_text = Portfolio.from_json(portfolio.to_json())
    path = tmp_path / "portfolio.json"
    path.write_text(portfolio.to_json(), encoding="utf-8")
    restored_file = Portfolio.from_json(path)

    assert restored_text.to_dict() == portfolio.to_dict()
    assert restored_file.to_dict() == portfolio.to_dict()


def test_short_european_negates_the_full_contract_value():
    trade = european_trade(side="short", quantity=2)
    engine = PortfolioEngine(markets={"SPY": FrozenMockMarket("SPY", 100)})

    unit = EuropeanOption(100, 30, "call").price_bsm(
        100, 0.02, 0.20, q=0.01
    )
    assert engine.value(trade) == pytest.approx(-2 * 100 * unit)
