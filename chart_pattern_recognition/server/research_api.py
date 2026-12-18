"""策略清单、回测与研究台账只读路由。"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException

from ..market.binance import BinanceError
from ..research.ledger import DEFAULT_FAMILY_BUDGET, LedgerBudgetExceeded
from ..strategy import (
    AccountConfig,
    AccountSizing,
    BacktestQuery,
    CorpusNotFoundError,
    HoldoutRejectedError,
    InvalidParamsError,
    UnknownStrategyError,
    get_strategy,
    list_strategies,
    run_query,
)
from . import backtest_presenters, request_params, windows
from .research import load_snapshot, snapshot_to_dict, strategy_desk, trials_to_dict
from .research_schemas import (
    ResearchOverviewResponse,
    ResearchTrialsResponse,
    TrialRowDTO,
)
from .strategy_schemas import (
    BacktestRequest,
    BacktestResponse,
    StrategyDeskResponse,
    StrategyDeskRowDTO,
    StrategyListResponse,
)

router = APIRouter()

LEDGER_PATH = Path("evidence/trials.jsonl")


@router.get("/api/strategies", response_model=StrategyListResponse)
def get_strategies() -> StrategyListResponse:
    """返回注册表中的全部策略及其参数元数据。"""
    return StrategyListResponse(
        strategies=[backtest_presenters.strategy_row_dto(strategy) for strategy in list_strategies()]
    )


@router.post("/api/backtest", response_model=BacktestResponse)
def post_backtest(request: BacktestRequest) -> BacktestResponse:
    """跑一次回测；只有 holdout 会写台账。"""
    instrument = request_params.instrument_from_request(request.symbol, request.market)
    request_params.validate_interval(request.interval)
    query = BacktestQuery(
        strategy_id=request.strategy_id,
        instrument=instrument,
        interval=request.interval,
        params=dict(request.params),
        segment=request.segment,
        start=windows.parse_day(request.start),
        end=windows.parse_day(request.end),
        marker_start=request.marker_start,
        marker_end=request.marker_end,
        acknowledge_holdout=request.acknowledge_holdout,
        fee=request.fee,
        slippage=request.slippage,
        account=AccountConfig(
            initial_capital=request.account.initial_capital,
            sizing=AccountSizing(request.account.sizing),
            order_notional=request.account.order_notional,
            leverage_long=request.account.leverage_long,
            leverage_short=request.account.leverage_short,
        ),
        all_history=request.all_history,
    )
    try:
        strategy = get_strategy(request.strategy_id)
        frame = windows.load_backtest_frame(instrument, request)
        htf = windows.load_htf_frame(
            instrument,
            interval=request.interval,
            params=request.params,
            start=windows.parse_day(request.start),
            end=windows.parse_day(request.end),
            bars=request.bars,
            strategy=strategy,
            all_history=request.all_history,
        )
        run = run_query(query, frame=frame, htf_frame=htf, ledger_path=LEDGER_PATH)
    except UnknownStrategyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CorpusNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (HoldoutRejectedError, LedgerBudgetExceeded) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (InvalidParamsError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BinanceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return backtest_presenters.backtest_response(run)


@router.get("/api/research/strategies", response_model=StrategyDeskResponse)
def get_research_strategies() -> StrategyDeskResponse:
    """研究台：策略列表 + 由证据/台账推导的状态标签。"""
    snapshot = load_snapshot()
    rows = strategy_desk(snapshot, list_strategies())
    return StrategyDeskResponse(
        as_of=snapshot.as_of,
        strategies=[StrategyDeskRowDTO.model_validate(row) for row in rows],
    )


@router.get("/api/research/overview", response_model=ResearchOverviewResponse)
def get_research_overview() -> ResearchOverviewResponse:
    """返回 Tier 计数、全局 M 与各 family 预算；只读证据目录。"""
    snapshot = load_snapshot()
    return ResearchOverviewResponse.model_validate(snapshot_to_dict(snapshot))


@router.get("/api/research/trials", response_model=ResearchTrialsResponse)
def get_research_trials() -> ResearchTrialsResponse:
    """返回试验台账；`m_global` 是 FDR 应使用的 M。"""
    snapshot = load_snapshot()
    return ResearchTrialsResponse(
        as_of=snapshot.as_of,
        m_global=max(1, snapshot.attempts),
        budget=DEFAULT_FAMILY_BUDGET,
        records=[
            TrialRowDTO.model_validate(item) for item in trials_to_dict(snapshot)
        ],
    )
