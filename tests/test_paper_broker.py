"""L6 PaperBroker：1x 保证金、手续费、滑点、拒单与账户隔离。"""

from __future__ import annotations

from pathlib import Path

import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.trading.enums import (
    AccountKind,
    ExitReason,
    OrderStatus,
    PositionSide,
    PositionStatus,
)
from chart_pattern_recognition.trading.ledger import TradingConflict, TradingLedger
from chart_pattern_recognition.trading.paper import PaperBroker

_INSTRUMENT = Instrument(Market.USDM, "BTCUSDT")
_BAR_TIME = 1_760_000_000


def _balance(ledger: TradingLedger, account_id: str) -> float:
    account = ledger.get_account(account_id)
    assert account is not None, "账户应存在"
    return account.balance


def _setup(
    tmp_path: Path,
    *,
    balance: float = 10_000.0,
    notional: float = 100.0,
    min_notional: float = 5.0,
):
    ledger = TradingLedger(tmp_path / "trading.db")
    account = ledger.create_account(
        label="paper-a",
        initial_balance=balance,
        kind=AccountKind.PAPER,
        market=Market.USDM,
    )
    run = ledger.create_run(
        account_id=account.id,
        strategy_id="test_strategy",
        strategy_version="1",
        instrument=_INSTRUMENT,
        interval="1h",
        params={},
        per_order_notional=notional,
        qty_step=0.001,
        min_notional=min_notional,
        fee=0.0005,
        slippage=0.0002,
        max_bars=50_000,
    )
    broker = PaperBroker(ledger)
    return ledger, broker, account, run


def test_open_long_applies_slippage_and_fee(tmp_path: Path) -> None:
    ledger, broker, account, run = _setup(tmp_path)

    result = broker.open_position(
        run=run,
        position_side=PositionSide.LONG,
        reference_price=100.0,
        signal_bar_time=_BAR_TIME,
    )

    assert result.accepted, result.reason
    assert result.position is not None
    assert result.position.quantity == pytest.approx(1.0)
    assert result.position.entry_price == pytest.approx(100.02)
    assert result.position.entry_fee == pytest.approx(0.05001)
    assert result.fill is not None
    assert result.fill.price == pytest.approx(100.02)
    assert result.fill.slippage_cost == pytest.approx(0.02)
    assert _balance(ledger, account.id) == pytest.approx(9_999.94999)
    ledger.close()


def test_close_long_realizes_profit_and_updates_balance(tmp_path: Path) -> None:
    ledger, broker, account, run = _setup(tmp_path)
    opened = broker.open_position(
        run=run,
        position_side=PositionSide.LONG,
        reference_price=100.0,
        signal_bar_time=_BAR_TIME,
    )
    assert opened.position is not None

    closed = broker.close_position(
        run=run,
        position=opened.position,
        reference_price=110.0,
        signal_bar_time=_BAR_TIME + 3600,
        exit_reason=ExitReason.TARGET,
    )

    assert closed.accepted, closed.reason
    assert closed.position is not None
    assert closed.position.status is PositionStatus.CLOSED
    assert closed.position.quantity == 0.0
    assert closed.position.exit_price == pytest.approx(109.978)
    assert closed.position.realized_pnl == pytest.approx(9.853001)
    assert _balance(ledger, account.id) == pytest.approx(10_009.853001)
    ledger.close()


def test_short_profit_direction(tmp_path: Path) -> None:
    ledger, broker, account, run = _setup(tmp_path)
    opened = broker.open_position(
        run=run,
        position_side=PositionSide.SHORT,
        reference_price=100.0,
        signal_bar_time=_BAR_TIME,
    )
    assert opened.position is not None
    assert opened.position.entry_price == pytest.approx(99.98)

    closed = broker.close_position(
        run=run,
        position=opened.position,
        reference_price=90.0,
        signal_bar_time=_BAR_TIME + 3600,
        exit_reason=ExitReason.STOP,
    )

    assert closed.position is not None
    assert closed.position.realized_pnl == pytest.approx(9.867001)
    assert _balance(ledger, account.id) == pytest.approx(10_009.867001)
    ledger.close()


def test_insufficient_margin_rejects_order(tmp_path: Path) -> None:
    ledger, broker, account, run = _setup(tmp_path, balance=50.0)

    result = broker.open_position(
        run=run,
        position_side=PositionSide.LONG,
        reference_price=100.0,
        signal_bar_time=_BAR_TIME,
    )

    assert not result.accepted
    assert result.reason == "INSUFFICIENT_MARGIN"
    assert result.order.status is OrderStatus.REJECTED
    assert ledger.get_open_position(account.id, _INSTRUMENT) is None
    assert _balance(ledger, account.id) == pytest.approx(50.0)
    assert len(ledger.list_orders(account_id=account.id)) == 1
    ledger.close()


def test_min_notional_rejects_order(tmp_path: Path) -> None:
    ledger, broker, account, run = _setup(tmp_path, notional=4.0)

    result = broker.open_position(
        run=run,
        position_side=PositionSide.LONG,
        reference_price=100.0,
        signal_bar_time=_BAR_TIME,
    )

    assert not result.accepted
    assert result.reason == "MIN_NOTIONAL"
    assert ledger.get_open_position(account.id, _INSTRUMENT) is None
    ledger.close()


def test_qty_rounds_to_zero_rejects_order(tmp_path: Path) -> None:
    # 0.05 / 100 = 0.0005，按 0.001 步长向下取整为 0
    ledger, broker, _account, run = _setup(tmp_path, notional=0.05, min_notional=0.0)

    result = broker.open_position(
        run=run,
        position_side=PositionSide.LONG,
        reference_price=100.0,
        signal_bar_time=_BAR_TIME,
    )

    assert not result.accepted
    assert result.reason == "QUANTITY_ROUNDED_TO_ZERO"
    ledger.close()


def test_duplicate_close_is_rejected(tmp_path: Path) -> None:
    ledger, broker, _account, run = _setup(tmp_path)
    opened = broker.open_position(
        run=run,
        position_side=PositionSide.LONG,
        reference_price=100.0,
        signal_bar_time=_BAR_TIME,
    )
    assert opened.position is not None
    broker.close_position(
        run=run,
        position=opened.position,
        reference_price=110.0,
        signal_bar_time=_BAR_TIME + 3600,
        exit_reason=ExitReason.TARGET,
    )

    with pytest.raises(TradingConflict, match="没有可平仓位"):
        broker.close_position(
            run=run,
            position=opened.position,
            reference_price=111.0,
            signal_bar_time=_BAR_TIME + 7200,
            exit_reason=ExitReason.SIGNAL,
        )
    ledger.close()


def test_account_isolation_between_brokers(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    first = ledger.create_account(
        label="paper-a", initial_balance=1_000.0, kind=AccountKind.PAPER
    )
    second = ledger.create_account(
        label="paper-b", initial_balance=1_000.0, kind=AccountKind.PAPER
    )
    first_run = ledger.create_run(
        account_id=first.id,
        strategy_id="s",
        strategy_version="1",
        instrument=_INSTRUMENT,
        interval="1h",
        params={},
        per_order_notional=100.0,
        qty_step=0.001,
        min_notional=5.0,
        fee=0.0005,
        slippage=0.0002,
        max_bars=50_000,
    )
    ledger.create_run(
        account_id=second.id,
        strategy_id="s",
        strategy_version="1",
        instrument=_INSTRUMENT,
        interval="1h",
        params={},
        per_order_notional=100.0,
        qty_step=0.001,
        min_notional=5.0,
        fee=0.0005,
        slippage=0.0002,
        max_bars=50_000,
    )
    broker = PaperBroker(ledger)

    broker.open_position(
        run=first_run,
        position_side=PositionSide.LONG,
        reference_price=100.0,
        signal_bar_time=_BAR_TIME,
    )

    assert ledger.get_open_position(first.id, _INSTRUMENT) is not None
    assert ledger.get_open_position(second.id, _INSTRUMENT) is None
    assert _balance(ledger, second.id) == pytest.approx(1_000.0)
    ledger.close()


def test_equity_includes_unrealized_pnl(tmp_path: Path) -> None:
    ledger, broker, account, run = _setup(tmp_path)
    broker.open_position(
        run=run,
        position_side=PositionSide.LONG,
        reference_price=100.0,
        signal_bar_time=_BAR_TIME,
    )

    equity = broker.equity(
        account_id=account.id,
        mark_prices={_INSTRUMENT.key: 105.0},
    )

    assert equity.balance == pytest.approx(9_999.94999)
    assert equity.margin_used == pytest.approx(100.02)
    assert equity.unrealized == pytest.approx(4.98)
    assert equity.equity == pytest.approx(10_004.92999)
    ledger.close()
