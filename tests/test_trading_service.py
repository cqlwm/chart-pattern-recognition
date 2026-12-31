"""交易用例层：运行创建的前置条件与账户类型限制。"""

from __future__ import annotations

from pathlib import Path

import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.trading.enums import (
    AccountKind,
    ExitReason,
    PositionSide,
    RunStatus,
)
from chart_pattern_recognition.trading.errors import (
    TradingConflict,
    TradingValidationError,
)
from chart_pattern_recognition.trading.ledger import TradingLedger
from chart_pattern_recognition.trading.paper import PaperBroker
from chart_pattern_recognition.trading.service import TradingService

_INSTRUMENT = Instrument(Market.USDM, "BTCUSDT")
_BAR_TIME = 1_760_000_000


def _setup(tmp_path: Path) -> tuple[TradingLedger, TradingService, str, str]:
    ledger = TradingLedger(tmp_path / "trading.db")
    service = TradingService(ledger)
    account = service.create_paper_account(label="paper-a", initial_balance=10_000.0)
    run = service.create_run(
        account_id=account.id,
        strategy_id="alpha_breakout_no_overlap",
        symbol="BTCUSDT",
        interval="1h",
    )
    return ledger, service, account.id, run.id


def test_create_run_rejects_open_position_from_stopped_run(tmp_path: Path) -> None:
    ledger, service, account_id, run_id = _setup(tmp_path)
    run = ledger.get_run(run_id)
    assert run is not None
    broker = PaperBroker(ledger)
    result = broker.open_position(
        run=run,
        position_side=PositionSide.LONG,
        reference_price=100.0,
        signal_bar_time=_BAR_TIME,
    )
    assert result.accepted
    ledger.update_run_state(run_id, status=RunStatus.STOPPED)

    with pytest.raises(TradingConflict, match="已有未平仓持仓"):
        service.create_run(
            account_id=account_id,
            strategy_id="alpha_breakout_no_overlap",
            symbol="BTCUSDT",
            interval="1h",
        )
    ledger.close()


def test_create_run_rejects_htf_strategy(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    service = TradingService(ledger)
    account = service.create_paper_account(label="paper-a", initial_balance=10_000.0)

    with pytest.raises(TradingValidationError, match="上位周期"):
        service.create_run(
            account_id=account.id,
            strategy_id="alpha_double_break_fvg",
            symbol="BTCUSDT",
            interval="1h",
        )
    ledger.close()


def test_create_account_rejects_live_kind(tmp_path: Path) -> None:
    ledger = TradingLedger(tmp_path / "trading.db")
    service = TradingService(ledger)

    with pytest.raises(TradingValidationError, match="P0 只支持本地模拟账户"):
        service.create_paper_account(
            label="live",
            initial_balance=10_000.0,
            kind=AccountKind.LIVE,
        )
    ledger.close()


def test_close_position_frees_run_creation_slot(tmp_path: Path) -> None:
    ledger, service, account_id, run_id = _setup(tmp_path)
    run = ledger.get_run(run_id)
    assert run is not None
    broker = PaperBroker(ledger)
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
        reference_price=101.0,
        signal_bar_time=_BAR_TIME + 3600,
        exit_reason=ExitReason.SIGNAL,
    )
    ledger.update_run_state(run_id, status=RunStatus.STOPPED)

    created = service.create_run(
        account_id=account_id,
        strategy_id="alpha_breakout_no_overlap",
        symbol="BTCUSDT",
        interval="1h",
    )
    assert created.id != run_id
    ledger.close()
