"""交易 API：只读账本 + 账户/运行创建 + commands 控制面。

写操作只允许 `accounts` / `commands`；订单、成交、持仓、权益由交易运行时写入。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from ..trading.errors import (
    TradingConflict,
    TradingNotFound,
    TradingValidationError,
)
from ..trading.ledger import TradingLedger, TradingReader
from ..trading.models import Account, Command, Order, Position, StrategyRun
from ..trading.service import TradingService
from .trading_schemas import (
    AccountDTO,
    AccountListResponse,
    CommandDTO,
    CommandListResponse,
    CreateAccountRequest,
    CreateRunRequest,
    EquityPointDTO,
    EquityResponse,
    KillSwitchRequest,
    OrderDTO,
    OrderListResponse,
    PositionDTO,
    PositionListResponse,
    RunDTO,
    RunListResponse,
    SubmitCommandRequest,
    TradingHealthResponse,
    TradingOverviewResponse,
)

_db_path = Path(".data/trading/trading.db")
_ONLINE_SECONDS = 30.0

router = APIRouter(prefix="/api/trading", tags=["trading"])
_Readable = TradingReader | TradingLedger


def configure(db_path: str | Path) -> None:
    """测试/CLI 注入账本路径。"""
    global _db_path
    _db_path = Path(db_path)


def _now() -> datetime:
    return datetime.now(tz=UTC)


def _server_time() -> str:
    return _now().isoformat(timespec="seconds")


def _read[T](fn: Callable[[TradingReader], T]) -> T:
    reader = TradingReader(_db_path)
    try:
        return fn(reader)
    finally:
        reader.close()


def _write[T](fn: Callable[[TradingService, TradingLedger], T]) -> T:
    ledger = TradingLedger(_db_path)
    try:
        return fn(TradingService(ledger), ledger)
    finally:
        ledger.close()


def _handle_errors(exc: Exception) -> HTTPException:
    if isinstance(exc, TradingNotFound):
        return HTTPException(status_code=404, detail=exc.message)
    if isinstance(exc, TradingConflict):
        return HTTPException(status_code=409, detail=exc.message)
    if isinstance(exc, TradingValidationError):
        return HTTPException(status_code=422, detail=exc.message)
    return HTTPException(status_code=500, detail=str(exc))


def _is_online(heartbeat_at: str | None, now: datetime) -> bool:
    if heartbeat_at is None:
        return False
    try:
        stamp = datetime.fromisoformat(heartbeat_at)
    except ValueError:
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return (now - stamp).total_seconds() <= _ONLINE_SECONDS


def _account_dto(reader: _Readable, account: Account) -> AccountDTO:
    margin = reader.margin_used(account.id)
    points = reader.list_equity(account.id, limit=1)
    equity = points[-1].equity if points else account.balance
    return AccountDTO(
        id=account.id,
        kind=account.kind,
        venue=account.venue,
        market=account.market,
        label=account.label,
        status=account.status,
        initial_balance=account.initial_balance,
        balance=account.balance,
        available=account.balance - margin,
        margin_used=margin,
        equity=equity,
        created_at=account.created_at,
        updated_at=account.updated_at,
    )


def _run_dto(
    run: StrategyRun, heartbeat_at: str | None, now: datetime
) -> RunDTO:
    return RunDTO(
        id=run.id,
        account_id=run.account_id,
        strategy_id=run.strategy_id,
        strategy_version=run.strategy_version,
        market=run.instrument.market,
        symbol=run.instrument.symbol,
        interval=run.interval,
        params={name: float(value) for name, value in run.params.items()},
        per_order_notional=run.per_order_notional,
        qty_step=run.qty_step,
        min_notional=run.min_notional,
        fee=run.fee,
        slippage=run.slippage,
        max_bars=run.max_bars,
        status=run.status,
        desired_state=run.desired_state,
        last_bar_time=run.last_bar_time,
        last_error=run.last_error,
        online=_is_online(heartbeat_at, now),
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _position_dto(reader: _Readable, position: Position) -> PositionDTO:
    unrealized: float | None = None
    if position.is_open:
        snapshot = reader.latest_equity_for_run(position.run_id)
        unrealized = None if snapshot is None else snapshot.unrealized
    else:
        unrealized = 0.0
    return PositionDTO(
        id=position.id,
        account_id=position.account_id,
        run_id=position.run_id,
        market=position.instrument.market,
        symbol=position.instrument.symbol,
        position_side=position.position_side,
        quantity=position.quantity,
        entry_price=position.entry_price,
        entry_time=position.entry_time,
        status=position.status,
        exit_price=position.exit_price,
        exit_time=position.exit_time,
        exit_reason=position.exit_reason,
        realized_pnl=position.realized_pnl,
        fees=position.fees,
        unrealized=unrealized,
        created_at=position.created_at,
        updated_at=position.updated_at,
    )


def _order_dto(order: Order) -> OrderDTO:
    return OrderDTO(
        id=order.id,
        account_id=order.account_id,
        run_id=order.run_id,
        market=order.instrument.market,
        symbol=order.instrument.symbol,
        side=order.side,
        position_side=order.position_side,
        type=order.type,
        quantity=order.quantity,
        reference_price=order.reference_price,
        status=order.status,
        reason=order.reason,
        signal_bar_time=order.signal_bar_time,
        created_at=order.created_at,
    )


def _command_dto(command: Command) -> CommandDTO:
    return CommandDTO(
        id=command.id,
        account_id=command.account_id,
        run_id=command.run_id,
        action=command.action,
        status=command.status,
        result=command.result,
        idempotency_key=command.idempotency_key,
        requested_at=command.requested_at,
        started_at=command.started_at,
        finished_at=command.finished_at,
    )


@router.get("/accounts", response_model=AccountListResponse)
def list_accounts(
    include_archived: bool = Query(default=False),
) -> AccountListResponse:
    """账户列表；附带可用保证金与最新权益。"""
    return _read(
        lambda reader: AccountListResponse(
            accounts=[
                _account_dto(reader, account)
                for account in reader.list_accounts(
                    include_archived=include_archived
                )
            ]
        )
    )


@router.post("/accounts", response_model=AccountDTO)
def create_account(request: CreateAccountRequest) -> AccountDTO:
    """创建本地模拟账户；P0 拒绝 testnet/live。"""
    try:
        return _write(
            lambda service, ledger: _account_dto(
                ledger,
                service.create_paper_account(
                    label=request.label,
                    initial_balance=request.initial_balance,
                    kind=request.kind,
                    market=request.market,
                ),
            )
        )
    except (TradingNotFound, TradingConflict, TradingValidationError) as exc:
        raise _handle_errors(exc) from exc


@router.get("/runs", response_model=RunListResponse)
def list_runs(
    account_id: str | None = Query(default=None),
) -> RunListResponse:
    """策略运行列表；`online` 由运行器心跳推导。"""
    return _read(
        lambda reader: _runs_response(reader, account_id)
    )


def _runs_response(reader: TradingReader, account_id: str | None) -> RunListResponse:
    now = _now()
    heartbeats = {item.run_id: item.heartbeat_at for item in reader.list_heartbeats()}
    return RunListResponse(
        runs=[
            _run_dto(run, heartbeats.get(run.id), now)
            for run in reader.list_runs(account_id=account_id)
        ]
    )


@router.post("/runs", response_model=RunDTO)
def create_run(request: CreateRunRequest) -> RunDTO:
    """创建策略运行；P0 只允许 1h/4h、paper 账户与非 HTF 策略。"""
    try:
        return _write(
            lambda service, _ledger: _run_dto(
                service.create_run(
                    account_id=request.account_id,
                    strategy_id=request.strategy_id,
                    symbol=request.symbol,
                    interval=request.interval,
                    params=request.params,
                    market=request.market,
                    per_order_notional=request.per_order_notional,
                    qty_step=request.qty_step,
                    min_notional=request.min_notional,
                    fee=request.fee,
                    slippage=request.slippage,
                    max_bars=request.max_bars,
                ),
                None,
                _now(),
            )
        )
    except (TradingNotFound, TradingConflict, TradingValidationError) as exc:
        raise _handle_errors(exc) from exc


@router.post("/runs/{run_id}/commands", response_model=CommandDTO)
def submit_command(run_id: str, request: SubmitCommandRequest) -> CommandDTO:
    """提交 pause / resume / close_all；运行器轮询认领。"""
    try:
        return _write(
            lambda service, _ledger: _command_dto(
                service.submit_command(
                    run_id=run_id,
                    action=request.action,
                    idempotency_key=request.idempotency_key,
                )
            )
        )
    except (TradingNotFound, TradingConflict, TradingValidationError) as exc:
        raise _handle_errors(exc) from exc


@router.post("/accounts/{account_id}/kill-switch", response_model=CommandDTO)
def kill_switch(account_id: str, request: KillSwitchRequest) -> CommandDTO:
    """账户级 kill switch：先全平，再暂停该账户全部运行。"""
    try:
        return _write(
            lambda service, _ledger: _command_dto(
                service.kill_switch(
                    account_id=account_id,
                    idempotency_key=request.idempotency_key,
                )
            )
        )
    except (TradingNotFound, TradingConflict, TradingValidationError) as exc:
        raise _handle_errors(exc) from exc


@router.get("/positions", response_model=PositionListResponse)
def list_positions(
    account_id: str | None = Query(default=None),
    run_id: str | None = Query(default=None),
    active: bool = Query(default=True),
    limit: int = Query(default=200, ge=1, le=2000),
) -> PositionListResponse:
    """持仓列表；`active=true` 只返回未平仓。"""
    return _read(
        lambda reader: PositionListResponse(
            positions=[
                _position_dto(reader, position)
                for position in reader.list_positions(
                    account_id=account_id,
                    run_id=run_id,
                    open_only=active,
                    limit=limit,
                )
            ]
        )
    )


@router.get("/orders", response_model=OrderListResponse)
def list_orders(
    account_id: str | None = Query(default=None),
    run_id: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=2000),
) -> OrderListResponse:
    """订单流水；含拒单。"""
    return _read(
        lambda reader: OrderListResponse(
            orders=[
                _order_dto(order)
                for order in reader.list_orders(
                    account_id=account_id, run_id=run_id, limit=limit
                )
            ]
        )
    )


@router.get("/equity", response_model=EquityResponse)
def list_equity(
    account_id: str = Query(min_length=1),
    run_id: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=5000),
) -> EquityResponse:
    """账户或单个运行的权益曲线。"""
    return _read(
        lambda reader: EquityResponse(
            account_id=account_id,
            run_id=run_id,
            points=[
                EquityPointDTO(
                    ts=point.ts,
                    balance=point.balance,
                    margin_used=point.margin_used,
                    unrealized=point.unrealized,
                    equity=point.equity,
                )
                for point in reader.list_equity(
                    account_id, run_id=run_id, limit=limit
                )
            ],
        )
    )


@router.get("/commands", response_model=CommandListResponse)
def list_commands(
    account_id: str | None = Query(default=None),
    run_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
) -> CommandListResponse:
    """命令审计。"""
    return _read(
        lambda reader: CommandListResponse(
            commands=[
                _command_dto(command)
                for command in reader.list_commands(
                    account_id=account_id, run_id=run_id, limit=limit
                )
            ]
        )
    )


@router.get("/overview", response_model=TradingOverviewResponse)
def overview() -> TradingOverviewResponse:
    """交易台首屏：账户、运行、活跃持仓与最近订单。"""
    def build(reader: TradingReader) -> TradingOverviewResponse:
        now = _now()
        heartbeats = {
            item.run_id: item.heartbeat_at for item in reader.list_heartbeats()
        }
        runs = reader.list_runs()
        online = sum(
            1
            for run in runs
            if _is_online(heartbeats.get(run.id), now)
        )
        return TradingOverviewResponse(
            accounts=[
                _account_dto(reader, account) for account in reader.list_accounts()
            ],
            runs=[_run_dto(run, heartbeats.get(run.id), now) for run in runs],
            positions=[
                _position_dto(reader, position)
                for position in reader.list_positions(open_only=True, limit=200)
            ],
            recent_orders=[
                _order_dto(order)
                for order in reader.list_orders(limit=20)
            ],
            recent_commands=[
                _command_dto(command)
                for command in reader.list_commands(limit=50)
            ],
            online_runs=online,
            server_time=_server_time(),
        )

    return _read(build)


@router.get("/health", response_model=TradingHealthResponse)
def health() -> TradingHealthResponse:
    """交易账本与运行器心跳。"""
    if not _db_path.exists():
        return TradingHealthResponse(
            db_exists=False, online_runs=0, server_time=_server_time()
        )
    now = _now()
    online = _read(
        lambda reader: sum(
            1
            for heartbeat in reader.list_heartbeats()
            if _is_online(heartbeat.heartbeat_at, now)
        )
    )
    return TradingHealthResponse(
        db_exists=True, online_runs=online, server_time=_server_time()
    )
