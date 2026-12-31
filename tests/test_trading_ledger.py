"""L6 交易账本：账户隔离、事务、命令幂等与状态推进。"""

from __future__ import annotations

from pathlib import Path

import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.trading.enums import (
    AccountKind,
    AccountStatus,
    CommandAction,
    CommandStatus,
    ExitReason,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionStatus,
    RunStatus,
)
from chart_pattern_recognition.trading.ledger import (
    ExecutionPlan,
    TradingConflict,
    TradingLedger,
    TradingReader,
)
from chart_pattern_recognition.trading.models import (
    Fill,
    Order,
    Position,
    new_fill_id,
    new_order_id,
    new_position_id,
    utc_now,
)

_INSTRUMENT = Instrument(Market.USDM, "BTCUSDT")
_BAR_TIME = 1_760_000_000


def _balance(ledger: TradingLedger, account_id: str) -> float:
    account = ledger.get_account(account_id)
    assert account is not None, "账户应存在"
    return account.balance


def _make_account(ledger: TradingLedger, label: str = "paper-a", balance: float = 10_000.0):
    return ledger.create_account(
        label=label,
        initial_balance=balance,
        kind=AccountKind.PAPER,
        market=Market.USDM,
    )


def _make_run(ledger: TradingLedger, account_id: str):
    return ledger.create_run(
        account_id=account_id,
        strategy_id="test_strategy",
        strategy_version="1",
        instrument=_INSTRUMENT,
        interval="1h",
        params={"atr_multiple": 1.0},
        per_order_notional=100.0,
        qty_step=0.001,
        min_notional=5.0,
        fee=0.0005,
        slippage=0.0002,
        max_bars=50_000,
    )


def _open_plan(account_id: str, run_id: str, *, entry_price: float = 100.0) -> ExecutionPlan:
    now = utc_now()
    quantity = 1.0
    fee = entry_price * quantity * 0.0005
    position = Position(
        id=new_position_id(),
        account_id=account_id,
        run_id=run_id,
        instrument=_INSTRUMENT,
        position_side=PositionSide.LONG,
        quantity=quantity,
        entry_price=entry_price,
        entry_fee=fee,
        entry_time=_BAR_TIME,
        status=PositionStatus.OPEN,
        exit_price=None,
        exit_time=None,
        exit_reason=None,
        realized_pnl=0.0,
        fees=fee,
        created_at=now,
        updated_at=now,
    )
    order = Order(
        id=new_order_id(),
        account_id=account_id,
        run_id=run_id,
        position_id=position.id,
        instrument=_INSTRUMENT,
        side=OrderSide.BUY,
        position_side=PositionSide.LONG,
        type=OrderType.MARKET,
        quantity=quantity,
        reference_price=entry_price,
        status=OrderStatus.FILLED,
        reason="open",
        signal_bar_time=_BAR_TIME,
        created_at=now,
        updated_at=now,
    )
    fill = Fill(
        id=new_fill_id(),
        order_id=order.id,
        account_id=account_id,
        run_id=run_id,
        position_id=position.id,
        side=OrderSide.BUY,
        quantity=quantity,
        price=entry_price,
        fee=fee,
        slippage_cost=0.0,
        realized_pnl=0.0,
        ts=_BAR_TIME,
    )
    return ExecutionPlan(
        order=order,
        fill=fill,
        position=position,
        account_balance=10_000.0 - fee,
    )


def _close_plan(
    account_id: str,
    run_id: str,
    position: Position,
    *,
    exit_price: float = 110.0,
    balance: float = 10_009.8,
) -> ExecutionPlan:
    now = utc_now()
    gross = (exit_price - position.entry_price) * position.quantity
    exit_fee = exit_price * position.quantity * 0.0005
    closed = Position(
        id=position.id,
        account_id=position.account_id,
        run_id=position.run_id,
        instrument=position.instrument,
        position_side=position.position_side,
        quantity=0.0,
        entry_price=position.entry_price,
        entry_fee=position.entry_fee,
        entry_time=position.entry_time,
        status=PositionStatus.CLOSED,
        exit_price=exit_price,
        exit_time=_BAR_TIME + 3600,
        exit_reason=ExitReason.TARGET,
        realized_pnl=gross - position.entry_fee - exit_fee,
        fees=position.entry_fee + exit_fee,
        created_at=position.created_at,
        updated_at=now,
    )
    order = Order(
        id=new_order_id(),
        account_id=account_id,
        run_id=run_id,
        position_id=position.id,
        instrument=_INSTRUMENT,
        side=OrderSide.SELL,
        position_side=PositionSide.LONG,
        type=OrderType.MARKET,
        quantity=position.quantity,
        reference_price=exit_price,
        status=OrderStatus.FILLED,
        reason="target",
        signal_bar_time=_BAR_TIME + 3600,
        created_at=now,
        updated_at=now,
    )
    fill = Fill(
        id=new_fill_id(),
        order_id=order.id,
        account_id=account_id,
        run_id=run_id,
        position_id=position.id,
        side=OrderSide.SELL,
        quantity=position.quantity,
        price=exit_price,
        fee=exit_fee,
        slippage_cost=0.0,
        realized_pnl=gross,
        ts=_BAR_TIME + 3600,
    )
    return ExecutionPlan(
        order=order,
        fill=fill,
        position=closed,
        account_balance=balance,
    )


def test_create_account_persists_fields(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    account = _make_account(ledger)

    assert account.kind is AccountKind.PAPER
    assert account.status is AccountStatus.ACTIVE
    assert account.market is Market.USDM
    assert account.balance == pytest.approx(10_000.0)
    assert ledger.get_account(account.id) == account
    ledger.close()


def test_account_isolation_between_paper_accounts(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    first = _make_account(ledger, "paper-a")
    second = _make_account(ledger, "paper-b")
    first_run = _make_run(ledger, first.id)
    _make_run(ledger, second.id)

    ledger.record_execution(_open_plan(first.id, first_run.id))

    assert ledger.get_open_position(first.id, _INSTRUMENT) is not None
    assert ledger.get_open_position(second.id, _INSTRUMENT) is None
    assert _balance(ledger, first.id) < _balance(ledger, second.id)
    assert len(ledger.list_orders(account_id=first.id)) == 1
    assert len(ledger.list_orders(account_id=second.id)) == 0
    ledger.close()


def test_duplicate_active_run_is_rejected(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    account = _make_account(ledger)
    _make_run(ledger, account.id)

    with pytest.raises(TradingConflict, match="同一账户同一标的"):
        _make_run(ledger, account.id)
    ledger.close()


def test_open_and_close_position_updates_balance_and_pnl(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    account = _make_account(ledger)
    run = _make_run(ledger, account.id)

    ledger.record_execution(_open_plan(account.id, run.id))
    position = ledger.get_open_position(account.id, _INSTRUMENT)
    assert position is not None
    assert position.quantity == pytest.approx(1.0)

    ledger.record_execution(_close_plan(account.id, run.id, position))

    closed = ledger.get_position(position.id)
    assert closed is not None
    assert closed.status is PositionStatus.CLOSED
    assert closed.quantity == 0.0
    assert closed.realized_pnl > 0.0
    assert ledger.get_open_position(account.id, _INSTRUMENT) is None
    assert _balance(ledger, account.id) == pytest.approx(10_009.8)
    ledger.close()


def test_position_insert_failure_rolls_back_order(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    account = _make_account(ledger)
    run = _make_run(ledger, account.id)
    ledger.record_execution(_open_plan(account.id, run.id))

    conflicting = _open_plan(account.id, run.id)
    with pytest.raises(TradingConflict):
        ledger.record_execution(conflicting)

    order_ids = {order.id for order in ledger.list_orders(account_id=account.id)}
    assert conflicting.order.id not in order_ids
    ledger.close()


def test_command_is_idempotent_and_claimed_once(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    account = _make_account(ledger)
    run = _make_run(ledger, account.id)

    first = ledger.submit_command(
        account_id=account.id,
        run_id=run.id,
        action=CommandAction.PAUSE,
        idempotency_key="pause-1",
    )
    second = ledger.submit_command(
        account_id=account.id,
        run_id=run.id,
        action=CommandAction.PAUSE,
        idempotency_key="pause-1",
    )

    assert first.id == second.id
    assert len(ledger.list_commands(run_id=run.id)) == 1

    claimed = ledger.claim_pending_commands(limit=10)
    assert [command.id for command in claimed] == [first.id]
    assert ledger.claim_pending_commands(limit=10) == []

    ledger.finish_command(first.id, CommandStatus.SUCCEEDED, result="ok")
    stored = ledger.get_command(first.id)
    assert stored is not None
    assert stored.status is CommandStatus.SUCCEEDED
    assert stored.result == "ok"
    ledger.close()


def test_reset_stale_commands_marks_running_failed(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    account = _make_account(ledger)
    run = _make_run(ledger, account.id)
    command = ledger.submit_command(
        account_id=account.id,
        run_id=run.id,
        action=CommandAction.CLOSE_ALL,
    )
    ledger.claim_pending_commands(limit=1)

    ledger.reset_stale_commands()

    stored = ledger.get_command(command.id)
    assert stored is not None
    assert stored.status is CommandStatus.FAILED
    assert stored.result == "runtime restarted"
    ledger.close()


def test_run_last_bar_time_and_status_round_trip(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    account = _make_account(ledger)
    run = _make_run(ledger, account.id)

    ledger.update_run_state(
        run.id,
        status=RunStatus.PAUSED,
        last_bar_time=_BAR_TIME,
        last_error="temporary",
    )

    stored = ledger.get_run(run.id)
    assert stored is not None
    assert stored.status is RunStatus.PAUSED
    assert stored.last_bar_time == _BAR_TIME
    assert stored.last_error == "temporary"
    ledger.close()


def test_reader_returns_empty_when_database_missing(tmp_path: Path) -> None:
    reader = TradingReader(tmp_path / "missing.db")

    assert reader.list_accounts() == []
    assert reader.list_runs() == []
    assert reader.list_positions() == []
    reader.close()


def test_equity_snapshot_appends(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    account = _make_account(ledger)
    run = _make_run(ledger, account.id)

    ledger.append_equity(
        account_id=account.id,
        run_id=run.id,
        ts=_BAR_TIME,
        balance=10_000.0,
        margin_used=100.0,
        unrealized=2.5,
        equity=10_002.5,
    )

    reader = TradingReader(tmp_path / "trading.db")
    points = reader.list_equity(account.id)
    assert len(points) == 1
    assert points[0].equity == pytest.approx(10_002.5)
    reader.close()
    ledger.close()
