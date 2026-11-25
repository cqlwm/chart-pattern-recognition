"""交易应用服务：账户/运行创建、参数校验与命令提交。

不 import FastAPI；API 层只做 DTO 转换。P0 只允许 paper 账户与 USDT-M 永续。
"""

from __future__ import annotations

import math
from collections.abc import Mapping

from ..instruments import Instrument, Market
from ..strategy.contracts import Strategy
from ..strategy.errors import InvalidParamsError, UnknownStrategyError
from ..strategy.registry import get_strategy, resolve_params
from .enums import AccountKind, AccountStatus, CommandAction
from .errors import TradingConflict, TradingNotFound, TradingValidationError
from .ledger import TradingLedger
from .models import Account, Command, StrategyRun

_P0_INTERVALS = ("1h", "4h")
_P0_MARKET = Market.USDM
_MAX_COST = 0.1


class TradingService:
    """交易用例层；每个请求可新建一个实例。"""

    def __init__(self, ledger: TradingLedger) -> None:
        self._ledger = ledger

    def create_paper_account(
        self,
        *,
        label: str,
        initial_balance: float,
        kind: AccountKind = AccountKind.PAPER,
        market: Market = _P0_MARKET,
    ) -> Account:
        if kind is not AccountKind.PAPER:
            raise TradingValidationError(
                "ACCOUNT_KIND_UNSUPPORTED",
                "P0 只支持本地模拟账户；实盘/测试网在 P1 接入",
            )
        if market is not _P0_MARKET:
            raise TradingValidationError(
                "MARKET_UNSUPPORTED", "P0 只支持 USDT-M 永续（usdm）"
            )
        return self._ledger.create_account(
            label=label,
            initial_balance=initial_balance,
            kind=kind,
            market=market,
        )

    def list_accounts(self, *, include_archived: bool = False) -> list[Account]:
        return self._ledger.list_accounts(include_archived=include_archived)

    def create_run(
        self,
        *,
        account_id: str,
        strategy_id: str,
        symbol: str,
        interval: str,
        params: Mapping[str, float] | None = None,
        market: Market = _P0_MARKET,
        per_order_notional: float = 100.0,
        qty_step: float = 0.001,
        min_notional: float = 5.0,
        fee: float = 0.0005,
        slippage: float = 0.0002,
        max_bars: int = 50_000,
    ) -> StrategyRun:
        account = self._ledger.get_account(account_id)
        if account is None:
            raise TradingNotFound("ACCOUNT_NOT_FOUND", f"账户不存在：{account_id}")
        if account.status is not AccountStatus.ACTIVE:
            raise TradingConflict("ACCOUNT_ARCHIVED", "账户已归档，不能创建策略运行")
        if account.kind is not AccountKind.PAPER:
            raise TradingValidationError(
                "ACCOUNT_KIND_UNSUPPORTED", "P0 只支持模拟账户运行策略"
            )
        if market is not _P0_MARKET or account.market is not _P0_MARKET:
            raise TradingValidationError(
                "MARKET_UNSUPPORTED", "P0 只支持 USDT-M 永续（usdm）"
            )
        if interval not in _P0_INTERVALS:
            raise TradingValidationError(
                "INTERVAL_UNSUPPORTED",
                f"P0 只支持 {' / '.join(_P0_INTERVALS)}，实际 {interval}",
            )
        strategy = self._resolve_strategy(strategy_id)
        if strategy.requires_htf:
            raise TradingValidationError(
                "HTF_UNSUPPORTED", f"P0 不支持需要上位周期的策略：{strategy.id}"
            )
        if interval not in strategy.intervals:
            raise TradingValidationError(
                "INTERVAL_UNSUPPORTED",
                f"策略 {strategy.id} 不支持周期 {interval}",
            )
        resolved = self._resolve_params(strategy, params or {})
        self._validate_sizing(
            per_order_notional=per_order_notional,
            qty_step=qty_step,
            min_notional=min_notional,
            fee=fee,
            slippage=slippage,
            max_bars=max_bars,
        )
        try:
            instrument = Instrument(market, symbol)
        except ValueError as exc:
            raise TradingValidationError("INSTRUMENT_INVALID", str(exc)) from exc
        existing = self._ledger.get_open_position(account.id, instrument)
        if existing is not None:
            raise TradingConflict(
                "POSITION_ALREADY_OPEN",
                f"{instrument.key} 已有未平仓持仓，请先平仓或恢复原运行",
            )
        return self._ledger.create_run(
            account_id=account.id,
            strategy_id=strategy.id,
            strategy_version=strategy.version,
            instrument=instrument,
            interval=interval,
            params=resolved,
            per_order_notional=per_order_notional,
            qty_step=qty_step,
            min_notional=min_notional,
            fee=fee,
            slippage=slippage,
            max_bars=max_bars,
        )

    def submit_command(
        self,
        *,
        run_id: str,
        action: CommandAction,
        idempotency_key: str | None = None,
    ) -> Command:
        run = self._ledger.get_run(run_id)
        if run is None:
            raise TradingNotFound("RUN_NOT_FOUND", f"运行不存在：{run_id}")
        if action not in (
            CommandAction.PAUSE,
            CommandAction.RESUME,
            CommandAction.CLOSE_ALL,
        ):
            raise TradingValidationError(
                "COMMAND_UNSUPPORTED",
                f"该接口只接受 pause / resume / close_all，实际 {action.value}",
            )
        return self._ledger.submit_command(
            account_id=run.account_id,
            run_id=run.id,
            action=action,
            idempotency_key=idempotency_key,
        )

    def kill_switch(
        self, *, account_id: str, idempotency_key: str | None = None
    ) -> Command:
        account = self._ledger.get_account(account_id)
        if account is None:
            raise TradingNotFound("ACCOUNT_NOT_FOUND", f"账户不存在：{account_id}")
        return self._ledger.submit_command(
            account_id=account.id,
            run_id=None,
            action=CommandAction.KILL_SWITCH,
            idempotency_key=idempotency_key,
        )

    def _resolve_strategy(self, strategy_id: str) -> Strategy:
        try:
            return get_strategy(strategy_id)
        except UnknownStrategyError as exc:
            raise TradingValidationError("STRATEGY_NOT_FOUND", str(exc)) from exc

    def _resolve_params(
        self, strategy: Strategy, params: Mapping[str, float]
    ) -> dict[str, float]:
        try:
            return resolve_params(strategy, params)
        except InvalidParamsError as exc:
            raise TradingValidationError("PARAMS_INVALID", str(exc)) from exc

    @staticmethod
    def _validate_sizing(
        *,
        per_order_notional: float,
        qty_step: float,
        min_notional: float,
        fee: float,
        slippage: float,
        max_bars: int,
    ) -> None:
        for label, value in (
            ("per_order_notional", per_order_notional),
            ("qty_step", qty_step),
            ("min_notional", min_notional),
        ):
            if not math.isfinite(value) or value <= 0.0:
                raise TradingValidationError(
                    "SIZING_INVALID", f"{label} 必须是大于 0 的有限数值"
                )
        for label, value in (("fee", fee), ("slippage", slippage)):
            if not math.isfinite(value) or not (0.0 <= value < _MAX_COST):
                raise TradingValidationError(
                    "COST_INVALID", f"{label} 必须在 [0, {_MAX_COST}) 内"
                )
        if max_bars < 60:
            raise TradingValidationError("MAX_BARS_INVALID", "max_bars 不能小于 60")
