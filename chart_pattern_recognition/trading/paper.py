"""L6 PaperBroker：1x 保证金的 bar 级模拟撮合。

只做领域计算与账本写入，不读行情、不做调度。成交价 = 参考价 × (1 ± 滑点)；
手续费按成交名义价值单边计；开仓要求可用保证金覆盖名义价值 + 手续费。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from .enums import (
    ExitReason,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionStatus,
)
from .errors import TradingConflict, TradingNotFound, TradingValidationError
from .ledger import ExecutionPlan, TradingLedger
from .models import (
    Account,
    Fill,
    Order,
    Position,
    StrategyRun,
    new_fill_id,
    new_order_id,
    new_position_id,
    utc_now,
)

_EPSILON = 1e-12


@dataclass(frozen=True, slots=True)
class PaperOrderResult:
    """一次 paper 下单结果；拒单也保留订单审计。"""

    accepted: bool
    reason: str
    order: Order
    fill: Fill | None
    position: Position | None


@dataclass(frozen=True, slots=True)
class AccountEquity:
    """账户权益快照（1x）。"""

    balance: float
    margin_used: float
    unrealized: float
    equity: float


class PaperBroker:
    """本地模拟撮合器；同一账本上的所有账户共用。"""

    def __init__(self, ledger: TradingLedger) -> None:
        self._ledger = ledger

    def open_position(
        self,
        *,
        run: StrategyRun,
        position_side: PositionSide,
        reference_price: float,
        signal_bar_time: int,
        reason: str = "open",
    ) -> PaperOrderResult:
        """按 `per_order_notional` 开仓；数量按 `qty_step` 向下取整。"""
        self._validate_price(reference_price)
        account = self._require_account(run)
        quantity = _round_down(
            Decimal(str(run.per_order_notional)) / Decimal(str(reference_price)),
            Decimal(str(run.qty_step)),
        )
        if quantity <= 0.0:
            return self._reject(
                run=run,
                position_side=position_side,
                quantity=0.0,
                reference_price=reference_price,
                signal_bar_time=signal_bar_time,
                reason="QUANTITY_ROUNDED_TO_ZERO",
                position_id=new_position_id(),
            )

        notional = quantity * reference_price
        if notional + _EPSILON < run.min_notional:
            return self._reject(
                run=run,
                position_side=position_side,
                quantity=quantity,
                reference_price=reference_price,
                signal_bar_time=signal_bar_time,
                reason="MIN_NOTIONAL",
                position_id=new_position_id(),
            )

        side = position_side.open_side()
        fill_price = _fill_price(reference_price, side, run.slippage)
        entry_fee = fill_price * quantity * run.fee
        available = account.balance - self._ledger.margin_used(account.id)
        required = notional + entry_fee
        if available + _EPSILON < required:
            return self._reject(
                run=run,
                position_side=position_side,
                quantity=quantity,
                reference_price=reference_price,
                signal_bar_time=signal_bar_time,
                reason="INSUFFICIENT_MARGIN",
                position_id=new_position_id(),
            )

        now = utc_now()
        position = Position(
            id=new_position_id(),
            account_id=run.account_id,
            run_id=run.id,
            instrument=run.instrument,
            position_side=position_side,
            quantity=quantity,
            entry_price=fill_price,
            entry_fee=entry_fee,
            entry_time=signal_bar_time,
            status=PositionStatus.OPEN,
            exit_price=None,
            exit_time=None,
            exit_reason=None,
            realized_pnl=0.0,
            fees=entry_fee,
            created_at=now,
            updated_at=now,
        )
        order = Order(
            id=new_order_id(),
            account_id=run.account_id,
            run_id=run.id,
            position_id=position.id,
            instrument=run.instrument,
            side=side,
            position_side=position_side,
            type=OrderType.MARKET,
            quantity=quantity,
            reference_price=reference_price,
            status=OrderStatus.FILLED,
            reason=reason,
            signal_bar_time=signal_bar_time,
            created_at=now,
            updated_at=now,
        )
        fill = Fill(
            id=new_fill_id(),
            order_id=order.id,
            account_id=run.account_id,
            run_id=run.id,
            position_id=position.id,
            side=side,
            quantity=quantity,
            price=fill_price,
            fee=entry_fee,
            slippage_cost=abs(fill_price - reference_price) * quantity,
            realized_pnl=0.0,
            ts=signal_bar_time,
        )
        self._ledger.record_execution(
            ExecutionPlan(
                order=order,
                fill=fill,
                position=position,
                account_balance=account.balance - entry_fee,
            )
        )
        return PaperOrderResult(
            accepted=True,
            reason="OK",
            order=order,
            fill=fill,
            position=position,
        )

    def close_position(
        self,
        *,
        run: StrategyRun,
        position: Position,
        reference_price: float,
        signal_bar_time: int,
        exit_reason: ExitReason,
    ) -> PaperOrderResult:
        """按当前数量全量平仓；同一持仓重复平仓直接拒绝。"""
        self._validate_price(reference_price)
        current = self._ledger.get_position(position.id)
        if current is None or not current.is_open or current.quantity <= _EPSILON:
            raise TradingConflict("POSITION_NOT_OPEN", "没有可平仓位")
        if current.account_id != run.account_id or current.run_id != run.id:
            raise TradingConflict("POSITION_SCOPE_MISMATCH", "持仓不属于该运行")
        account = self._require_account(run)

        side = current.position_side.close_side()
        fill_price = _fill_price(reference_price, side, run.slippage)
        quantity = current.quantity
        gross = current.direction * (fill_price - current.entry_price) * quantity
        exit_fee = fill_price * quantity * run.fee
        now = utc_now()

        closed = Position(
            id=current.id,
            account_id=current.account_id,
            run_id=current.run_id,
            instrument=current.instrument,
            position_side=current.position_side,
            quantity=0.0,
            entry_price=current.entry_price,
            entry_fee=current.entry_fee,
            entry_time=current.entry_time,
            status=PositionStatus.CLOSED,
            exit_price=fill_price,
            exit_time=signal_bar_time,
            exit_reason=exit_reason,
            realized_pnl=gross - current.entry_fee - exit_fee,
            fees=current.entry_fee + exit_fee,
            created_at=current.created_at,
            updated_at=now,
        )
        order = Order(
            id=new_order_id(),
            account_id=run.account_id,
            run_id=run.id,
            position_id=closed.id,
            instrument=run.instrument,
            side=side,
            position_side=current.position_side,
            type=OrderType.MARKET,
            quantity=quantity,
            reference_price=reference_price,
            status=OrderStatus.FILLED,
            reason=exit_reason.value,
            signal_bar_time=signal_bar_time,
            created_at=now,
            updated_at=now,
        )
        fill = Fill(
            id=new_fill_id(),
            order_id=order.id,
            account_id=run.account_id,
            run_id=run.id,
            position_id=closed.id,
            side=side,
            quantity=quantity,
            price=fill_price,
            fee=exit_fee,
            slippage_cost=abs(fill_price - reference_price) * quantity,
            realized_pnl=gross,
            ts=signal_bar_time,
        )
        self._ledger.record_execution(
            ExecutionPlan(
                order=order,
                fill=fill,
                position=closed,
                account_balance=account.balance + gross - exit_fee,
            )
        )
        return PaperOrderResult(
            accepted=True,
            reason="OK",
            order=order,
            fill=fill,
            position=closed,
        )

    def equity(
        self, *, account_id: str, mark_prices: dict[str, float]
    ) -> AccountEquity:
        """按最新标记价计算账户权益；缺失标记价按入场价处理（浮盈 0）。"""
        account = self._ledger.get_account(account_id)
        if account is None:
            raise TradingNotFound("ACCOUNT_NOT_FOUND", f"账户不存在：{account_id}")
        positions = self._ledger.list_positions(
            account_id=account_id, open_only=True, limit=10_000
        )
        margin = sum(position.entry_notional for position in positions)
        unrealized = sum(
            position.unrealized_pnl(
                mark_prices.get(position.instrument.key, position.entry_price)
            )
            for position in positions
        )
        return AccountEquity(
            balance=account.balance,
            margin_used=margin,
            unrealized=unrealized,
            equity=account.balance + unrealized,
        )

    def _require_account(self, run: StrategyRun) -> Account:
        account = self._ledger.get_account(run.account_id)
        if account is None:
            raise TradingNotFound("ACCOUNT_NOT_FOUND", f"账户不存在：{run.account_id}")
        return account

    def _reject(
        self,
        *,
        run: StrategyRun,
        position_side: PositionSide,
        quantity: float,
        reference_price: float,
        signal_bar_time: int,
        reason: str,
        position_id: str,
    ) -> PaperOrderResult:
        now = utc_now()
        order = Order(
            id=new_order_id(),
            account_id=run.account_id,
            run_id=run.id,
            position_id=position_id,
            instrument=run.instrument,
            side=position_side.open_side(),
            position_side=position_side,
            type=OrderType.MARKET,
            quantity=quantity,
            reference_price=reference_price,
            status=OrderStatus.REJECTED,
            reason=reason,
            signal_bar_time=signal_bar_time,
            created_at=now,
            updated_at=now,
        )
        self._ledger.record_execution(
            ExecutionPlan(
                order=order,
                fill=None,
                position=None,
                account_balance=None,
            )
        )
        return PaperOrderResult(
            accepted=False,
            reason=reason,
            order=order,
            fill=None,
            position=None,
        )

    @staticmethod
    def _validate_price(price: float) -> None:
        if not math.isfinite(price) or price <= 0.0:
            raise TradingValidationError("PRICE_INVALID", "参考价必须是大于 0 的有限数值")


def _round_down(value: Decimal, step: Decimal) -> float:
    """按步长向下取整，并消除浮点尾差。"""
    if step <= 0:
        raise TradingValidationError("QTY_STEP_INVALID", "数量步长必须大于 0")
    steps = (value / step).to_integral_value(rounding=ROUND_DOWN)
    quantum = step.normalize()
    return float((steps * step).quantize(quantum))


def _fill_price(reference_price: float, side: OrderSide, slippage: float) -> float:
    """买入向上滑点、卖出向下滑点；滑点必须非负。"""
    if not math.isfinite(slippage) or slippage < 0.0:
        raise TradingValidationError("SLIPPAGE_INVALID", "滑点必须是非负有限数值")
    if side is OrderSide.BUY:
        return reference_price * (1.0 + slippage)
    return reference_price * (1.0 - slippage)
