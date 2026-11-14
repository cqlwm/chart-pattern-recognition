"""复盘数据集与标注存储测试：不触网，全部使用临时目录。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chart_pattern_recognition.review.annotations import AnnotationStore
from chart_pattern_recognition.review.dataset import (
    ReviewDatasetError,
    discover_datasets,
    load_trades,
)
from chart_pattern_recognition.review.enums import (
    FillCoverage,
    ReviewProcess,
    ReviewSide,
    ReviewStatus,
)
from chart_pattern_recognition.review.models import ReviewAnnotation


def _position(
    position_id: str,
    symbol: str,
    side: str,
    opened: int,
    closed: int,
    *,
    entry: float = 100.0,
    exit_price: float = 110.0,
    qty: float = 10.0,
    pnl: float = 100.0,
    leverage: str = "2",
    roi: str = "0.2",
) -> dict[str, object]:
    return {
        "positionId": position_id,
        "symbol": symbol,
        "side": side,
        "opened": opened,
        "closed": closed,
        "avgCost": entry,
        "avgClosePrice": exit_price,
        "maxOpenInterest": qty,
        "closedVolume": qty,
        "closingPnl": pnl,
        "leverage": leverage,
        "roi": roi,
        "status": "All Closed",
        "type": "UM",
        "isolated": "Cross",
    }


def _write_dataset(
    root: Path,
    positions: list[dict[str, object]],
    orders: list[dict[str, object]] | None = None,
    detail: dict[str, object] | None = None,
) -> Path:
    dataset = root / "aoying"
    raw = dataset / "raw"
    raw.mkdir(parents=True)
    (raw / "position_history.json").write_text(
        json.dumps(positions, ensure_ascii=False), "utf-8"
    )
    (raw / "order_history.json").write_text(
        json.dumps(orders or [], ensure_ascii=False), "utf-8"
    )
    if detail is not None:
        (raw / "detail.json").write_text(
            json.dumps(detail, ensure_ascii=False), "utf-8"
        )
    return dataset


def test_discover_datasets_reads_nickname_and_totals(tmp_path: Path) -> None:
    _write_dataset(
        tmp_path,
        [
            _position("1", "BTCUSDT", "Long", 1_000, 2_000, pnl=100.0),
            _position("2", "ETHUSDT", "Short", 2_000, 3_000, pnl=-40.0),
        ],
        detail={"nickname": "熬鹰资本", "badgeName": "LEGEND", "description": "测试"},
    )
    (tmp_path / "not-a-dataset").mkdir()

    datasets = discover_datasets(tmp_path)

    assert len(datasets) == 1, "只有含 raw/position_history.json 的目录才是数据集"
    meta = datasets[0]
    assert meta.id == "aoying"
    assert meta.name == "熬鹰资本"
    assert meta.total == 2
    assert meta.total_pnl == pytest.approx(60.0)
    assert meta.win_rate == pytest.approx(0.5)
    assert meta.badge == "LEGEND"
    assert meta.copy_count is None


def test_load_trades_sorts_by_opened_and_derives_fields(tmp_path: Path) -> None:
    _write_dataset(
        tmp_path,
        [
            _position("2", "ETHUSDT", "Short", 2_000, 4_000, entry=100.0, exit_price=90.0, pnl=200.0),
            _position("1", "BTCUSDT", "Long", 1_000, 3_000, entry=100.0, exit_price=110.0, pnl=100.0),
        ],
    )

    trades = load_trades(tmp_path, "aoying")

    assert [trade.id for trade in trades] == ["1", "2"], "按开仓时间排序"
    assert [trade.index for trade in trades] == [1, 2]
    long_trade = trades[0]
    short_trade = trades[1]
    assert long_trade.side is ReviewSide.LONG
    assert long_trade.notional == pytest.approx(1_000.0)
    assert long_trade.price_pnl_pct == pytest.approx(10.0)
    assert long_trade.roi_pct == pytest.approx(20.0)
    assert long_trade.hold_hours == pytest.approx(2_000 / 3_600_000)
    assert long_trade.open_month == "1970-01"
    assert short_trade.side is ReviewSide.SHORT
    assert short_trade.price_pnl_pct == pytest.approx(10.0), "空头下跌 10% 也是 +10%"


def test_load_trades_computes_concurrent_notional_and_size_percentile(
    tmp_path: Path,
) -> None:
    _write_dataset(
        tmp_path,
        [
            _position("1", "BTCUSDT", "Long", 0, 100, qty=10.0, entry=100.0),
            _position("2", "BTCUSDT", "Long", 50, 150, qty=30.0, entry=100.0),
        ],
    )

    trades = load_trades(tmp_path, "aoying")

    first, second = trades
    assert first.concurrent_notional == pytest.approx(1_000.0), "A 开仓时只有自己在场"
    assert second.concurrent_notional == pytest.approx(4_000.0), "B 开仓时 A+B 同时在场"
    assert first.size_percentile == pytest.approx(0.0)
    assert second.size_percentile == pytest.approx(1.0)


def test_load_trades_marks_fill_coverage_and_counts_orders(tmp_path: Path) -> None:
    _write_dataset(
        tmp_path,
        [
            _position("1", "BTCUSDT", "Long", 0, 10_000),
            _position("2", "ETHUSDT", "Short", 20_000, 30_000),
        ],
        orders=[
            {
                "symbol": "BTCUSDT",
                "positionSide": "LONG",
                "orderTime": 1_000,
                "executedQty": 1.0,
                "avgPrice": 100.0,
            },
            {
                "symbol": "BTCUSDT",
                "positionSide": "LONG",
                "orderTime": 9_000,
                "executedQty": 1.0,
                "avgPrice": 110.0,
            },
            {
                "symbol": "ETHUSDT",
                "positionSide": "SHORT",
                "orderTime": 40_000,
                "executedQty": 1.0,
                "avgPrice": 100.0,
            },
        ],
    )

    trades = load_trades(tmp_path, "aoying")

    assert trades[0].fill_count == 2
    assert trades[0].fill_coverage is FillCoverage.FULL
    assert trades[1].fill_count == 0
    assert trades[1].fill_coverage is FillCoverage.NONE


def test_load_trades_rejects_invalid_entry_price(tmp_path: Path) -> None:
    _write_dataset(
        tmp_path,
        [_position("1", "BTCUSDT", "Long", 0, 1_000, entry=0.0)],
    )

    with pytest.raises(ReviewDatasetError):
        load_trades(tmp_path, "aoying")


def test_load_trades_rejects_unknown_dataset(tmp_path: Path) -> None:
    with pytest.raises(ReviewDatasetError):
        load_trades(tmp_path, "missing")


def _annotation(
    trade_id: str,
    *,
    reviewed: bool = False,
    skipped: bool = False,
    process: ReviewProcess | None = None,
    note: str = "",
    updated_ms: int = 1,
) -> ReviewAnnotation:
    return ReviewAnnotation(
        trade_id=trade_id,
        reviewed=reviewed,
        skipped=skipped,
        process=process,
        note=note,
        updated_ms=updated_ms,
    )


def test_annotation_store_latest_line_wins(tmp_path: Path) -> None:
    store = AnnotationStore(tmp_path)
    store.append("aoying", _annotation("1", note="第一版", updated_ms=1))
    store.append(
        "aoying",
        _annotation("1", reviewed=True, process=ReviewProcess.GOOD, note="第二版", updated_ms=2),
    )

    latest = store.latest("aoying")["1"]

    assert latest.reviewed is True
    assert latest.process is ReviewProcess.GOOD
    assert latest.note == "第二版"
    assert latest.status is ReviewStatus.REVIEWED


def test_annotation_store_is_isolated_between_datasets(tmp_path: Path) -> None:
    store = AnnotationStore(tmp_path)
    store.append("aoying", _annotation("1", reviewed=True, updated_ms=1))
    store.append("other", _annotation("1", skipped=True, updated_ms=2))

    assert store.latest("aoying")["1"].status is ReviewStatus.REVIEWED
    assert store.latest("other")["1"].status is ReviewStatus.SKIPPED
    assert store.latest("missing") == {}


def test_annotation_store_ignores_malformed_lines(tmp_path: Path) -> None:
    store = AnnotationStore(tmp_path)
    path = store.path("aoying")
    path.parent.mkdir(parents=True)
    path.write_text(
        '{"trade_id": "1", "reviewed": true}\nnot-json\n{"trade_id": "2", "skipped": true}\n',
        "utf-8",
    )

    latest = store.latest("aoying")

    assert set(latest) == {"1", "2"}
    assert latest["1"].reviewed is True
    assert latest["2"].skipped is True


def test_annotation_store_rejects_path_traversal(tmp_path: Path) -> None:
    store = AnnotationStore(tmp_path)

    with pytest.raises(ValueError):
        store.latest("../escape")
