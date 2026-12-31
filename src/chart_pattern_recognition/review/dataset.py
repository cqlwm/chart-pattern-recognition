"""把 Binance 带单账户的原始仓位/成交流水映射成复盘领域对象。

原始文件只读；这里只做字段校验、派生与近似成交覆盖判断。行情指标由
`review.metrics` 单独计算，本模块不触网。
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from .enums import FillCoverage, ReviewSide
from .ids import validate_dataset_id
from .models import ReviewDatasetMeta, ReviewTrade

_POSITION_FILE = Path("raw/position_history.json")
_ORDER_FILE = Path("raw/order_history.json")
_DETAIL_FILE = Path("raw/detail.json")
_SOURCE = "binance-copy-trading"
_MS_PER_HOUR = 3_600_000.0
_SIDE_MAP = {"long": ReviewSide.LONG, "short": ReviewSide.SHORT}


class ReviewDatasetError(ValueError):
    """数据集不存在、缺文件或字段非法。"""


def discover_datasets(root: Path) -> list[ReviewDatasetMeta]:
    """扫描 root 下所有含 `raw/position_history.json` 的合法目录。"""

    if not root.exists():
        return []
    datasets: list[ReviewDatasetMeta] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or not (child / _POSITION_FILE).exists():
            continue
        try:
            validate_dataset_id(child.name)
        except ValueError:
            continue
        datasets.append(load_dataset_meta(root, child.name))
    return datasets


def dataset_dir(root: Path, dataset_id: str) -> Path:
    """校验并返回数据集目录；不存在时抛 ReviewDatasetError。"""

    try:
        validate_dataset_id(dataset_id)
    except ValueError as exc:
        raise ReviewDatasetError(str(exc)) from exc
    path = root / dataset_id
    if not (path / _POSITION_FILE).exists():
        raise ReviewDatasetError(f"数据集不存在：{dataset_id}")
    return path


def load_dataset_meta(root: Path, dataset_id: str) -> ReviewDatasetMeta:
    """读取数据集元信息；总览统计由已平仓位计算。"""

    trades = load_trades(root, dataset_id)
    detail = _load_detail(dataset_dir(root, dataset_id) / _DETAIL_FILE)
    total_pnl = sum(trade.pnl for trade in trades)
    win_rate = (
        sum(1 for trade in trades if trade.pnl > 0) / len(trades)
        if trades
        else 0.0
    )
    updated = (
        datetime.fromtimestamp(
            max(trade.closed_ms for trade in trades) / 1000.0, UTC
        )
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
        if trades
        else None
    )
    return ReviewDatasetMeta(
        id=dataset_id,
        name=_optional_str(detail.get("nickname")) or dataset_id,
        source=_SOURCE,
        total=len(trades),
        updated=updated,
        description=_optional_str(detail.get("description")),
        badge=_optional_str(detail.get("badgeName")),
        margin_balance=_optional_float(detail.get("marginBalance")),
        aum=_optional_float(detail.get("aumAmount")),
        sharpe=_optional_float(detail.get("sharpRatio")),
        copy_count=_optional_int(detail.get("currentCopyCount")),
        total_pnl=total_pnl,
        win_rate=win_rate,
    )


def load_trades(root: Path, dataset_id: str) -> list[ReviewTrade]:
    """读取并排序仓位，计算并发敞口、规模分位与成交覆盖。"""

    directory = dataset_dir(root, dataset_id)
    positions = _load_positions(directory / _POSITION_FILE)
    orders = _load_orders(directory / _ORDER_FILE)
    trades = sorted(positions, key=lambda item: (item.opened_ms, item.id))
    trades = [replace(trade, index=index) for index, trade in enumerate(trades, 1)]
    notionals = [trade.notional for trade in trades]
    denominator = max(1, len(trades) - 1)
    enriched: list[ReviewTrade] = []
    for trade in trades:
        overlap_count = sum(
            1
            for other in trades
            if other.symbol == trade.symbol
            and other.opened_ms < trade.closed_ms
            and other.closed_ms > trade.opened_ms
        )
        fill_count, fill_coverage = _match_fills(
            trade, orders, overlap_count=overlap_count
        )
        concurrent = sum(
            other.notional
            for other in trades
            if other.opened_ms <= trade.opened_ms <= other.closed_ms
        )
        percentile = (
            sum(1 for value in notionals if value < trade.notional) / denominator
        )
        enriched.append(
            replace(
                trade,
                concurrent_notional=concurrent,
                size_percentile=min(1.0, max(0.0, percentile)),
                fill_count=fill_count,
                fill_coverage=fill_coverage,
            )
        )
    return enriched


def _load_positions(path: Path) -> list[ReviewTrade]:
    raw = _read_json(path)
    if not isinstance(raw, list):
        raise ReviewDatasetError(f"仓位历史应为数组：{path}")
    items = cast(list[object], raw)
    trades: list[ReviewTrade] = []
    for item in items:
        if not isinstance(item, dict):
            raise ReviewDatasetError(f"仓位记录应为对象：{path}")
        row = cast(dict[str, object], item)
        status = _optional_str(row.get("status")) or "All Closed"
        if status != "All Closed":
            continue
        trades.append(_position_from_row(row))
    if not trades:
        raise ReviewDatasetError(f"数据集没有已平仓位：{path.parent.parent.name}")
    return trades


def _position_from_row(row: dict[str, object]) -> ReviewTrade:
    position_id = _required_str(row.get("positionId"), "positionId")
    symbol = _required_str(row.get("symbol"), "symbol").upper()
    side_text = _required_str(row.get("side"), "side").lower()
    side = _SIDE_MAP.get(side_text)
    if side is None:
        raise ReviewDatasetError(f"未知仓位方向：{side_text}")
    opened_ms = _required_int(row.get("opened"), "opened")
    closed_ms = _required_int(row.get("closed"), "closed")
    if closed_ms < opened_ms:
        raise ReviewDatasetError(f"平仓时间早于开仓：{position_id}")
    entry_px = _required_float(row.get("avgCost"), "avgCost", positive=True)
    exit_px = _required_float(
        row.get("avgClosePrice"), "avgClosePrice", positive=True
    )
    qty = _required_float(
        row.get("maxOpenInterest"), "maxOpenInterest", positive=True
    )
    pnl = _required_float(row.get("closingPnl"), "closingPnl")
    leverage = _optional_float(row.get("leverage")) or 1.0
    roi = _optional_float(row.get("roi"))
    direction = 1.0 if side is ReviewSide.LONG else -1.0
    notional = qty * entry_px
    roi_pct = (
        roi * 100.0
        if roi is not None
        else (pnl / (notional / leverage) * 100.0 if notional > 0 else 0.0)
    )
    opened_seconds = opened_ms / 1000.0
    return ReviewTrade(
        id=position_id,
        index=0,
        symbol=symbol,
        side=side,
        leverage=leverage,
        opened_ms=opened_ms,
        closed_ms=closed_ms,
        entry_px=entry_px,
        exit_px=exit_px,
        qty=qty,
        notional=notional,
        pnl=pnl,
        price_pnl_pct=(exit_px / entry_px - 1.0) * 100.0 * direction,
        roi_pct=roi_pct,
        hold_hours=(closed_ms - opened_ms) / _MS_PER_HOUR,
        open_month=datetime.fromtimestamp(opened_seconds, UTC).strftime("%Y-%m"),
        concurrent_notional=notional,
        size_percentile=0.0,
        fill_count=0,
        fill_coverage=FillCoverage.NONE,
    )


def _load_orders(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    raw = _read_json(path)
    if not isinstance(raw, list):
        return []
    items = cast(list[object], raw)
    orders: list[dict[str, object]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        row = cast(dict[str, object], item)
        symbol = _optional_str(row.get("symbol"))
        order_time = _optional_int(row.get("orderTime"))
        if symbol is None or order_time is None:
            continue
        orders.append(
            {
                "symbol": symbol.upper(),
                "position_side": (_optional_str(row.get("positionSide")) or "").upper(),
                "time": order_time,
            }
        )
    return orders


def _match_fills(
    trade: ReviewTrade,
    orders: list[dict[str, object]],
    *,
    overlap_count: int,
) -> tuple[int, FillCoverage]:
    """成交明细没有 positionId，只按 symbol + 方向 + 时间窗口近似匹配。"""

    matched_times: list[int] = []
    for order in orders:
        if order["symbol"] != trade.symbol:
            continue
        position_side = order["position_side"]
        if position_side not in ("", "BOTH", trade.side.value):
            continue
        order_time = order["time"]
        if not isinstance(order_time, int):
            continue
        if trade.opened_ms <= order_time <= trade.closed_ms:
            matched_times.append(order_time)
    if not matched_times:
        return 0, FillCoverage.NONE
    if overlap_count > 1:
        return len(matched_times), FillCoverage.PARTIAL
    span = trade.closed_ms - trade.opened_ms
    if span <= 0 or len(matched_times) < 2:
        return len(matched_times), FillCoverage.PARTIAL
    first = (min(matched_times) - trade.opened_ms) / span
    last = (trade.closed_ms - max(matched_times)) / span
    coverage = (
        FillCoverage.FULL if first <= 0.2 and last <= 0.2 else FillCoverage.PARTIAL
    )
    return len(matched_times), coverage


def _load_detail(path: Path) -> dict[str, object]:
    if not path.exists():
        return {}
    raw = _read_json(path)
    if not isinstance(raw, dict):
        return {}
    return cast(dict[str, object], raw)


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError as exc:
        raise ReviewDatasetError(f"缺少文件：{path}") from exc
    except json.JSONDecodeError as exc:
        raise ReviewDatasetError(f"JSON 解析失败：{path}") from exc


def _required_str(value: object, field: str) -> str:
    if not isinstance(value, str) or value.strip() == "":
        raise ReviewDatasetError(f"字段 {field} 必须是非空字符串")
    return value.strip()


def _optional_str(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text else None


def _required_int(value: object, field: str) -> int:
    parsed = _optional_int(value)
    if parsed is None:
        raise ReviewDatasetError(f"字段 {field} 必须是整数")
    return parsed


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return int(float(value))
    except ValueError:
        return None


def _required_float(
    value: object, field: str, *, positive: bool = False
) -> float:
    parsed = _optional_float(value)
    if parsed is None or not math.isfinite(parsed):
        raise ReviewDatasetError(f"字段 {field} 必须是有限数字")
    if positive and parsed <= 0:
        raise ReviewDatasetError(f"字段 {field} 必须大于 0")
    return parsed


def _optional_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return float(value)
    except ValueError:
        return None
