"""Local FastAPI entry point. Run from QPR_Python with src on PYTHONPATH."""
import logging
import warnings
from pathlib import Path
from threading import Lock
from time import perf_counter

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from derivpricing.pnl.reports import run_csv, run_excel, run_json, run_pdf
from derivpricing.valuation_control import (
    export as export_valuation_control,
)

from .diagnostics import build_diagnostics
from .european import (
    ENGINE_MODELS,
    SP500_SYMBOLS,
    ComparisonRequest,
    SnapshotRequest,
    Ticket,
    analyse,
    comparison,
    expiry_dates,
    heston_parameters,
    snapshot,
)
from .model_registry import MODEL_INFORMATION, apply_selection
from .pnl_service import PnLService
from .portfolio_service import PortfolioService
from .product_registry import (
    analyse as analyse_product,
)
from .product_registry import (
    compare as compare_product,
)
from .product_registry import (
    product_config,
)
from .risk_service import RiskService
from .validation_service import ModelValidationService
from .valuation_control_service import ValuationControlDeskService
from .volatility import api as volatility_api

app = FastAPI(title="FoMo equity desk")
# Single-user local desk. Serialize calibration, cache access and warning capture.
lock = Lock()
portfolio_service = PortfolioService(
    market_factory=lambda ticker: snapshot(ticker, False)[0]
)
pnl_service = PnLService(portfolio_service)
model_validation_service = ModelValidationService()
valuation_control_service = ValuationControlDeskService(portfolio_service)


@app.post("/api/european")
def european(ticket: Ticket):
    try:
        with lock, warnings.catch_warnings(record=True) as events:
            warnings.simplefilter("always", RuntimeWarning)
            result = analyse(ticket)
            result["warnings"] = list(dict.fromkeys(
                str(w.message) for w in events if issubclass(w.category, RuntimeWarning)
            ))
            return result
    except (ValueError, LookupError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("European analysis unavailable")
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.post("/api/european/contracts")
def european_contracts(request: SnapshotRequest):
    try:
        with lock:
            snap, loaded = snapshot(request.ticker, request.refresh)
            result = expiry_dates(snap)
            result["loaded"] = loaded
            result["as_of"] = str(snap.as_of)
            result["quote_timestamps"] = {
                key: str(value) for key, value in snap.quote_timestamps.items()
            }
            return result
    except (ValueError, LookupError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("Contract catalog unavailable")
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.post("/api/market-data/diagnostics")
def market_data_diagnostics(request: SnapshotRequest):
    try:
        with lock:
            snap, loaded = snapshot(request.ticker, request.refresh)
            result = snap.get_market_diagnostics()
            result["loaded"] = loaded
            return result
    except (ValueError, LookupError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("Market-data diagnostics unavailable")
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.get("/api/products")
def product_configuration():
    return {
        "products": product_config(),
        "engine_models": ENGINE_MODELS,
        "default": {"engine": "bsm", "vol_model": "svi"},
        "tickers": SP500_SYMBOLS,
        "ticker_universe": "S&P 500",
        "model_information": MODEL_INFORMATION,
    }


@app.post("/api/equity/{product_id}")
def equity_product(product_id: str, payload: dict):
    try:
        with lock, warnings.catch_warnings(record=True) as events:
            warnings.simplefilter("always", RuntimeWarning)
            tickers = payload.get("tickers") or (
                [payload.get("ticker")] if payload.get("ticker") else []
            )
            markets = (
                {}
                if payload.get("manual") is not None
                else {
                    ticker: snapshot(ticker, bool(payload.get("refresh")))[0]
                    for ticker in tickers
                    if ticker
                }
            )
            snap = markets.get(payload.get("ticker")) if markets else None
            result = analyse_product(product_id, payload, snap=snap, markets=markets)
            result["warnings"] = list(
                dict.fromkeys(
                    str(item.message)
                    for item in events
                    if issubclass(item.category, RuntimeWarning)
                )
            )
            return result
    except (ValueError, LookupError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("%s analysis unavailable", product_id)
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.post("/api/equity/{product_id}/compare")
def equity_product_comparison(product_id: str, payload: dict):
    try:
        with lock:
            ticket = payload.get("ticket", payload)
            tickers = ticket.get("tickers") or (
                [ticket.get("ticker")] if ticket.get("ticker") else []
            )
            markets = {
                ticker: snapshot(ticker, bool(ticket.get("refresh")))[0]
                for ticker in tickers
                if ticker
            }
            snap = markets.get(ticket.get("ticker")) if markets else None
            return compare_product(
                product_id,
                payload,
                snap=snap,
                markets=markets,
            )
    except (ValueError, LookupError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("%s comparison unavailable", product_id)
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.post("/api/equity/{product_id}/diagnostics")
def equity_product_diagnostics(product_id: str, payload: dict):
    try:
        with lock:
            started = perf_counter()
            resolved_payload, selection = apply_selection(product_id, payload)
            resolved_payload["selection_mode"] = "manual"
            tickers = resolved_payload.get("tickers") or (
                [resolved_payload.get("ticker")]
                if resolved_payload.get("ticker")
                else []
            )
            markets = {
                ticker: snapshot(
                    ticker, bool(resolved_payload.get("refresh"))
                )[0]
                for ticker in tickers
                if ticker
            }
            snap = markets.get(resolved_payload.get("ticker")) if markets else None
            result = analyse_product(
                product_id,
                resolved_payload,
                snap=snap,
                markets=markets,
            )
            diagnostics = build_diagnostics(
                product_id,
                result,
                list(markets.values()),
                result.get("model_selection", selection),
                resolved_payload,
                (perf_counter() - started) * 1000.0,
            )
            return diagnostics
    except (ValueError, LookupError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("%s diagnostics unavailable", product_id)
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.post("/api/european/compare")
def european_comparison(request: ComparisonRequest):
    try:
        with lock, warnings.catch_warnings(record=True) as events:
            warnings.simplefilter("always", RuntimeWarning)
            result = comparison(request)
            result["warnings"] = list(
                dict.fromkeys(
                    str(w.message)
                    for w in events
                    if issubclass(w.category, RuntimeWarning)
                )
            )
            return result
    except (ValueError, LookupError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("European comparison unavailable")
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.post("/api/european/heston")
def european_heston(request: SnapshotRequest):
    try:
        with lock:
            snap, _ = snapshot(request.ticker, request.refresh)
            return heston_parameters(snap)
    except (ValueError, LookupError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("Heston calibration unavailable")
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


def _volatility_call(function, *args, **kwargs):
    try:
        with lock, warnings.catch_warnings(record=True) as events:
            warnings.simplefilter("always", RuntimeWarning)
            result = function(*args, **kwargs)
            if isinstance(result, dict):
                result["warnings"] = list(
                    dict.fromkeys(
                        str(item.message)
                        for item in events
                        if issubclass(item.category, RuntimeWarning)
                    )
                )
            return result
    except (ValueError, LookupError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("Volatility Lab calculation unavailable")
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.get("/api/volatility/overview")
def volatility_overview(
    ticker: str,
    refresh: bool = False,
    period: str = "1y",
    mode: str = "LIVE",
    archive_snapshot_id: int | None = None,
):
    # History I/O is independent of the desk calibration and pricing lock.
    history = None
    if mode.upper() == "LIVE":
        try:
            prices = volatility_api.volatility_snapshots.historical_prices(ticker, period=period)
            history = volatility_api.research_summary(prices, ticker)
        except Exception:
            logging.warning("Price history unavailable for %s", ticker)
            history = {"status": "UNAVAILABLE", "reason": "Price history unavailable"}
    return _volatility_call(
        volatility_api.overview,
        ticker,
        history_result=history,
        refresh=refresh,
        period=period,
        mode=mode,
        archive_snapshot_id=archive_snapshot_id,
    )


@app.post("/api/volatility/surface")
def volatility_surface(ticker: str, payload: dict, refresh: bool = False):
    return _volatility_call(
        volatility_api.surfaces,
        ticker,
        payload,
        refresh=refresh,
    )


@app.get("/api/volatility/smile")
def volatility_smile(
    ticker: str,
    days: list[int] = Query(...),
    model: str = "svi",
    points: int = 81,
    refresh: bool = False,
):
    return _volatility_call(
        volatility_api.smile,
        ticker,
        days,
        model=model,
        points=points,
        refresh=refresh,
    )


@app.get("/api/volatility/term")
def volatility_term(
    ticker: str,
    log_moneyness: float = 0.0,
    refresh: bool = False,
):
    return _volatility_call(
        volatility_api.term_structure,
        ticker,
        log_moneyness=log_moneyness,
        refresh=refresh,
    )


@app.post("/api/volatility/calibration")
def volatility_calibration(
    ticker: str,
    payload: dict,
    refresh: bool = False,
):
    return _volatility_call(
        volatility_api.calibration,
        ticker,
        payload,
        refresh=refresh,
    )


@app.post("/api/volatility/playground")
def volatility_playground(
    ticker: str,
    payload: dict,
    refresh: bool = False,
):
    return _volatility_call(
        volatility_api.playground,
        ticker,
        payload,
        refresh=refresh,
    )


@app.get("/api/volatility/diagnostics")
def volatility_diagnostics(ticker: str, refresh: bool = False):
    return _volatility_call(
        volatility_api.diagnostics_report,
        ticker,
        refresh=refresh,
    )


@app.get("/api/volatility/export")
def volatility_export(ticker: str, refresh: bool = False, format: str = "csv"):
    selected = format.lower()
    if selected not in {"csv", "json"}:
        raise HTTPException(422, "format must be csv or json")
    content = _volatility_call(
        volatility_api.export_csv
        if selected == "csv"
        else volatility_api.export_json,
        ticker,
        refresh=refresh,
    )
    return PlainTextResponse(
        content,
        media_type="text/csv" if selected == "csv" else "application/json",
        headers={
            "Content-Disposition": (
                f'attachment; filename="FoMo-{ticker.upper()}-volatility.{selected}"'
            )
        },
    )


@app.post("/api/volatility/holdout")
def volatility_holdout(
    ticker: str,
    payload: dict,
    refresh: bool = False,
):
    return _volatility_call(
        volatility_api.holdout,
        ticker,
        payload,
        refresh=refresh,
    )


@app.get("/api/volatility/density")
def volatility_density(ticker: str, days: int, refresh: bool = False):
    return _volatility_call(
        volatility_api.density_report,
        ticker,
        days,
        refresh=refresh,
    )


@app.get("/api/volatility/research")
def volatility_research(
    ticker: str,
    tickers: str | None = None,
    period: str = "1y",
):
    symbols = [
        value.strip().upper()
        for value in (tickers or "").split(",")
        if value.strip()
    ]
    return _volatility_call(
        volatility_api.research_report,
        ticker,
        tickers=symbols,
        period=period,
    )


@app.post("/api/volatility/archive")
def volatility_archive_snapshot(ticker: str, refresh: bool = False):
    return _volatility_call(
        volatility_api.save_snapshot,
        ticker,
        refresh=refresh,
    )


@app.get("/api/volatility/archive")
def volatility_archive_list(ticker: str, limit: int = 100):
    return volatility_api.list_snapshots(ticker, limit=limit)


@app.get("/api/volatility/archive/{snapshot_id}")
def volatility_archive_restore(snapshot_id: int):
    return _volatility_call(volatility_api.restore_snapshot, snapshot_id)


def _portfolio_call(function, *args, **kwargs):
    try:
        with lock:
            return function(*args, **kwargs)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("Portfolio operation unavailable")
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


def _risk_call(function, *args, **kwargs):
    try:
        with lock:
            return function(RiskService(portfolio_service), *args, **kwargs)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc
    except (TypeError, ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("Risk analytics unavailable")
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.get("/api/risk/portfolios")
@app.get("/api/risk")
def risk_portfolios():
    return _risk_call(lambda service: service.portfolio_list())


@app.get("/api/risk/{portfolio_id}/overview")
def risk_overview(portfolio_id: str):
    return _risk_call(lambda service: service.overview(portfolio_id))


@app.get("/api/risk/{portfolio_id}/greeks")
def risk_greeks(portfolio_id: str, higher_order: bool = True):
    return _risk_call(
        lambda service: service.greeks(
            portfolio_id,
            higher_order=higher_order,
        )
    )


@app.post("/api/risk/{portfolio_id}/scenarios")
def risk_scenarios(portfolio_id: str, payload: dict | None = None):
    return _risk_call(
        lambda service: service.scenarios(portfolio_id, payload or {})
    )


@app.post("/api/risk/{portfolio_id}/volatility")
@app.get("/api/risk/{portfolio_id}/volatility")
def risk_volatility(portfolio_id: str, payload: dict | None = None):
    return _risk_call(
        lambda service: service.volatility_risk(
            portfolio_id,
            payload or {},
        )
    )


@app.post("/api/risk/{portfolio_id}/hedging")
def risk_hedging(portfolio_id: str, payload: dict | None = None):
    return _risk_call(
        lambda service: service.dynamic_hedging(
            portfolio_id,
            payload or {},
        )
    )


@app.get("/api/risk/{portfolio_id}/concentration")
def risk_concentration(portfolio_id: str):
    return _risk_call(lambda service: service.concentration(portfolio_id))


@app.post("/api/risk/{portfolio_id}/var")
@app.post("/api/risk/{portfolio_id}/var-es")
def risk_var_es(portfolio_id: str, payload: dict | None = None):
    return _risk_call(
        lambda service: service.var_es(portfolio_id, payload or {})
    )


@app.post("/api/risk/{portfolio_id}/historical-stress")
def risk_historical_stress(portfolio_id: str, payload: dict | None = None):
    return _risk_call(
        lambda service: service.historical_stress(
            portfolio_id,
            payload or {},
        )
    )


@app.post("/api/risk/{portfolio_id}/optimizer")
@app.post("/api/risk/{portfolio_id}/hedge-optimizer")
def risk_hedge_optimizer(portfolio_id: str, payload: dict | None = None):
    return _risk_call(
        lambda service: service.hedge_optimizer(
            portfolio_id,
            payload or {},
        )
    )


@app.post("/api/risk/{portfolio_id}/backtest")
def risk_backtest(portfolio_id: str, payload: dict | None = None):
    return _risk_call(
        lambda service: service.backtest(portfolio_id, payload or {})
    )


def _portfolio_payload(portfolio):
    payload = portfolio.to_dict()
    payload["summary"] = {
        "trade_count": len(portfolio.trades),
        "open_trade_count": len(portfolio.open_trades),
        "position_count": len(portfolio.positions()),
    }
    return payload


@app.get("/api/portfolios")
def portfolio_list():
    return _portfolio_call(
        lambda: [
            _portfolio_payload(portfolio)
            for portfolio in portfolio_service.list_portfolios()
        ]
    )


@app.post("/api/portfolios", status_code=201)
def portfolio_create(payload: dict):
    return _portfolio_call(
        lambda: _portfolio_payload(portfolio_service.create_portfolio(payload))
    )


@app.get("/api/portfolios/{portfolio_id}")
def portfolio_get(portfolio_id: str):
    return _portfolio_call(
        lambda: _portfolio_payload(portfolio_service.get_portfolio(portfolio_id))
    )


@app.put("/api/portfolios/{portfolio_id}")
@app.patch("/api/portfolios/{portfolio_id}")
def portfolio_update(portfolio_id: str, payload: dict):
    return _portfolio_call(
        lambda: _portfolio_payload(
            portfolio_service.update_portfolio(portfolio_id, payload)
        )
    )


@app.delete("/api/portfolios/{portfolio_id}", status_code=204)
def portfolio_delete(portfolio_id: str):
    _portfolio_call(portfolio_service.delete_portfolio, portfolio_id)
    return Response(status_code=204)


@app.post("/api/portfolios/{portfolio_id}/duplicate", status_code=201)
def portfolio_duplicate(portfolio_id: str, payload: dict | None = None):
    values = payload or {}
    return _portfolio_call(
        lambda: _portfolio_payload(
            portfolio_service.duplicate_portfolio(
                portfolio_id,
                name=values.get("name"),
            )
        )
    )


@app.post("/api/portfolios/{portfolio_id}/close")
def portfolio_close(portfolio_id: str):
    return _portfolio_call(
        lambda: _portfolio_payload(
            portfolio_service.close_portfolio(portfolio_id)
        )
    )


@app.get("/api/portfolios/{portfolio_id}/trades")
def portfolio_trades(portfolio_id: str):
    return _portfolio_call(
        lambda: [
            trade.to_dict()
            for trade in portfolio_service.list_trades(portfolio_id)
        ]
    )


@app.post("/api/portfolios/{portfolio_id}/trades", status_code=201)
def portfolio_trade_create(portfolio_id: str, payload: dict):
    return _portfolio_call(
        lambda: portfolio_service.add_trade(portfolio_id, payload).to_dict()
    )


@app.get("/api/portfolios/{portfolio_id}/trades/{trade_id}")
def portfolio_trade_get(portfolio_id: str, trade_id: str):
    return _portfolio_call(
        lambda: portfolio_service.get_trade(portfolio_id, trade_id).to_dict()
    )


@app.put("/api/portfolios/{portfolio_id}/trades/{trade_id}")
@app.patch("/api/portfolios/{portfolio_id}/trades/{trade_id}")
def portfolio_trade_update(portfolio_id: str, trade_id: str, payload: dict):
    return _portfolio_call(
        lambda: portfolio_service.update_trade(
            portfolio_id, trade_id, payload
        ).to_dict()
    )


@app.delete("/api/portfolios/{portfolio_id}/trades/{trade_id}", status_code=204)
def portfolio_trade_delete(portfolio_id: str, trade_id: str):
    _portfolio_call(portfolio_service.delete_trade, portfolio_id, trade_id)
    return Response(status_code=204)


@app.post("/api/portfolios/{portfolio_id}/trades/{trade_id}/close")
def portfolio_trade_close(
    portfolio_id: str,
    trade_id: str,
    payload: dict | None = None,
):
    quantity = (payload or {}).get("quantity")
    return _portfolio_call(
        lambda: portfolio_service.close_trade(
            portfolio_id, trade_id, quantity
        ).to_dict()
    )


@app.post(
    "/api/portfolios/{portfolio_id}/trades/from-product-ticket",
    status_code=201,
)
@app.post("/api/portfolios/{portfolio_id}/trades/from-ticket", status_code=201)
@app.post("/api/portfolios/{portfolio_id}/add-from-product", status_code=201)
def portfolio_add_product_ticket(
    portfolio_id: str,
    payload: dict,
    product_id: str | None = None,
):
    selected = product_id or payload.get("product_id") or payload.get("product")
    if not selected:
        raise HTTPException(422, "product_id is required")
    ticket = payload.get("ticket", {
        key: value
        for key, value in payload.items()
        if key not in {"product_id", "product", "trade", "trade_overrides"}
    })
    overrides = payload.get("trade_overrides", payload.get("trade"))
    return _portfolio_call(
        lambda: portfolio_service.add_product_ticket(
            portfolio_id,
            selected,
            ticket,
            trade_overrides=overrides,
        ).to_dict()
    )


@app.get("/api/portfolios/{portfolio_id}/valuation")
@app.get("/api/portfolios/{portfolio_id}/value")
def portfolio_valuation(portfolio_id: str):
    return _portfolio_call(
        lambda: portfolio_service.valuation(portfolio_id).to_dict()
    )


@app.get("/api/portfolios/{portfolio_id}/export")
def portfolio_export(portfolio_id: str, format: str = "json"):
    try:
        content = portfolio_service.export_portfolio(portfolio_id, format)
        media_type = "text/csv" if format.lower() == "csv" else "application/json"
        return PlainTextResponse(
            content,
            media_type=media_type,
            headers={
                "Content-Disposition": (
                    f'attachment; filename="{portfolio_id}.{format.lower()}"'
                )
            },
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("Portfolio export unavailable")
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.post("/api/portfolios/import", status_code=201)
async def portfolio_import(
    request: Request,
    format: str = "auto",
    name: str | None = None,
):
    source = await request.body()
    return _portfolio_call(
        lambda: [
            _portfolio_payload(portfolio)
            for portfolio in portfolio_service.import_portfolio(
                source,
                import_format=format,
                name=name,
            )
        ]
    )


@app.get("/api/pnl/demo/cases")
def pnl_demo_cases():
            return {"cases": pnl_service.cases()}


@app.post("/api/pnl/trades", status_code=201)
def daily_trade_book(payload: dict[str, str]):
    return _portfolio_call(
        lambda: _portfolio_payload(portfolio_service.import_desk_trades(
            payload.get("csv", ""), payload.get("name", "")
        ))
    )


@app.post("/api/pnl/close")
def reconcile_daily_close(payload: dict[str, str]):
    import csv

    from .close import daily_close

    try:
        return daily_close(payload.get("csv", ""))
    except (ValueError, csv.Error) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/pnl/demo/run-all")
def pnl_demo_run_all():
            try:
                return {"cases": pnl_service.run_all_demo()}
            except (ValueError, KeyError, ArithmeticError) as exc:
                raise HTTPException(422, str(exc)) from exc
            except Exception as exc:
                logging.exception("P&L demo unavailable")
                raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.post("/api/pnl/demo/{case_id}")
def pnl_demo_run(case_id: int, reveal: bool = False):
            try:
                return pnl_service.run_demo(case_id, reveal=reveal)
            except KeyError as exc:
                raise HTTPException(404, f"Unknown demo case {case_id}") from exc
            except (ValueError, ArithmeticError) as exc:
                raise HTTPException(422, str(exc)) from exc


@app.post("/api/pnl/portfolios/{portfolio_id}/run")
def pnl_portfolio_run(portfolio_id: str, payload: dict):
            try:
                return pnl_service.run(portfolio_id, payload)
            except KeyError as exc:
                raise HTTPException(404, str(exc.args[0])) from exc
            except (ValueError, ArithmeticError) as exc:
                raise HTTPException(422, str(exc)) from exc
            except Exception as exc:
                logging.exception("P&L attribution unavailable")
                raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.post("/api/pnl/runs", status_code=201)
def pnl_save_run(payload: dict):
            try:
                return pnl_service.save(payload)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc


@app.post("/api/pnl/runs/{run_id}/rerun", status_code=201)
def pnl_save_rerun(run_id: str, payload: dict, reason: str):
    try:
                return pnl_service.save_rerun(run_id, payload, reason)
    except KeyError as exc:
                raise HTTPException(404, str(exc.args[0])) from exc
    except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc


@app.get("/api/pnl/runs")
def pnl_run_history(limit: int = 100):
            return {"runs": pnl_service.history(limit)}


@app.get("/api/pnl/runs/{run_id}")
def pnl_get_run(run_id: str):
            try:
                return pnl_service.get_run(run_id)
            except KeyError as exc:
                raise HTTPException(404, "P&L run was not found") from exc


@app.post("/api/pnl/exceptions")
def pnl_exception(payload: dict):
            exception_id = str(payload.get("exception_id") or "")
            run_id = str(payload.get("run_id") or "")
            if not exception_id or not run_id:
                raise HTTPException(422, "exception_id and run_id are required")
            return pnl_service.store.add_exception(
                exception_id,
                run_id,
                payload.get("trade_id"),
                payload.get("payload", payload),
                payload.get("note", ""),
            )


@app.get("/api/pnl/runs/{run_id}/exceptions")
def pnl_exceptions(run_id: str):
            try:
                return {"exceptions": pnl_service.exceptions(run_id)}
            except KeyError as exc:
                raise HTTPException(404, str(exc.args[0])) from exc


@app.post("/api/pnl/exceptions/{exception_id}/transition")
def pnl_transition_exception(exception_id: str, payload: dict):
            try:
                return pnl_service.transition_exception(
                    exception_id,
                    str(payload.get("status") or ""),
                    str(payload.get("justification") or ""),
                    str(payload.get("reviewer") or "local-reviewer"),
                )
            except KeyError as exc:
                raise HTTPException(404, str(exc.args[0])) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc


@app.get("/api/pnl/runs/{run_id}/export")
def pnl_export_run(run_id: str, format: str = "json"):
            try:
                payload = pnl_service.get_run(run_id)
            except KeyError as exc:
                raise HTTPException(404, "P&L run was not found") from exc
            exporters = {
                "json": (run_json, "application/json"),
                "csv": (run_csv, "text/csv"),
                "pdf": (run_pdf, "application/pdf"),
                "xlsx": (
                    run_excel,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            }
            if format.lower() not in exporters:
                raise HTTPException(422, "format must be json, csv, xlsx or pdf")
            exporter, media_type = exporters[format.lower()]
            content = exporter(payload)
            return Response(
                content,
                media_type=media_type,
                headers={
                    "Content-Disposition": (
                        f'attachment; filename="{run_id}.{format.lower()}"'
                    )
                },
            )


@app.get("/api/validation/catalog")
def validation_catalog():
    return model_validation_service.catalog()


@app.post("/api/validation/run")
def validation_run(payload: dict):
    try:
        return model_validation_service.run(
            scopes=payload.get("scopes"),
            instrument=payload.get("instrument"),
            fast_only=bool(payload.get("fast_only", True)),
            ticket=payload.get("ticket"),
        )
    except KeyError as exc:
        raise HTTPException(422, str(exc.args[0])) from exc
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.exception("Independent model validation unavailable")
        raise HTTPException(503, f"{type(exc).__name__}: {exc}") from exc


@app.get("/api/valuation-control/portfolios")
def valuation_control_portfolios():
    return [
        {
            **_portfolio_payload(portfolio),
            "open_trade_count": len(portfolio.open_trades),
        }
        for portfolio in portfolio_service.list_portfolios()
    ]


@app.get("/api/valuation-control/demo/cases")
def valuation_control_demo_cases():
    return {"cases": valuation_control_service.cases()}


@app.post("/api/valuation-control/demo/run-all")
def valuation_control_demo_run_all():
    try:
        return valuation_control_service.run_all_demo()
    except (ValueError, KeyError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/valuation-control/demo/{case_id}")
def valuation_control_demo_run(case_id: int, reveal: bool = False):
    try:
        return valuation_control_service.run_demo(case_id, reveal=reveal)
    except KeyError as exc:
        raise HTTPException(404, f"Unknown Valuation Control case {case_id}") from exc
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/valuation-control/portfolios/{portfolio_id}/run")
def valuation_control_portfolio_run(portfolio_id: str, payload: dict):
    try:
        return valuation_control_service.run(portfolio_id, payload)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/valuation-control/portfolios/{portfolio_id}/trades/{trade_id}/validation")
def valuation_control_trade_validation(portfolio_id: str, trade_id: str):
    try:
        return valuation_control_service.validate_trade(portfolio_id, trade_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc


@app.post("/api/valuation-control/portfolios/{portfolio_id}/marks/import")
async def valuation_control_import_marks(
    portfolio_id: str, request: Request, format: str = "csv"
):
    try:
        return valuation_control_service.import_marks(
            portfolio_id, await request.body(), format
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/valuation-control/templates/{kind}")
def valuation_control_template(kind: str):
    try:
        content, media_type = valuation_control_service.templates(kind)
        return PlainTextResponse(
            content,
            media_type=media_type,
            headers={
                "Content-Disposition": (
                    f'attachment; filename="valuation_control_{kind}.'
                    f'{"json" if kind == "json" else "csv"}"'
                )
            },
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/valuation-control/runs", status_code=201)
def valuation_control_save_run(payload: dict):
    try:
        return valuation_control_service.save(payload)
    except (KeyError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/valuation-control/runs/{run_id}/corrected", status_code=201)
def valuation_control_save_corrected(run_id: str, payload: dict, reason: str):
    try:
        return valuation_control_service.save_corrected(run_id, payload, reason)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/valuation-control/runs")
def valuation_control_history(limit: int = 100):
    return {"runs": valuation_control_service.history(limit)}


@app.get("/api/valuation-control/runs/{run_id}")
def valuation_control_get_run(run_id: str):
    try:
        return valuation_control_service.get(run_id)
    except KeyError:
        raise HTTPException(404, "Valuation Control run was not found") from None


@app.get("/api/valuation-control/runs/{run_id}/exceptions")
def valuation_control_run_exceptions(run_id: str):
    try:
        return {"exceptions": valuation_control_service.exceptions(run_id)}
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc


@app.get("/api/valuation-control/portfolios/{portfolio_id}/pnl-exceptions")
def valuation_control_linked_pnl_exceptions(portfolio_id: str):
    matches = []
    for run in pnl_service.history(100):
        manifest = run.get("run", run)
        if manifest.get("portfolio_id") != portfolio_id:
            continue
        matches.extend(pnl_service.exceptions(manifest["run_id"]))
    return {"exceptions": matches}


@app.post("/api/valuation-control/exceptions/{exception_id}/transition")
def valuation_control_transition_exception(exception_id: str, payload: dict):
    try:
        return valuation_control_service.transition_exception(
            exception_id,
            str(payload.get("status") or ""),
            str(payload.get("justification") or ""),
            str(payload.get("reviewer") or "local-reviewer"),
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/valuation-control/runs/{run_id}/export")
def valuation_control_export(run_id: str, format: str = "json"):
    try:
        payload = valuation_control_service.get(run_id)
        content = export_valuation_control(payload, format)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    media_types = {
        "json": "application/json",
        "csv": "text/csv",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "pdf": "application/pdf",
    }
    return Response(
        content,
        media_type=media_types[format.lower()],
        headers={
            "Content-Disposition": (
                f'attachment; filename="{run_id}.{format.lower()}"'
            )
        },
    )


@app.get("/vendor/plotly.min.js", include_in_schema=False)
def plotly_bundle():
    import plotly

    path = (
        Path(plotly.__file__).parent
        / "package_data"
        / "plotly.min.js"
    )
    if not path.exists():
        raise HTTPException(503, "Plotly bundle is unavailable.")
    return FileResponse(path, media_type="application/javascript")


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
