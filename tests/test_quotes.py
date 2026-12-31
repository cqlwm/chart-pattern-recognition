"""行情读取编排测试：内存缓存 → 磁盘缓存 → 缺口补拉。

网络层用假函数替代，磁盘落在 `tmp_path`，时钟固定为 3 根 1h K 线的收盘时刻。
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.market import quotes
from chart_pattern_recognition.market.binance import (
    BinanceError,
    KlineRow,
    OhlcvResult,
)
from chart_pattern_recognition.market.cache import TtlCache
from chart_pattern_recognition.market.klines_store import KlineKey, KlineStore

_NOW = 10_800
_STEP = 3600
_SPOT = Instrument(Market.SPOT, "BTCUSDT")
_FUTURES = Instrument(Market.USDM, "ZHIPUUSDT")


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _frame(times: list[int]) -> pd.DataFrame:
    return pd.DataFrame.from_records(
        [
            {
                "time": time,
                "open": 1.0,
                "high": 1.0,
                "low": 1.0,
                "close": 1.0,
                "volume": 1.0,
            }
            for time in times
        ]
    )


def _rows(times: list[int]) -> list[KlineRow]:
    return [[time * 1000, "1.0", "1.0", "1.0", "1.0", "1.0"] for time in times]


def _tail(
    *,
    instrument: Instrument = _SPOT,
    times: list[int] | None = None,
) -> OhlcvResult:
    return OhlcvResult(instrument, _frame(times or [7200, 10_800]))


@pytest.fixture
def store(tmp_path: Path) -> KlineStore:
    return KlineStore(cache_dir=tmp_path, clock=lambda: float(_NOW))


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch, store: KlineStore) -> Iterator[None]:
    monkeypatch.setattr(quotes, "_store", store)
    quotes.clear_cache()
    yield
    quotes.clear_cache()


def _patch_tail(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[int],
    *,
    result: OhlcvResult | None = None,
    error: Exception | None = None,
) -> None:
    def fake_fetch(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        calls.append(limit)
        if error is not None:
            raise error
        return result or _tail(instrument=instrument)

    monkeypatch.setattr(quotes, "fetch_ohlcv", fake_fetch)


def _patch_ranges(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[tuple[int, int]],
    rows: list[KlineRow],
) -> None:
    def fake_range(
        instrument: Instrument,
        interval: str,
        start_sec: int,
        end_sec: int,
    ) -> list[KlineRow]:
        calls.append((start_sec, end_sec))
        return rows

    monkeypatch.setattr(quotes, "fetch_klines_range", fake_range)


# ---------------------------------------------------------------------------
# 首次请求与稳态
# ---------------------------------------------------------------------------


def test_first_request_backfills_window_and_never_persists_forming_bar(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    tail_calls: list[int] = []
    ranges: list[tuple[int, int]] = []
    _patch_tail(monkeypatch, tail_calls)
    _patch_ranges(monkeypatch, ranges, _rows([0, 3600]))

    result = quotes.load_ohlcv(_SPOT, "1h", 3)

    assert result.instrument.market is Market.SPOT
    assert result.frame["time"].tolist() == [3600, 7200, 10_800], (
        "响应包含当前未收盘 bar，且只返回最近 limit 根"
    )
    assert ranges == [(0, 3600)], "磁盘为空时应一次补齐整个已收盘窗口"
    assert tail_calls == [2], "尾部只需最后一根已收盘 + 当前未收盘"

    stored = store.read(KlineKey(Market.SPOT, "BTCUSDT", "1h"))
    assert stored.frame["time"].tolist() == [0, 3600, 7200], (
        "未收盘的 10800 不得落盘"
    )


def test_steady_state_only_refreshes_tail(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    store.write(KlineKey(Market.SPOT, "BTCUSDT", "1h"), _frame([0, 3600, 7200]), earliest_verified=None)
    ranges: list[tuple[int, int]] = []
    _patch_ranges(monkeypatch, ranges, [])
    tail_calls: list[int] = []
    _patch_tail(monkeypatch, tail_calls)

    result = quotes.load_ohlcv(_SPOT, "1h", 3)

    assert result.frame["time"].tolist() == [3600, 7200, 10_800]
    assert ranges == [], "磁盘已覆盖窗口时不得补拉历史"
    assert tail_calls == [2]


def test_larger_limit_after_warm_cache_does_not_refetch_covered_bars(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    store.write(KlineKey(Market.SPOT, "BTCUSDT", "1h"), _frame([0, 3600, 7200]), earliest_verified=None)
    ranges: list[tuple[int, int]] = []
    _patch_ranges(monkeypatch, ranges, [])
    tail_calls: list[int] = []
    _patch_tail(monkeypatch, tail_calls)

    quotes.load_ohlcv(_SPOT, "1h", 2)
    quotes.clear_cache()
    quotes.load_ohlcv(_SPOT, "1h", 3)

    assert ranges == []
    assert tail_calls == [2, 2]


# ---------------------------------------------------------------------------
# 缺口
# ---------------------------------------------------------------------------


def test_interior_gap_is_filled(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    store.write(KlineKey(Market.SPOT, "BTCUSDT", "1h"), _frame([0, 7200]), earliest_verified=None)
    ranges: list[tuple[int, int]] = []
    _patch_ranges(monkeypatch, ranges, _rows([3600]))
    _patch_tail(monkeypatch, [])

    result = quotes.load_ohlcv(_SPOT, "1h", 3)

    assert ranges == [(3600, 3600)], "中间缺失必须按相邻间距定位到具体区间"
    assert result.frame["time"].tolist() == [3600, 7200, 10_800]


def test_verified_head_gap_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    store.write(
        KlineKey(Market.SPOT, "BTCUSDT", "1h"),
        _frame([3600, 7200]),
        earliest_verified=0,
    )
    ranges: list[tuple[int, int]] = []
    _patch_ranges(monkeypatch, ranges, [])
    _patch_tail(monkeypatch, [])

    result = quotes.load_ohlcv(_SPOT, "1h", 3)

    assert ranges == [], "已核实为无数据的头部缺口不得重复请求"
    assert result.frame["time"].tolist() == [3600, 7200, 10_800]


def test_head_gap_below_verified_floor_is_retried(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    store.write(
        KlineKey(Market.SPOT, "BTCUSDT", "1h"),
        _frame([3600, 7200]),
        earliest_verified=3600,
    )
    ranges: list[tuple[int, int]] = []
    _patch_ranges(monkeypatch, ranges, _rows([0]))
    _patch_tail(monkeypatch, [])

    quotes.load_ohlcv(_SPOT, "1h", 3)

    assert ranges == [(0, 0)], "请求窗口早于已核实下界时必须重新尝试"


def test_interior_hole_at_window_head_is_refetched(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """窗口起点落在缓存空洞内时，该头部缺口不是上市前空档，必须补拉。

    复现：缓存早早停止更新、尾部又刚刷新，最新窗口的起点恰好落在空洞中间；
    若把"起点等于窗口头部"的缺口一律当成已核实的上市前空档，响应只剩尾部零星
    几根 K 线（limit=1000 却只返回 2 根）。
    """
    store = KlineStore(cache_dir=tmp_path, clock=lambda: 18_000.0)
    monkeypatch.setattr(quotes, "_store", store)
    quotes.clear_cache()
    key = KlineKey(Market.SPOT, "BTCUSDT", "1h")
    store.write(key, _frame([0]), earliest_verified=0)
    ranges: list[tuple[int, int]] = []
    _patch_ranges(monkeypatch, ranges, _rows([3600, 7200, 10_800]))
    _patch_tail(monkeypatch, [], result=_tail(times=[14_400, 18_000]))

    result = quotes.load_ohlcv(_SPOT, "1h", 4)

    assert ranges == [(3600, 10_800)], "窗口头部落在已有数据区间内时必须补拉空洞"
    assert result.frame["time"].tolist() == [7200, 10_800, 14_400, 18_000], (
        "补齐后应返回 limit 根，而不是只剩尾部几根"
    )
    stored = store.read(key)
    assert stored.frame["time"].tolist() == [0, 3600, 7200, 10_800, 14_400]
    assert stored.earliest_verified == 0, (
        "补拉内部空洞不得把已核实下界推进到窗口起点"
    )


def test_unfillable_head_is_marked_and_not_retried(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    ranges: list[tuple[int, int]] = []
    _patch_ranges(monkeypatch, ranges, [])
    _patch_tail(monkeypatch, [])

    first = quotes.load_ohlcv(_SPOT, "1h", 3)
    quotes.clear_cache()
    second = quotes.load_ohlcv(_SPOT, "1h", 3)

    assert first.frame["time"].tolist() == [7200, 10_800], "上市前没有数据时返回可用部分"
    assert first.trimmed_start == 7200, "头部缺口也应把起点后移到第一根真实 K 线"
    assert len(ranges) == 1, "首次请求核实头部后，第二次不得再发头部请求"
    assert second.frame["time"].tolist() == first.frame["time"].tolist()
    stored = store.read(KlineKey(Market.SPOT, "BTCUSDT", "1h"))
    assert stored.earliest_verified == 0


def test_unfillable_interior_gap_moves_start_after_it(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    key = KlineKey(Market.SPOT, "BTCUSDT", "1h")
    store.write(key, _frame([0, 7200]), earliest_verified=None)
    ranges: list[tuple[int, int]] = []
    _patch_ranges(monkeypatch, ranges, [])
    _patch_tail(monkeypatch, [])

    result = quotes.load_ohlcv_range(_SPOT, "1h", 0, 7200)

    assert ranges == [(3600, 3600)]
    assert result.frame["time"].tolist() == [7200], "空洞之前的 K 线应被丢弃"
    assert result.trimmed_start == 7200
    assert store.read(key).frame["time"].tolist() == [0, 7200], (
        "只后移返回窗口，不删除缓存里的历史数据"
    )


def test_unfillable_gaps_move_start_after_last(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = KlineStore(cache_dir=tmp_path, clock=lambda: 30_000.0)
    monkeypatch.setattr(quotes, "_store", store)
    quotes.clear_cache()
    store.write(
        KlineKey(Market.SPOT, "BTCUSDT", "1h"),
        _frame([0, 3600, 10_800, 14_400, 21_600]),
        earliest_verified=None,
    )
    _patch_ranges(monkeypatch, [], [])
    _patch_tail(monkeypatch, [], result=OhlcvResult(_SPOT, _frame([])))

    result = quotes.load_ohlcv_range(_SPOT, "1h", 0, 21_600)

    assert result.frame["time"].tolist() == [21_600], (
        "多个空洞时，只保留最后一个空洞之后的部分"
    )
    assert result.trimmed_start == 21_600


def test_gap_at_window_end_keeps_continuous_prefix(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = KlineStore(cache_dir=tmp_path, clock=lambda: 20_000.0)
    monkeypatch.setattr(quotes, "_store", store)
    quotes.clear_cache()
    store.write(
        KlineKey(Market.SPOT, "BTCUSDT", "1h"),
        _frame([0, 14_400]),
        earliest_verified=None,
    )
    _patch_ranges(monkeypatch, [], [])
    _patch_tail(monkeypatch, [], result=OhlcvResult(_SPOT, _frame([])))

    result = quotes.load_ohlcv_range(_SPOT, "1h", 0, 7200)

    assert result.frame["time"].tolist() == [0], (
        "窗口结束落在空洞内部时，前缀本身连续，应保留"
    )
    assert result.trimmed_start is None


def test_four_hour_hole_moves_start_after_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """复现 DOGEUSDT 4h 2019-08-15 04:00 的交易所空洞。"""
    store = KlineStore(cache_dir=tmp_path, clock=lambda: 1_600_000_000.0)
    monkeypatch.setattr(quotes, "_store", store)
    quotes.clear_cache()
    doge = Instrument(Market.SPOT, "DOGEUSDT")
    key = KlineKey(Market.SPOT, "DOGEUSDT", "4h")
    before = 1_565_827_200  # 2019-08-15 00:00 UTC
    after = 1_565_856_000  # 2019-08-15 08:00 UTC
    store.write(key, _frame([before, after]), earliest_verified=None)
    _patch_ranges(monkeypatch, [], [])
    _patch_tail(monkeypatch, [], result=OhlcvResult(doge, _frame([])))

    result = quotes.load_ohlcv_range(doge, "4h", before, after)

    assert result.frame["time"].tolist() == [after]
    assert result.trimmed_start == after


# ---------------------------------------------------------------------------
# 降级与内存缓存
# ---------------------------------------------------------------------------


def test_tail_failure_degrades_to_disk_for_explicit_market(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    store.write(KlineKey(Market.SPOT, "BTCUSDT", "1h"), _frame([0, 3600, 7200]), earliest_verified=None)
    _patch_ranges(monkeypatch, [], [])
    _patch_tail(monkeypatch, [], error=BinanceError("尾部不可用"))

    result = quotes.load_ohlcv(_SPOT, "1h", 3)

    assert result.frame["time"].tolist() == [0, 3600, 7200], (
        "已收盘区间完整时应降级返回缓存，不因尾部震荡报错"
    )
    assert result.stale is False, "最后一根已收盘 K 线只滞后 1 根，不应误报过期"
    assert result.last_bar_time == 7200
    assert result.age_seconds == _STEP
    assert result.warning is None


def test_tail_failure_marks_stale_when_cache_is_old(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = KlineStore(cache_dir=tmp_path, clock=lambda: 18_000.0)
    monkeypatch.setattr(quotes, "_store", store)
    quotes.clear_cache()
    store.write(
        KlineKey(Market.SPOT, "BTCUSDT", "1h"),
        _frame([0, 3600, 7200]),
        earliest_verified=None,
    )
    _patch_ranges(monkeypatch, [], [])
    _patch_tail(monkeypatch, [], error=BinanceError("尾部不可用"))

    result = quotes.load_ohlcv(_SPOT, "1h", 3)

    assert result.frame["time"].tolist() == [0, 3600, 7200]
    assert result.stale is True, "缓存滞后超过 2 根必须标记 stale"
    assert result.last_bar_time == 7200
    assert result.age_seconds == 10_800
    assert result.warning is not None
    assert "行情源不可用" in result.warning
    assert "滞后 3 小时" in result.warning


def test_tail_failure_with_empty_disk_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_ranges(monkeypatch, [], [])
    _patch_tail(monkeypatch, [], error=BinanceError("尾部不可用"))

    with pytest.raises(BinanceError, match="已收盘"):
        quotes.load_ohlcv(_SPOT, "1h", 3)


def test_monthly_limit_never_requests_negative_start(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """复现 1M × limit=1000 把起点推到 1943 年，Binance 拒绝负时间戳。

    月线只有一百多根历史，前端默认 `limit=1000` 时不能用"当前月往前推 999 个月"
    生成请求起点；负的秒级时间戳转成毫秒后带 `-`，Binance 直接返回 HTTP 400。
    """
    store = KlineStore(cache_dir=tmp_path, clock=lambda: 1_795_564_800.0)
    monkeypatch.setattr(quotes, "_store", store)
    quotes.clear_cache()
    october = 1_790_812_800
    forming = 1_793_491_200
    _patch_tail(
        monkeypatch,
        [],
        result=OhlcvResult(_SPOT, _frame([october, forming])),
    )
    calls: list[tuple[int, int]] = []
    _patch_ranges(monkeypatch, calls, [])

    quotes.load_ohlcv(_SPOT, "1M", 1000)

    assert calls, "缓存为空时必须补拉历史"
    assert calls[0][0] >= 0, (
        f"请求起点不得为负，否则 Binance 返回 HTTP 400；实际 {calls[0][0]}"
    )


def test_range_start_before_epoch_is_clamped_to_zero(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """区间读取同样不得把 1970 年前的负时间戳发给 Binance。

    复盘面板允许选 1M，前端按 31 天近似算 1000 根窗口，起点会落在 1940 年代；
    Binance 只接受非负 `startTime`，必须收敛到 0（从上市首根开始返回）。
    """
    store = KlineStore(cache_dir=tmp_path, clock=lambda: 1_795_564_800.0)
    monkeypatch.setattr(quotes, "_store", store)
    quotes.clear_cache()
    october = 1_790_812_800
    forming = 1_793_491_200
    _patch_tail(
        monkeypatch,
        [],
        result=OhlcvResult(_SPOT, _frame([october, forming])),
    )
    calls: list[tuple[int, int]] = []
    _patch_ranges(monkeypatch, calls, [])

    quotes.load_ohlcv_range(_SPOT, "1M", -833_760_000, october)

    assert calls, "缓存为空时必须补拉历史"
    assert calls[0][0] >= 0, (
        f"请求起点不得为负，否则 Binance 返回 HTTP 400；实际 {calls[0][0]}"
    )


def test_memory_cache_reuses_result(monkeypatch: pytest.MonkeyPatch) -> None:
    tail_calls: list[int] = []
    _patch_tail(monkeypatch, tail_calls)
    _patch_ranges(monkeypatch, [], _rows([]))

    first = quotes.load_ohlcv(_SPOT, "1h", 3)
    second = quotes.load_ohlcv(_SPOT, "1h", 3)

    assert first is second
    assert tail_calls == [2]


def test_memory_cache_lasts_ten_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()
    monkeypatch.setattr(
        quotes,
        "_cache",
        TtlCache[quotes.OhlcvKey, OhlcvResult](
            ttl=quotes.OHLCV_CACHE_TTL_SECONDS, clock=clock
        ),
    )
    tail_calls: list[int] = []
    _patch_tail(monkeypatch, tail_calls)
    _patch_ranges(monkeypatch, [], _rows([]))

    quotes.load_ohlcv(_SPOT, "1h", 3)
    clock.now = 9.9
    quotes.load_ohlcv(_SPOT, "1h", 3)
    assert tail_calls == [2], "10 秒内必须命中内存缓存"

    clock.now = 10.0
    quotes.load_ohlcv(_SPOT, "1h", 3)
    assert tail_calls == [2, 2], "超过 10 秒后必须重新刷新尾部"


def test_futures_market_writes_its_own_cache_file(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    _patch_tail(monkeypatch, [], result=_tail(instrument=_FUTURES))
    _patch_ranges(monkeypatch, [], [])

    result = quotes.load_ohlcv(_FUTURES, "1h", 3)

    assert result.instrument.market is Market.USDM
    assert store.read(KlineKey(Market.USDM, "ZHIPUUSDT", "1h")).frame["time"].tolist() == [
        7200
    ]
    assert store.read(KlineKey(Market.SPOT, "ZHIPUUSDT", "1h")).frame.empty


# ---------------------------------------------------------------------------
# 区间读取（回测用）
# ---------------------------------------------------------------------------


def test_range_reads_covered_window_without_refetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[int, int]] = []
    _patch_tail(monkeypatch, [])
    _patch_ranges(monkeypatch, calls, _rows([3600, 7200, 10_800]))
    quotes.load_ohlcv(_SPOT, "1h", 3)
    calls.clear()

    result = quotes.load_ohlcv_range(_SPOT, "1h", 3600, 7200)

    assert calls == [], "磁盘已覆盖的区间不应重复拉取"
    assert result.frame["time"].tolist() == [3600, 7200]


def test_range_fills_missing_history_and_returns_slice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[int, int]] = []
    _patch_tail(monkeypatch, [])
    _patch_ranges(monkeypatch, calls, _rows([0, 3600, 7200, 10_800]))

    result = quotes.load_ohlcv_range(_SPOT, "1h", 0, 7200)

    assert calls == [(0, 3600)], "尾部已在磁盘，只补前面的缺口"
    assert result.frame["time"].tolist() == [0, 3600, 7200]


def test_range_rejects_inverted_window(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_tail(monkeypatch, [])

    with pytest.raises(BinanceError, match="区间为空"):
        quotes.load_ohlcv_range(_SPOT, "1h", 10_800, 3600)


def test_range_clips_future_end_to_last_closed_bar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[int, int]] = []
    _patch_tail(monkeypatch, [])
    _patch_ranges(monkeypatch, calls, _rows([0, 3600, 7200, 10_800]))

    result = quotes.load_ohlcv_range(_SPOT, "1h", 0, 99_999)

    assert result.frame["time"].max() == 7200, "结束时间被裁剪到最后一根已收盘 K 线"


# ---------------------------------------------------------------------------
# 只要已收盘 K 线（include_forming=False）
# ---------------------------------------------------------------------------


def test_closed_only_returns_cache_without_network_when_latest_closed_present(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    store.write(
        KlineKey(Market.SPOT, "BTCUSDT", "1h"),
        _frame([0, 3600, 7200]),
        earliest_verified=None,
    )
    tail_calls: list[int] = []
    ranges: list[tuple[int, int]] = []
    _patch_tail(monkeypatch, tail_calls)
    _patch_ranges(monkeypatch, ranges, [])

    result = quotes.load_ohlcv(_SPOT, "1h", 3, include_forming=False)

    assert result.frame["time"].tolist() == [0, 3600, 7200]
    assert tail_calls == [], "不需要未完成 K 线时不得拉取尾部"
    assert ranges == [], "缓存已含最新已收盘 K 线时不得补拉"
    assert result.last_bar_time == 7200
    assert result.age_seconds == _STEP
    assert result.stale is False
    assert result.warning is None


def test_closed_only_fetches_only_newly_closed_bar(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = KlineStore(cache_dir=tmp_path, clock=lambda: 14_400.0)
    monkeypatch.setattr(quotes, "_store", store)
    quotes.clear_cache()
    key = KlineKey(Market.SPOT, "BTCUSDT", "1h")
    store.write(key, _frame([0, 3600, 7200]), earliest_verified=None)
    tail_calls: list[int] = []
    ranges: list[tuple[int, int]] = []
    _patch_tail(monkeypatch, tail_calls)
    _patch_ranges(monkeypatch, ranges, _rows([10_800]))

    result = quotes.load_ohlcv(_SPOT, "1h", 3, include_forming=False)

    assert tail_calls == [], "只补已收盘 K 线，不请求尾部未完成 bar"
    assert ranges == [(10_800, 10_800)], "只补新收盘且缓存缺失的一根"
    assert result.frame["time"].tolist() == [3600, 7200, 10_800]
    assert result.last_bar_time == 10_800
    assert result.age_seconds == 3600
    assert result.stale is False
    assert store.read(key).frame["time"].tolist() == [0, 3600, 7200, 10_800]


def test_closed_only_does_not_refresh_after_memory_ttl(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    clock = _Clock()
    monkeypatch.setattr(
        quotes,
        "_cache",
        TtlCache[quotes.OhlcvKey, OhlcvResult](
            ttl=quotes.OHLCV_CACHE_TTL_SECONDS, clock=clock
        ),
    )
    store.write(
        KlineKey(Market.SPOT, "BTCUSDT", "1h"),
        _frame([0, 3600, 7200]),
        earliest_verified=None,
    )
    tail_calls: list[int] = []
    ranges: list[tuple[int, int]] = []
    _patch_tail(monkeypatch, tail_calls)
    _patch_ranges(monkeypatch, ranges, [])

    first = quotes.load_ohlcv(_SPOT, "1h", 3, include_forming=False)
    clock.now = 100.0
    second = quotes.load_ohlcv(_SPOT, "1h", 3, include_forming=False)

    assert tail_calls == []
    assert ranges == [], "内存 TTL 过期后重读磁盘仍不应触网"
    assert first.frame["time"].tolist() == second.frame["time"].tolist()


def test_closed_only_first_request_backfills_closed_window(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    tail_calls: list[int] = []
    ranges: list[tuple[int, int]] = []
    _patch_tail(monkeypatch, tail_calls)
    _patch_ranges(monkeypatch, ranges, _rows([0, 3600, 7200]))

    result = quotes.load_ohlcv(_SPOT, "1h", 3, include_forming=False)

    assert tail_calls == []
    assert ranges == [(0, 7200)]
    assert result.frame["time"].tolist() == [0, 3600, 7200]
    stored = store.read(KlineKey(Market.SPOT, "BTCUSDT", "1h"))
    assert stored.frame["time"].tolist() == [0, 3600, 7200]
    assert stored.earliest_verified == 0


def test_closed_only_degrades_to_cache_when_missing_bar_fetch_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = KlineStore(cache_dir=tmp_path, clock=lambda: 18_000.0)
    monkeypatch.setattr(quotes, "_store", store)
    quotes.clear_cache()
    store.write(
        KlineKey(Market.SPOT, "BTCUSDT", "1h"),
        _frame([0, 3600, 7200]),
        earliest_verified=None,
    )
    tail_calls: list[int] = []
    _patch_tail(monkeypatch, tail_calls)

    def fake_range(
        instrument: Instrument,
        interval: str,
        start_sec: int,
        end_sec: int,
    ) -> list[KlineRow]:
        raise BinanceError("补拉不可用")

    monkeypatch.setattr(quotes, "fetch_klines_range", fake_range)

    result = quotes.load_ohlcv(_SPOT, "1h", 3, include_forming=False)

    assert tail_calls == []
    assert result.frame["time"].tolist() == [0, 3600, 7200]
    assert result.last_bar_time == 7200
    assert result.age_seconds == 10_800
    assert result.stale is True
    assert result.warning is not None
    assert "行情源不可用" in result.warning
    assert "滞后 3 小时" in result.warning


def test_closed_only_empty_cache_fetch_failure_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tail_calls: list[int] = []
    _patch_tail(monkeypatch, tail_calls)

    def fake_range(
        instrument: Instrument,
        interval: str,
        start_sec: int,
        end_sec: int,
    ) -> list[KlineRow]:
        raise BinanceError("网络失败")

    monkeypatch.setattr(quotes, "fetch_klines_range", fake_range)

    with pytest.raises(BinanceError, match="已收盘"):
        quotes.load_ohlcv(_SPOT, "1h", 3, include_forming=False)
    assert tail_calls == []


def test_forming_and_closed_only_use_separate_cache_entries(
    monkeypatch: pytest.MonkeyPatch,
    store: KlineStore,
) -> None:
    store.write(
        KlineKey(Market.SPOT, "BTCUSDT", "1h"),
        _frame([0, 3600, 7200]),
        earliest_verified=None,
    )
    tail_calls: list[int] = []
    ranges: list[tuple[int, int]] = []
    _patch_tail(monkeypatch, tail_calls)
    _patch_ranges(monkeypatch, ranges, [])

    closed = quotes.load_ohlcv(_SPOT, "1h", 3, include_forming=False)
    with_forming = quotes.load_ohlcv(_SPOT, "1h", 3)

    assert closed.frame["time"].tolist() == [0, 3600, 7200]
    assert with_forming.frame["time"].tolist() == [3600, 7200, 10_800]
    assert tail_calls == [2], "默认路径仍需要拉尾部未完成 K 线"
    assert ranges == []
