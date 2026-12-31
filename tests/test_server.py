"""FastAPI 行情服务测试。

网络层全部用 httpx.MockTransport 拦截，指标层复用真实实现，测试不触网。
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from httpx import Client, MockTransport, Request, Response

import chart_pattern_recognition.server.app as api_module
from chart_pattern_recognition.analysis.labels import PivotLabel
from chart_pattern_recognition.analysis.structure_events import (
    StructureEventKind,
    TrendBias,
)
from chart_pattern_recognition.analysis.trend_speed import TrendShape
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.core.intervals import next_open, shift_open
from chart_pattern_recognition.core.patterns import (
    GuideRole,
    PatternDirection,
    PatternGuide,
    PatternKind,
    PatternMatch,
    PatternStatus,
    PatternVertex,
    VertexRole,
)
from chart_pattern_recognition.core.squeeze_momentum import squeeze_momentum
from chart_pattern_recognition.core.zigzag import PivotKind, zigzag_indicator
from chart_pattern_recognition.market import binance, quotes
from chart_pattern_recognition.market.binance import (
    BinanceError,
    KlineRow,
    OhlcvResult,
    UnknownSymbolError,
    fetch_klines,
    fetch_klines_range,
    fetch_ohlcv,
    klines_to_frame,
)
from chart_pattern_recognition.market.klines_store import KlineKey, KlineStore
from chart_pattern_recognition.server import chart_payloads, windows
from chart_pattern_recognition.server.chart_schemas import ChartResponse

_SPOT = Instrument(Market.SPOT, "BTCUSDT")
_ZHIPU_SPOT = Instrument(Market.SPOT, "ZHIPUUSDT")
_ZHIPU_USDM = Instrument(Market.USDM, "ZHIPUUSDT")
_NOPE = Instrument(Market.SPOT, "NOPEUSDT")

_RAW_KLINES: list[list[str | int | float]] = [
    [1700000000000, "100.0", "110.0", "90.0", "105.0", "12.5", 1700003599999, "0"],
    [1700003600000, "105.0", "115.0", "95.0", "100.0", "8.0", 1700007199999, "0"],
]


def _triangle_frame(n: int = 120) -> pd.DataFrame:
    """三角波行情：保证 AlphaTrend 多次反转，产生多个 zigzag 折点。"""
    i = np.arange(n, dtype=np.float64)
    phase = np.mod(i, 12.0)
    close = 100.0 + np.where(phase <= 6.0, phase * 2.0, (12.0 - phase) * 2.0)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600 + 1_700_000_000,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


def _trend_channel_frame(n: int = 300) -> pd.DataFrame:
    """确定性随机游走：产生多段趋势、两条通道线与至少一次顺势破线。"""
    rng = np.random.default_rng(0)
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.35, n))
    open_ = np.concatenate([[close[0]], close[:-1]])
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600 + 1_700_000_000,
            "open": open_,
            "high": np.maximum(open_, close) + 0.05,
            "low": np.minimum(open_, close) - 0.05,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


def _smc_frame() -> pd.DataFrame:
    """带一次明确 BOS 的合成行情：先形成摆动低/高点，再收盘突破高点。"""
    n = 30
    high = np.full(n, 10.5, dtype=np.float64)
    low = np.full(n, 9.5, dtype=np.float64)
    close = np.full(n, 10.0, dtype=np.float64)
    high[3], low[3], close[3] = 9.0, 8.0, 8.5
    for index in (4, 5):
        high[index], low[index], close[index] = 9.5, 8.5, 9.0
    high[6], low[6], close[6] = 12.0, 10.0, 10.5
    for index in (7, 8, 9):
        high[index], low[index], close[index] = 10.0, 9.5, 9.8
    high[10], low[10], close[10] = 9.5, 9.0, 9.2
    for index in (11, 12, 13, 14):
        high[index], low[index], close[index] = 10.0, 9.5, 9.8
    high[15], low[15], close[15] = 13.5, 9.0, 13.0
    high[16:] = 13.5
    low[16:] = 12.0
    close[16:] = 13.0
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600 + 1_700_000_000,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


def _mock_client(handler: Callable[[Request], Response]) -> Client:
    return Client(transport=MockTransport(handler))


def _stub_fetch(
    instrument: Instrument,
    interval: str,
    limit: int,
) -> OhlcvResult:
    return OhlcvResult(instrument, _triangle_frame())


def _stub_channel_fetch(
    instrument: Instrument,
    interval: str,
    limit: int,
) -> OhlcvResult:
    return OhlcvResult(instrument, _trend_channel_frame())


@pytest.fixture(autouse=True)
def _clear_ohlcv_cache() -> Iterator[None]:
    """行情缓存是进程级状态，用例之间必须隔离。"""
    quotes.clear_cache()
    yield
    quotes.clear_cache()


# ---------------------------------------------------------------------------
# Binance 行情解析
# ---------------------------------------------------------------------------


def test_fetch_klines_sends_params_and_returns_rows() -> None:
    seen: dict[str, str] = {}

    def handler(request: Request) -> Response:
        seen.update(request.url.params)
        return Response(200, json=_RAW_KLINES)

    with _mock_client(handler) as client:
        rows = fetch_klines(_SPOT, "1h", 500, client=client)

    assert seen == {"symbol": "BTCUSDT", "interval": "1h", "limit": "500"}
    assert len(rows) == 2


def test_fetch_klines_raises_on_http_error() -> None:
    with (
        _mock_client(lambda _: Response(500, json={"msg": "boom"})) as client,
        pytest.raises(BinanceError, match="500"),
    ):
        fetch_klines(_SPOT, "1h", 500, client=client)


def test_fetch_klines_raises_on_non_list_payload() -> None:
    with (
        _mock_client(lambda _: Response(200, json={"code": -1121})) as client,
        pytest.raises(BinanceError, match="格式"),
    ):
        fetch_klines(_SPOT, "1h", 500, client=client)


def test_fetch_klines_raises_on_short_row() -> None:
    with (
        _mock_client(lambda _: Response(200, json=[[1, 2, 3]])) as client,
        pytest.raises(BinanceError, match="字段"),
    ):
        fetch_klines(_SPOT, "1h", 500, client=client)


def test_klines_to_frame_maps_binance_fields() -> None:
    frame = klines_to_frame(_RAW_KLINES)

    assert list(frame.columns) == ["time", "open", "high", "low", "close", "volume"]
    assert frame["time"].tolist() == [1700000000, 1700003600], "毫秒应转成 UTC 秒"
    assert frame["open"].tolist() == [100.0, 105.0]
    assert frame["high"].tolist() == [110.0, 115.0]
    assert frame["low"].tolist() == [90.0, 95.0]
    assert frame["close"].tolist() == [105.0, 100.0]
    assert frame["volume"].tolist() == [12.5, 8.0]
    assert frame["close"].dtype == np.float64


def test_klines_to_frame_rejects_empty_rows() -> None:
    with pytest.raises(BinanceError, match="空"):
        klines_to_frame([])


def test_fetch_klines_uses_futures_endpoint_for_futures_market() -> None:
    seen: list[str] = []

    def handler(request: Request) -> Response:
        seen.append(f"{request.url.host}{request.url.path}")
        return Response(200, json=_RAW_KLINES)

    with _mock_client(handler) as client:
        fetch_klines(_ZHIPU_USDM, "1h", 500, client=client)

    assert seen == ["fapi.binance.com/fapi/v1/klines"], "U 本位行情必须走 fapi 域名"


def test_fetch_klines_raises_unknown_symbol_on_code_1121() -> None:
    with (
        _mock_client(
            lambda _: Response(400, json={"code": -1121, "msg": "Invalid symbol."})
        ) as client,
        pytest.raises(UnknownSymbolError, match="ZHIPUUSDT"),
    ):
        fetch_klines(_ZHIPU_SPOT, "1h", 500, client=client)


def _kline_rows(start_ms: int, count: int, step_ms: int = 3_600_000) -> list[list[str | int | float]]:
    return [
        [start_ms + index * step_ms, "1.0", "1.0", "1.0", "1.0", "1.0"]
        for index in range(count)
    ]


def test_fetch_klines_range_sends_time_bounds() -> None:
    seen: dict[str, str] = {}

    def handler(request: Request) -> Response:
        seen.update(request.url.params)
        return Response(200, json=_kline_rows(0, 2))

    with _mock_client(handler) as client:
        rows = fetch_klines_range(_SPOT, "1h", 0, 7200, client=client)

    assert seen["startTime"] == "0"
    assert seen["endTime"] == "7200000"
    assert len(rows) == 2


def test_fetch_klines_range_paginates_with_step_cursor() -> None:
    starts: list[int] = []

    def handler(request: Request) -> Response:
        start = int(request.url.params["startTime"])
        starts.append(start)
        if start == 0:
            return Response(200, json=_kline_rows(0, 2))
        return Response(200, json=_kline_rows(start, 1))

    with _mock_client(handler) as client:
        rows = fetch_klines_range(
            _SPOT, "1h", 0, 10_800, page_limit=2, client=client
        )

    assert starts == [0, 7_200_000], "游标必须前进到上一页最后一根之后"
    assert [int(row[0]) for row in rows] == [0, 3_600_000, 7_200_000]


def test_fetch_klines_range_stops_on_empty_page() -> None:
    starts: list[int] = []

    def handler(request: Request) -> Response:
        start = int(request.url.params["startTime"])
        starts.append(start)
        return Response(200, json=_kline_rows(0, 2) if start == 0 else [])

    with _mock_client(handler) as client:
        rows = fetch_klines_range(
            _SPOT, "1h", 0, 10_800, page_limit=2, client=client
        )

    assert starts == [0, 7_200_000]
    assert len(rows) == 2, "空页必须终止翻页"


def test_fetch_klines_range_rejects_invalid_page_limit() -> None:
    with pytest.raises(ValueError, match="page_limit"):
        fetch_klines_range(_SPOT, "1h", 0, 7200, page_limit=0)


def test_fetch_klines_range_rejects_inverted_window() -> None:
    with pytest.raises(ValueError, match="start"):
        fetch_klines_range(_SPOT, "1h", 7200, 0)


def test_fetch_klines_uses_shared_client(monkeypatch: pytest.MonkeyPatch) -> None:
    with _mock_client(lambda _: Response(200, json=_RAW_KLINES)) as mock:
        monkeypatch.setattr(binance, "shared_client", lambda: mock)
        rows = fetch_klines(_SPOT, "1h", 500)

    assert len(rows) == 2, "未注入 client 时必须复用进程级连接，而不是每次新建"


def test_fetch_klines_range_uses_shared_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _mock_client(lambda _: Response(200, json=_RAW_KLINES)) as mock:
        monkeypatch.setattr(binance, "shared_client", lambda: mock)
        rows = fetch_klines_range(_SPOT, "1h", 0, 3600)

    assert len(rows) == 2


def test_fetch_ohlcv_uses_shared_client(monkeypatch: pytest.MonkeyPatch) -> None:
    with _mock_client(lambda _: Response(200, json=_RAW_KLINES)) as mock:
        monkeypatch.setattr(binance, "shared_client", lambda: mock)
        result = fetch_ohlcv(_SPOT, "1h", 500)

    assert len(result.frame) == 2


def test_shared_client_is_reused_until_closed() -> None:
    binance.close_shared_client()
    try:
        first = binance.shared_client()
        assert binance.shared_client() is first, "同一进程内必须复用同一个连接池"

        binance.close_shared_client()
        assert first.is_closed
        second = binance.shared_client()
        assert second is not first and not second.is_closed
    finally:
        binance.close_shared_client()


class _KeepaliveRecorder:
    def __init__(self) -> None:
        self.keys: list[object] = []

    def touch(self, key: object) -> None:
        self.keys.append(key)


def test_fetch_ohlcv_records_resolved_market_for_keepalive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _KeepaliveRecorder()
    monkeypatch.setattr(binance, "_keepalive", recorder)

    with _mock_client(lambda _: Response(200, json=_RAW_KLINES)) as mock:
        monkeypatch.setattr(binance, "shared_client", lambda: mock)
        fetch_ohlcv(_SPOT, "1h", 500)

    assert recorder.keys == [Market.SPOT], "必须按实际命中的市场保活"


def test_fetch_ohlcv_records_usdm_for_keepalive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _KeepaliveRecorder()
    monkeypatch.setattr(binance, "_keepalive", recorder)

    with _mock_client(lambda _: Response(200, json=_RAW_KLINES)) as mock:
        monkeypatch.setattr(binance, "shared_client", lambda: mock)
        fetch_ohlcv(_ZHIPU_USDM, "1h", 500)

    assert recorder.keys == [Market.USDM], "必须按实际命中的市场保活"


def _market_handler(
    market: Market,
    response: Callable[[], Response],
    hosts: list[str],
) -> Callable[[Request], Response]:
    expected = "fapi.binance.com" if market is Market.USDM else "api.binance.com"

    def handler(request: Request) -> Response:
        hosts.append(request.url.host)
        if request.url.host != expected:
            raise AssertionError(f"未预期的行情域名: {request.url.host}")
        return response()

    return handler


def _invalid_symbol() -> Response:
    return Response(400, json={"code": -1121, "msg": "Invalid symbol."})


def test_fetch_ohlcv_keeps_spot_when_symbol_is_listed() -> None:
    hosts: list[str] = []

    with _mock_client(
        _market_handler(Market.SPOT, lambda: Response(200, json=_RAW_KLINES), hosts)
    ) as client:
        result = fetch_ohlcv(_SPOT, "1h", 500, client=client)

    assert hosts == ["api.binance.com"], "spot 必须走 api.binance.com"
    assert result.instrument.market is Market.SPOT


def test_fetch_ohlcv_usdm_never_falls_back_to_spot() -> None:
    hosts: list[str] = []

    with (
        _mock_client(
            _market_handler(Market.USDM, _invalid_symbol, hosts)
        ) as client,
        pytest.raises(UnknownSymbolError, match="ZHIPUUSDT"),
    ):
        fetch_ohlcv(_ZHIPU_USDM, "1h", 500, client=client)

    assert hosts == ["fapi.binance.com"], "显式市场不得回退到另一个市场"


def test_fetch_ohlcv_raises_for_unknown_symbol_in_explicit_market() -> None:
    hosts: list[str] = []

    with (
        _mock_client(
            _market_handler(Market.SPOT, _invalid_symbol, hosts)
        ) as client,
        pytest.raises(UnknownSymbolError, match="NOPEUSDT"),
    ):
        fetch_ohlcv(_NOPE, "1h", 500, client=client)

    assert hosts == ["api.binance.com"]


# ---------------------------------------------------------------------------
# API 载荷
# ---------------------------------------------------------------------------


def test_build_chart_response_maps_bars_and_pivots() -> None:
    frame = _triangle_frame()
    result = chart_payloads.build_chart_response(frame, _SPOT, "1h")

    assert isinstance(result, ChartResponse)
    assert result.symbol == "BTCUSDT"
    assert result.interval == "1h"
    assert len(result.bars) == len(frame)
    assert result.bars[0].time == int(frame["time"].iloc[0])
    assert result.bars[0].high == float(frame["high"].iloc[0])

    zz = zigzag_indicator(frame)
    assert len(result.pivots) == len(zz.pivots) >= 2
    assert [pivot.time for pivot in result.pivots] == [
        int(frame["time"].iloc[p.index]) for p in zz.pivots
    ]
    assert [pivot.value for pivot in result.pivots] == [p.price for p in zz.pivots]
    assert [pivot.confirmed for pivot in result.pivots] == [
        p.confirmed for p in zz.pivots
    ]
    assert all(
        a.kind != b.kind for a, b in itertools.pairwise(result.pivots)
    ), "折点方向必须交替"

    seen_kinds: set[str] = set()
    for pivot in result.pivots:
        if not pivot.confirmed:
            assert pivot.label is PivotLabel.NA, "未确认折点不应有结构标签"
        elif pivot.kind not in seen_kinds:
            assert pivot.label is PivotLabel.NA, "首个同类折点没有可比基准"
            seen_kinds.add(pivot.kind)
        else:
            assert pivot.label in {
                PivotLabel.HH,
                PivotLabel.HL,
                PivotLabel.LH,
                PivotLabel.LL,
                PivotLabel.EQH,
                PivotLabel.EQL,
            }, f"确认折点标签异常：{pivot.label}"


def test_build_chart_response_honors_pattern_min_score() -> None:
    frame = _triangle_frame()

    loose = chart_payloads.build_chart_response(
        frame, _SPOT, "1h", pattern_min_score=0.0
    )
    strict = chart_payloads.build_chart_response(
        frame, _SPOT, "1h", pattern_min_score=1.01
    )

    assert len(loose.patterns) >= 1, "0 分门槛应保留候选形态"
    assert strict.patterns == [], "高于满分的门槛不应留下任何形态"


def test_build_chart_response_includes_smc() -> None:
    frame = _smc_frame()
    result = chart_payloads.build_chart_response(frame, _SPOT, "1h")

    assert result.smc.version == "smc-chart-v1"
    assert result.smc.as_of_time == int(frame["time"].iloc[-2])
    assert len(result.smc.structure) == 1, f"应有一次 BOS，实际 {result.smc.structure}"
    event = result.smc.structure[0]
    assert event.kind is StructureEventKind.BOS
    assert event.direction is TrendBias.BULLISH
    assert event.level_price == 12.0
    assert event.break_price == 13.0
    assert result.smc.dealing_range is not None
    assert result.smc.dealing_range.end_time == int(frame["time"].iloc[-2])
    assert result.smc.liquidity, "应至少保留一个未扫流动性池"


def test_build_chart_response_includes_trend_speed() -> None:
    frame = _triangle_frame()
    result = chart_payloads.build_chart_response(frame, _SPOT, "1h")

    speed = result.trend_speed
    assert speed is not None, "三角波行情应有足够折点计算趋势速度"
    assert speed.version == "trend-speed-v1"
    assert speed.shape is TrendShape.MIXED, "等高/等低折点的速度应归为混合"
    assert speed.high_speed_pct == pytest.approx(0.0)
    assert speed.low_speed_pct == pytest.approx(0.0)
    assert speed.high_count >= 3
    assert speed.low_count >= 3
    assert speed.span_bars > 0
    times = {int(value) for value in frame["time"]}
    assert speed.start_time in times
    assert speed.end_time in times
    assert speed.start_time < speed.end_time
    assert [line.role for line in speed.lines] == ["high", "low"]
    for line in speed.lines:
        assert line.start_time == speed.start_time
        assert line.end_time == speed.end_time


def test_smc_structure_event_times_map_to_bar_times() -> None:
    frame = _smc_frame()
    result = chart_payloads.build_chart_response(frame, _SPOT, "1h")

    times = {int(value) for value in frame["time"]}
    assert result.smc.structure
    for event in result.smc.structure:
        assert event.time in times
        assert event.level_time in times
        assert event.level_time < event.time, "level 极值必须早于突破根"
        assert event.time == int(frame["time"].iloc[15])
        assert event.level_time == int(frame["time"].iloc[6])


def test_smc_dealing_range_uses_as_of_time() -> None:
    frame = _smc_frame()
    result = chart_payloads.build_chart_response(frame, _SPOT, "1h")

    dealing_range = result.smc.dealing_range
    assert dealing_range is not None
    assert dealing_range.start_time <= dealing_range.confirm_time
    assert dealing_range.confirm_time <= dealing_range.end_time
    assert dealing_range.end_time == int(frame["time"].iloc[-2])
    assert dealing_range.high > dealing_range.low


def test_smc_liquidity_times_map_to_bar_times() -> None:
    frame = _smc_frame()
    result = chart_payloads.build_chart_response(frame, _SPOT, "1h")

    times = {int(value) for value in frame["time"]}
    assert result.smc.liquidity
    for pool in result.smc.liquidity:
        assert pool.time in times
        assert pool.confirm_time in times
        assert pool.confirm_time >= pool.time
        if pool.swept_time is not None:
            assert pool.swept_time in times


def test_pattern_payload_maps_indices_to_bar_times(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    match = PatternMatch(
        id="double_top-10-20",
        kind=PatternKind.DOUBLE_TOP,
        direction=PatternDirection.BEARISH,
        status=PatternStatus.CONFIRMED,
        forming_reason=None,
        score=0.8,
        start_index=10,
        end_index=20,
        confirmed_at_index=25,
        points=(
            PatternVertex(10, 110.0, VertexRole.FIRST_PEAK, PivotKind.HIGH),
            PatternVertex(14, 100.0, VertexRole.NECKLINE, PivotKind.LOW),
            PatternVertex(20, 110.0, VertexRole.SECOND_PEAK, PivotKind.HIGH),
        ),
        guides=(PatternGuide(GuideRole.NECKLINE, 10, 100.0, 20, 100.0),),
    )

    def fake_detect(*_args: object, **_kwargs: object) -> list[PatternMatch]:
        return [match]

    monkeypatch.setattr(chart_payloads, "detect_patterns", fake_detect)
    frame = _triangle_frame()

    result = chart_payloads.build_chart_response(frame, _SPOT, "1h")

    assert len(result.patterns) == 1
    pattern = result.patterns[0]
    assert pattern.id == "double_top-10-20"
    assert pattern.kind is PatternKind.DOUBLE_TOP
    assert pattern.name == "双顶"
    assert pattern.direction is PatternDirection.BEARISH
    assert pattern.status is PatternStatus.CONFIRMED
    assert pattern.start_time == int(frame["time"].iloc[10])
    assert pattern.end_time == int(frame["time"].iloc[20])
    assert pattern.confirmed_at_time == int(frame["time"].iloc[25])
    assert [point.time for point in pattern.points] == [
        int(frame["time"].iloc[10]),
        int(frame["time"].iloc[14]),
        int(frame["time"].iloc[20]),
    ]
    assert pattern.points[0].kind == "high"
    assert pattern.points[1].kind == "low"
    assert pattern.lines[0].start_time == int(frame["time"].iloc[10])
    assert pattern.lines[0].end_time == int(frame["time"].iloc[20])


# ---------------------------------------------------------------------------
# /api/trend-bars
# ---------------------------------------------------------------------------


def test_trend_bars_endpoint_returns_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)

    response = TestClient(api_module.app).get(
        "/api/trend-bars",
        params={
            "symbol": "BTCUSDT",
            "market": "spot",
            "interval": "1h",
            "limit": 120,
            "atr_period": 8,
            "atr_multiple": 1.0,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["symbol"] == "BTCUSDT"
    assert payload["market"] == "spot"
    assert payload["interval"] == "1h"
    assert payload["atr_period"] == 8
    assert payload["atr_multiple"] == 1.0
    assert len(payload["bars"]) >= 2

    bars = payload["bars"]
    assert payload["warmup_bars"] == bars[0]["start_bar_index"] - 1
    assert bars[-1]["is_complete"] is False
    assert bars[-1]["end_bar_index"] == 119

    for previous, current in itertools.pairwise(bars):
        assert current["start_time"] == previous["end_time"], "趋势段必须首尾相接"

    for bar in bars:
        assert bar["bar_count"] > 0
        assert bar["duration_sec"] == bar["bar_count"] * 3600
        assert bar["low"] <= min(bar["open"], bar["close"])
        assert bar["high"] >= max(bar["open"], bar["close"])
        assert bar["direction"] in {"up", "down"}
        assert bar["has_gap"] is False


def test_trend_bars_supports_month_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """月线趋势 K 线必须按日历月计算段时长，不能假定每根 30/31 天。"""
    times = np.array(
        [shift_open("1M", 1_700_000_000, index) for index in range(120)],
        dtype=np.int64,
    )
    frame = _triangle_frame(120)
    frame["time"] = times

    def fake_load(
        instrument: Instrument, interval: str, limit: int
    ) -> OhlcvResult:
        return OhlcvResult(instrument, frame)

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)

    response = TestClient(api_module.app).get(
        "/api/trend-bars",
        params={
            "symbol": "BTCUSDT",
            "market": "spot",
            "interval": "1M",
            "limit": 120,
            "atr_period": 8,
            "atr_multiple": 1.0,
        },
    )

    assert response.status_code == 200, response.text
    bars = response.json()["bars"]
    assert bars, "三角波应产生至少一个趋势段"
    for previous, current in itertools.pairwise(bars):
        assert current["start_time"] == previous["end_time"], (
            "趋势段必须首尾相接"
        )
    for bar in bars:
        assert bar["has_gap"] is False, "连续月线不应被误报缺口"
        assert bar["start_time"] == next_open(
            "1M", int(times[bar["start_bar_index"] - 1])
        )
        assert bar["end_time"] == next_open(
            "1M", int(times[bar["end_bar_index"]])
        )


def test_trend_bars_endpoint_rejects_invalid_params(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)
    client = TestClient(api_module.app)
    base = {
        "symbol": "BTCUSDT",
        "market": "spot",
        "interval": "1h",
        "limit": 120,
    }

    assert client.get(
        "/api/trend-bars", params={**base, "atr_period": 1}
    ).status_code == 422
    assert client.get(
        "/api/trend-bars", params={**base, "atr_multiple": 0}
    ).status_code == 422
    assert client.get(
        "/api/trend-bars", params={**base, "interval": "3h"}
    ).status_code == 422
    assert client.get(
        "/api/trend-bars", params={**base, "market": "coinm"}
    ).status_code == 422


def test_trend_bars_endpoint_maps_upstream_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(
        instrument: Instrument, interval: str, limit: int
    ) -> OhlcvResult:
        raise BinanceError("上游不可用")

    monkeypatch.setattr(quotes, "load_ohlcv", fail)

    response = TestClient(api_module.app).get(
        "/api/trend-bars",
        params={"symbol": "BTCUSDT", "market": "spot", "interval": "1h"},
    )

    assert response.status_code == 502
    assert "上游不可用" in response.json()["detail"]


def test_build_trend_bars_response_marks_data_gap() -> None:
    frame = _triangle_frame()
    gapped = pd.concat(
        [frame.iloc[:60], frame.iloc[61:]]
    ).reset_index(drop=True)

    payload = chart_payloads.build_trend_bars_response(gapped, _SPOT, "1h")

    assert payload.bars
    assert any(bar.has_gap for bar in payload.bars)
    assert all(
        bar.duration_sec >= bar.bar_count * 3600 for bar in payload.bars
    )


# ---------------------------------------------------------------------------
# /api/chart
# ---------------------------------------------------------------------------


def test_chart_endpoint_returns_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "BTCUSDT", "market": "spot", "interval": "1h", "limit": 500},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["symbol"] == "BTCUSDT"
    assert payload["market"] == "spot"
    assert len(payload["bars"]) == 120
    assert len(payload["pivots"]) >= 2
    assert isinstance(payload["patterns"], list)
    assert "alpha_trend" not in payload, "指标数据改由 /api/studies 提供"
    assert "trend_channel" not in payload, "指标数据改由 /api/studies 提供"


def test_chart_endpoint_without_start_keeps_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, int] = {}

    def fake_load(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        seen["limit"] = limit
        return _stub_fetch(instrument, interval, limit)

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "BTCUSDT", "market": "spot", "interval": "1h", "limit": 500},
    )

    assert response.status_code == 200
    assert seen == {"limit": 500}, "默认路径应原样使用 limit"


def test_chart_endpoint_with_start_computes_covering_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_700_000_000 + 100 * 3600
    start = 1_700_000_000
    seen: dict[str, int] = {}

    def fake_load(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        seen["limit"] = limit
        return _stub_fetch(instrument, interval, limit)

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)
    monkeypatch.setattr(windows.time, "time", lambda: float(now))

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "BTCUSDT", "market": "spot", "interval": "1h", "limit": 500, "start": start},
    )

    assert response.status_code == 200
    assert seen == {"limit": 102}, f"100 根跨度 + 2 根对齐余量，实际 {seen.get('limit')}"


def test_chart_endpoint_start_floors_at_minimum(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_700_000_000
    seen: dict[str, int] = {}

    def fake_load(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        seen["limit"] = limit
        return _stub_fetch(instrument, interval, limit)

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)
    monkeypatch.setattr(windows.time, "time", lambda: float(now))

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "BTCUSDT", "market": "spot", "interval": "1h", "start": now - 30},
    )

    assert response.status_code == 200
    assert seen == {"limit": 50}, f"起点太近时至少 50 根，实际 {seen.get('limit')}"


def test_chart_endpoint_start_caps_at_max_bars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 10_000_000_000
    seen: dict[str, int] = {}

    def fake_load(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        seen["limit"] = limit
        return _stub_fetch(instrument, interval, limit)

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)
    monkeypatch.setattr(windows.time, "time", lambda: float(now))

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "BTCUSDT", "market": "spot", "interval": "1h", "start": 0},
    )

    assert response.status_code == 200
    assert seen == {"limit": 50_000}, (
        f"起点过远时截断到 50000 根（与最大回测窗口一致），实际 {seen.get('limit')}"
    )


def test_chart_reuses_cached_ohlcv(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    frame = _triangle_frame()
    last_time = int(frame["time"].iloc[-1])
    store = KlineStore(cache_dir=tmp_path, clock=lambda: float(last_time + 3600))
    store.write(
        KlineKey(Market.SPOT, "BTCUSDT", "1h"),
        frame,
        earliest_verified=None,
    )
    monkeypatch.setattr(quotes, "_store", store)

    calls: list[tuple[str, int]] = []

    def fake_fetch(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        calls.append((interval, limit))
        if interval != "1h":
            raise BinanceError("4h 不可用")
        return OhlcvResult(instrument, frame.tail(2).reset_index(drop=True))

    def fake_range(
        instrument: Instrument,
        interval: str,
        start_sec: int,
        end_sec: int,
    ) -> list[KlineRow]:
        return []

    monkeypatch.setattr(quotes, "fetch_ohlcv", fake_fetch)
    monkeypatch.setattr(quotes, "fetch_klines_range", fake_range)

    client = TestClient(api_module.app)
    params = {"symbol": "BTCUSDT", "market": "spot", "interval": "1h", "limit": 50}

    assert client.get("/api/chart", params=params).status_code == 200
    assert client.get("/api/chart", params=params).status_code == 200

    assert calls == [("1h", 2)], (
        "磁盘已覆盖窗口时只拉 2 根尾部；图表不再为信号附带 4h 请求，"
        "重复请求命中内存缓存"
    )


def test_chart_endpoint_uppercases_symbol(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def fake_fetch(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        seen.append(instrument.symbol)
        return OhlcvResult(instrument, _triangle_frame())

    monkeypatch.setattr(quotes, "load_ohlcv", fake_fetch)
    TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "btcusdt", "market": "spot", "interval": "1h", "limit": 500},
    )

    assert set(seen) == {"BTCUSDT"}, "1h 图会额外拉 4h 计算 H3，标的必须同名"


def test_chart_endpoint_requests_explicit_market(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Market] = []

    def fake_fetch(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        seen.append(instrument.market)
        return OhlcvResult(instrument, _triangle_frame())

    monkeypatch.setattr(quotes, "load_ohlcv", fake_fetch)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "ZHIPUUSDT", "interval": "1h", "limit": 500, "market": "usdm"},
    )

    assert response.status_code == 200
    assert set(seen) == {Market.USDM}, "4h 预热请求必须沿用同一个 market"
    assert response.json()["market"] == "usdm"


def test_chart_endpoint_exposes_stale_cache_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_fetch(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        del interval, limit
        return OhlcvResult(
            instrument,
            _triangle_frame(),
            stale=True,
            last_bar_time=123,
            age_seconds=7_200,
            warning="行情源不可用，当前显示缓存数据。",
        )

    monkeypatch.setattr(quotes, "load_ohlcv", fake_fetch)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "ZECUSDC", "market": "usdm", "interval": "5m", "limit": 500},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["stale"] is True
    assert body["last_bar_time"] == 123
    assert body["data_age_seconds"] == 7_200
    assert "行情源不可用" in body["warning"]


def test_chart_endpoint_rejects_unknown_market(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "BTCUSDT", "market": "margin", "interval": "1h", "limit": 500},
    )

    assert response.status_code == 422


def test_chart_endpoint_returns_502_on_upstream_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        raise BinanceError("行情源不可用")

    monkeypatch.setattr(quotes, "load_ohlcv", boom)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "BTCUSDT", "market": "spot", "interval": "1h", "limit": 500},
    )

    assert response.status_code == 502
    assert "行情源不可用" in response.json()["detail"]


def test_chart_endpoint_range_uses_load_ohlcv_range(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def fake_range(
        instrument: Instrument,
        interval: str,
        start_sec: int,
        end_sec: int,
    ) -> OhlcvResult:
        seen.update(
            instrument=instrument.key,
            interval=interval,
            start=start_sec,
            end=end_sec,
        )
        return OhlcvResult(instrument, _triangle_frame())

    def fail_load(*args: object, **kwargs: object) -> OhlcvResult:
        raise AssertionError("range 请求不应调用 load_ohlcv")

    monkeypatch.setattr(quotes, "load_ohlcv", fail_load)
    monkeypatch.setattr(quotes, "load_ohlcv_range", fake_range)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={
            "symbol": "btcusdt",
            "market": "spot",
            "interval": "5m",
            "start": 1_700_000_000,
            "end": 1_700_003_000,
        },
    )

    assert response.status_code == 200
    assert seen == {
        "instrument": "binance:spot:BTCUSDT",
        "interval": "5m",
        "start": 1_700_000_000,
        "end": 1_700_003_000,
    }
    assert len(response.json()["bars"]) == 120


def test_chart_endpoint_range_requires_start(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "BTCUSDT", "market": "spot", "interval": "1h", "end": 1_700_003_000},
    )

    assert response.status_code == 422
    assert "start" in response.json()["detail"]


def test_chart_endpoint_range_rejects_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={
            "symbol": "BTCUSDT",
            "market": "spot",
            "interval": "1h",
            "start": 1_700_003_000,
            "end": 1_700_003_000,
        },
    )

    assert response.status_code == 422
    assert "end 必须大于 start" in response.json()["detail"]


def test_chart_endpoint_range_rejects_too_large(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    def fake_range(*args: object, **kwargs: object) -> OhlcvResult:
        nonlocal called
        called = True
        return OhlcvResult(_SPOT, _triangle_frame())

    monkeypatch.setattr(quotes, "load_ohlcv_range", fake_range)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={
            "symbol": "BTCUSDT",
            "market": "spot",
            "interval": "1m",
            "start": 1_700_000_000,
            "end": 1_700_000_000 + 5000 * 60,
        },
    )

    assert response.status_code == 422
    assert "区间过大" in response.json()["detail"]
    assert called is False, "超限请求必须在读行情前拒绝"


def test_chart_endpoint_range_returns_502_on_upstream_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(
        instrument: Instrument,
        interval: str,
        start_sec: int,
        end_sec: int,
    ) -> OhlcvResult:
        raise BinanceError("区间行情不可用")

    monkeypatch.setattr(quotes, "load_ohlcv_range", boom)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={
            "symbol": "BTCUSDT",
            "market": "spot",
            "interval": "5m",
            "start": 1_700_000_000,
            "end": 1_700_003_000,
        },
    )

    assert response.status_code == 502
    assert "区间行情不可用" in response.json()["detail"]


def test_chart_endpoint_rejects_invalid_symbol(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "BTC/USDT", "market": "spot", "interval": "1h", "limit": 500},
    )

    assert response.status_code == 422


def test_chart_endpoint_rejects_invalid_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "BTCUSDT", "market": "spot", "interval": "7h", "limit": 500},
    )

    assert response.status_code == 422


def test_chart_endpoint_rejects_limit_out_of_range(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)

    response = TestClient(api_module.app).get(
        "/api/chart",
        params={"symbol": "BTCUSDT", "market": "spot", "interval": "1h", "limit": 5},
    )

    assert response.status_code == 422


# ---------------------------------------------------------------------------
# /api/studies
# ---------------------------------------------------------------------------


def _studies_body(
    studies: Sequence[Mapping[str, object]] | None = None,
    **overrides: object,
) -> dict[str, object]:
    body: dict[str, object] = {
        "market": "spot",
        "symbol": "BTCUSDT",
        "interval": "1h",
        "limit": 500,
        "studies": studies
        if studies is not None
        else [
            {"kind": "alpha_trend", "period": 8, "atr_multiple": 1.0},
            {"kind": "zigzag", "period": 5, "atr_multiple": 2.0},
            {"kind": "trend_channel", "period": 8, "atr_multiple": 1.0},
        ],
    }
    body.update(overrides)
    return body


def test_studies_endpoint_returns_window_and_datasets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = _trend_channel_frame()
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_channel_fetch)

    response = TestClient(api_module.app).post(
        "/api/studies", json=_studies_body()
    )

    assert response.status_code == 200
    payload = response.json()
    times = frame["time"].astype("int64").to_numpy()
    assert payload["symbol"] == "BTCUSDT"
    assert payload["interval"] == "1h"
    assert payload["market"] == "spot"
    assert payload["window"] == {
        "first_time": int(times[0]),
        "last_time": int(times[-1]),
        "bars": len(frame),
        "settled_time": int(times[-2]),
    }

    datasets = {item["key"]: item for item in payload["datasets"]}
    assert set(datasets) == {
        "alpha_trend:8:1.000000",
        "zigzag:5:2.000000",
        "trend_channel:8:1.000000",
    }
    alpha = datasets["alpha_trend:8:1.000000"]
    assert alpha["kind"] == "alpha_trend"
    assert alpha["version"] == "alpha-trend-v1"
    assert alpha["points"]

    zigzag = datasets["zigzag:5:2.000000"]
    assert zigzag["kind"] == "zigzag"
    assert zigzag["version"] == "zigzag-v1"
    assert zigzag["pivots"]

    channel = datasets["trend_channel:8:1.000000"]
    assert channel["kind"] == "trend_channel"
    assert channel["version"] == "trend-channel-v4"
    assert channel["alpha_trend"], "趋势通道自带 AlphaTrend 骨架"
    assert channel["pivots"], "趋势通道自带 Zigzag 骨架"
    assert channel["breaks"], "夹具必须产生至少一次破线"
    bar_times = set(times.tolist())
    for line in channel["lines"]:
        assert line["first_time"] in bar_times
        assert line["second_time"] in bar_times
        assert line["first_time"] < line["second_time"]
        assert line["valid_from_time"] >= line["second_time"]
        if line["valid_until_time"] is None:
            assert line["draw_end_time"] == int(times[-1])
        else:
            assert line["draw_end_time"] == line["valid_until_time"]
            assert line["valid_until_time"] >= line["valid_from_time"]
    for event in channel["breaks"]:
        assert event["time"] in bar_times
        assert event["break_time"] in bar_times
        assert event["first_time"] < event["time"]
        assert event["second_time"] < event["time"]
    assert channel["leg_chip_version"] == "leg-chip-distribution-v1"
    assert channel["leg_chips"], "趋势通道必须带逐笔筹码"
    for leg in channel["leg_chips"]:
        assert leg["start_time"] in bar_times
        assert leg["end_time"] in bar_times
        assert leg["start_time"] < leg["end_time"]
        assert leg["direction"] in {"up", "down"}
        assert leg["total_volume"] > 0
        assert leg["poc"] > 0
        assert 0 < leg["poc_share"] <= 1
        assert leg["bins"], "每笔至少要有格子"
        assert sum(item["weight"] for item in leg["bins"]) == pytest.approx(
            1.0, rel=1e-6
        )
        if leg["confirmed"]:
            assert leg["known_time"] in bar_times
            assert leg["known_time"] >= leg["end_time"]
        else:
            assert leg["known_time"] is None
        for peak in leg["peaks"]:
            assert peak["low"] < peak["price"] < peak["high"]
            assert peak["share"] > 0


def test_studies_endpoint_returns_chanlun_dataset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = _trend_channel_frame()
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_channel_fetch)

    response = TestClient(api_module.app).post(
        "/api/studies",
        json=_studies_body(
            studies=[
                {"kind": "chanlun", "period": 8, "atr_multiple": 1.0}
            ]
        ),
    )

    assert response.status_code == 200
    [dataset] = response.json()["datasets"]
    assert dataset["key"] == "chanlun:8:1.000000"
    assert dataset["kind"] == "chanlun"
    assert dataset["version"] == "chanlun-v1"
    assert dataset["bis"], "夹具必须产生笔"
    times = set(frame["time"].astype("int64").tolist())
    for bi in dataset["bis"]:
        assert bi["start_time"] in times
        assert bi["end_time"] in times
        assert bi["start_time"] < bi["end_time"]
        assert bi["direction"] in {"up", "down"}
        if bi["known_time"] is not None:
            assert bi["known_time"] in times
    for key in ("segments", "zhongshus", "trends", "divergences", "signals"):
        assert isinstance(dataset[key], list)
    for zhongshu in dataset["zhongshus"]:
        assert zhongshu["zg"] > zhongshu["zd"]


def test_studies_endpoint_uses_same_limit_as_chart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[int] = []

    def fake_load(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        seen.append(limit)
        return OhlcvResult(instrument, _triangle_frame())

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)

    response = TestClient(api_module.app).post(
        "/api/studies", json=_studies_body(limit=321)
    )

    assert response.status_code == 200
    assert seen == [321], "studies 必须原样复用 chart 的窗口参数"


def test_studies_endpoint_accepts_range(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[int, int]] = []

    def fake_range(
        instrument: Instrument,
        interval: str,
        start: int,
        end: int,
    ) -> OhlcvResult:
        seen.append((start, end))
        return OhlcvResult(instrument, _triangle_frame())

    monkeypatch.setattr(quotes, "load_ohlcv_range", fake_range)

    response = TestClient(api_module.app).post(
        "/api/studies",
        json=_studies_body(start=1_700_000_000, end=1_700_003_000),
    )

    assert response.status_code == 200
    assert seen == [(1_700_000_000, 1_700_003_000)]


def test_studies_endpoint_rejects_oversized_range_before_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    def fake_range(
        instrument: Instrument,
        interval: str,
        start: int,
        end: int,
    ) -> OhlcvResult:
        nonlocal called
        called = True
        return OhlcvResult(instrument, _triangle_frame())

    monkeypatch.setattr(quotes, "load_ohlcv_range", fake_range)

    response = TestClient(api_module.app).post(
        "/api/studies",
        json=_studies_body(
            interval="1m",
            start=1_700_000_000,
            end=1_700_000_000 + 5000 * 60 + 60,
        ),
    )

    assert response.status_code == 422
    assert "区间过大" in response.json()["detail"]
    assert called is False


def test_studies_endpoint_dedupes_duplicate_specs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)
    duplicate = {"kind": "alpha_trend", "period": 8, "atr_multiple": 1.0}

    response = TestClient(api_module.app).post(
        "/api/studies", json=_studies_body([duplicate, duplicate])
    )

    assert response.status_code == 200
    datasets = response.json()["datasets"]
    assert len(datasets) == 1
    assert datasets[0]["key"] == "alpha_trend:8:1.000000"


def test_studies_endpoint_allows_empty_specs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)

    response = TestClient(api_module.app).post(
        "/api/studies", json=_studies_body([])
    )

    assert response.status_code == 200
    assert response.json()["datasets"] == []


@pytest.mark.parametrize(
    "study",
    [
        {"kind": "alpha_trend", "period": 1, "atr_multiple": 1.0},
        {"kind": "alpha_trend", "period": 8, "atr_multiple": 0.0},
        {"kind": "alpha_trend", "period": 8, "atr_multiple": 11.0},
        {"kind": "bogus", "period": 8, "atr_multiple": 1.0},
    ],
)
def test_studies_endpoint_rejects_invalid_specs(
    monkeypatch: pytest.MonkeyPatch,
    study: dict[str, object],
) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)

    response = TestClient(api_module.app).post(
        "/api/studies", json=_studies_body([study])
    )

    assert response.status_code == 422


def test_studies_endpoint_rejects_too_many_specs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)
    studies = [
        {"kind": "zigzag", "period": 8, "atr_multiple": 1.0}
        for _ in range(33)
    ]

    response = TestClient(api_module.app).post(
        "/api/studies", json=_studies_body(studies)
    )

    assert response.status_code == 422


def test_studies_endpoint_rejects_invalid_symbol(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_fetch)

    response = TestClient(api_module.app).post(
        "/api/studies", json=_studies_body(symbol="BTC/USDT")
    )

    assert response.status_code == 422


def test_studies_endpoint_returns_502_on_upstream_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        raise BinanceError("studies 行情不可用")

    monkeypatch.setattr(quotes, "load_ohlcv", boom)

    response = TestClient(api_module.app).post(
        "/api/studies", json=_studies_body()
    )

    assert response.status_code == 502
    assert "studies 行情不可用" in response.json()["detail"]


# ---------------------------------------------------------------------------
# /api/studies · daily_ohlc
# ---------------------------------------------------------------------------

_DAILY_DAY = 86_400
_DAILY_DAY_START = 1_699_920_000  # UTC 00:00


def _daily_ohlc_frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    """D1 全天 + D2 前 6 小时的小时线，以及 D0–D3 四根日线。"""
    times = np.concatenate(
        [
            _DAILY_DAY_START
            + _DAILY_DAY
            + np.arange(24, dtype=np.int64) * 3600,
            _DAILY_DAY_START
            + 2 * _DAILY_DAY
            + np.arange(6, dtype=np.int64) * 3600,
        ]
    )
    close = np.full(len(times), 100.0)
    intraday = pd.DataFrame(
        {
            "time": times,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(len(times), 10.0),
        }
    )
    daily = pd.DataFrame(
        {
            "time": _DAILY_DAY_START
            + np.arange(4, dtype=np.int64) * _DAILY_DAY,
            "open": np.array([90.0, 100.0, 110.0, 120.0]),
            "high": np.array([95.0, 112.0, 115.0, 125.0]),
            "low": np.array([85.0, 98.0, 104.0, 118.0]),
            "close": np.array([92.0, 108.0, 105.0, 122.0]),
            "volume": np.array([1.0, 2.0, 3.0, 4.0]),
        }
    )
    return intraday, daily


def test_studies_endpoint_returns_daily_ohlc_bars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intraday, daily = _daily_ohlc_frames()
    calls: list[tuple[str, int]] = []

    def fake_load(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        calls.append((interval, limit))
        return OhlcvResult(instrument, daily if interval == "1d" else intraday)

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)
    monkeypatch.setattr(
        windows.time,
        "time",
        lambda: _DAILY_DAY_START + 3 * _DAILY_DAY + 3600,
    )

    response = TestClient(api_module.app).post(
        "/api/studies",
        json=_studies_body(
            interval="1h",
            limit=500,
            studies=[{"kind": "daily_ohlc"}],
        ),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["window"]["bars"] == len(intraday)
    [dataset] = payload["datasets"]
    assert dataset["key"] == "daily_ohlc:8:1.000000"
    assert dataset["kind"] == "daily_ohlc"
    assert dataset["version"] == "daily-ohlc-v1"
    assert dataset["bars"] == [
        {
            "time": _DAILY_DAY_START + _DAILY_DAY,
            "open": 100.0,
            "high": 112.0,
            "low": 98.0,
            "close": 108.0,
        },
        {
            "time": _DAILY_DAY_START + 2 * _DAILY_DAY,
            "open": 110.0,
            "high": 115.0,
            "low": 104.0,
            "close": 105.0,
        },
    ]
    assert calls[0] == ("1h", 500)
    assert calls[1] == ("1d", 3), "日线请求需覆盖首日到当前日"


def test_studies_endpoint_daily_ohlc_uses_range_for_closed_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intraday, daily = _daily_ohlc_frames()
    seen: list[tuple[str, int, int]] = []

    def fake_range(
        instrument: Instrument,
        interval: str,
        start: int,
        end: int,
    ) -> OhlcvResult:
        seen.append((interval, start, end))
        return OhlcvResult(instrument, daily if interval == "1d" else intraday)

    monkeypatch.setattr(quotes, "load_ohlcv_range", fake_range)
    start = _DAILY_DAY_START + _DAILY_DAY
    end = _DAILY_DAY_START + 2 * _DAILY_DAY + 5 * 3600

    response = TestClient(api_module.app).post(
        "/api/studies",
        json=_studies_body(
            interval="1h",
            start=start,
            end=end,
            studies=[{"kind": "daily_ohlc"}],
        ),
    )

    assert response.status_code == 200
    [dataset] = response.json()["datasets"]
    assert [bar["time"] for bar in dataset["bars"]] == [
        _DAILY_DAY_START + _DAILY_DAY,
        _DAILY_DAY_START + 2 * _DAILY_DAY,
    ]
    assert seen == [
        ("1h", start, end),
        (
            "1d",
            _DAILY_DAY_START + _DAILY_DAY,
            _DAILY_DAY_START + 2 * _DAILY_DAY,
        ),
    ]


def test_studies_endpoint_daily_ohlc_empty_on_daily_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intraday, daily = _daily_ohlc_frames()
    calls: list[str] = []

    def fake_load(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        calls.append(interval)
        return OhlcvResult(instrument, daily if interval == "1d" else intraday)

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)

    response = TestClient(api_module.app).post(
        "/api/studies",
        json=_studies_body(
            interval="1d",
            limit=500,
            studies=[{"kind": "daily_ohlc"}],
        ),
    )

    assert response.status_code == 200
    [dataset] = response.json()["datasets"]
    assert dataset["kind"] == "daily_ohlc"
    assert dataset["bars"] == []
    assert calls == ["1d"], "非日内周期不应再请求日线数据"


def test_studies_endpoint_daily_ohlc_maps_daily_error_to_502(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intraday, _ = _daily_ohlc_frames()

    def fake_load(
        instrument: Instrument,
        interval: str,
        limit: int,
    ) -> OhlcvResult:
        if interval == "1d":
            raise BinanceError("日线行情不可用")
        return OhlcvResult(instrument, intraday)

    monkeypatch.setattr(quotes, "load_ohlcv", fake_load)

    response = TestClient(api_module.app).post(
        "/api/studies",
        json=_studies_body(
            interval="1h",
            limit=500,
            studies=[{"kind": "daily_ohlc"}],
        ),
    )

    assert response.status_code == 502
    assert "日线行情不可用" in response.json()["detail"]


# ---------------------------------------------------------------------------
# /api/studies · squeeze_momentum
# ---------------------------------------------------------------------------


def test_studies_endpoint_returns_squeeze_momentum_dataset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = _trend_channel_frame()
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_channel_fetch)

    response = TestClient(api_module.app).post(
        "/api/studies",
        json=_studies_body(
            studies=[
                {
                    "kind": "squeeze_momentum",
                    "bb_length": 10,
                    "bb_multiple": 1.8,
                    "kc_length": 12,
                    "kc_multiple": 2.2,
                    "use_true_range": False,
                }
            ]
        ),
    )

    assert response.status_code == 200
    [dataset] = response.json()["datasets"]
    assert dataset["kind"] == "squeeze_momentum"
    assert dataset["version"] == "squeeze-momentum-v1"
    assert dataset["key"] == "squeeze_momentum:10:1.800000:12:2.200000:0"
    expected = squeeze_momentum(
        frame["high"],
        frame["low"],
        frame["close"],
        bb_length=10,
        bb_mult=1.8,
        kc_length=12,
        kc_mult=2.2,
        use_true_range=False,
    )
    times = frame["time"].to_numpy(dtype=np.int64)
    finite = [
        index
        for index, value in enumerate(expected.momentum)
        if np.isfinite(value)
    ]
    assert [point["time"] for point in dataset["points"]] == [
        int(times[index]) for index in finite
    ]
    assert [point["momentum"] for point in dataset["points"]] == [
        float(expected.momentum[index]) for index in finite
    ]
    assert [point["state"] for point in dataset["points"]] == [
        int(expected.state[index]) for index in finite
    ]
    assert {point["state"] for point in dataset["points"]} <= {-1, 0, 1}


def test_studies_endpoint_squeeze_momentum_uses_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = _trend_channel_frame()
    monkeypatch.setattr(quotes, "load_ohlcv", _stub_channel_fetch)

    response = TestClient(api_module.app).post(
        "/api/studies",
        json=_studies_body(studies=[{"kind": "squeeze_momentum"}]),
    )

    assert response.status_code == 200
    [dataset] = response.json()["datasets"]
    assert dataset["key"] == "squeeze_momentum:20:1.500000:20:1.500000:1"
    assert len(dataset["points"]) == len(frame) - 38


@pytest.mark.parametrize(
    "overrides",
    [
        {"bb_length": 1},
        {"kc_length": 1},
        {"bb_multiple": 0.0},
        {"kc_multiple": -1.0},
    ],
)
def test_studies_endpoint_rejects_invalid_squeeze_params(
    overrides: Mapping[str, object],
) -> None:
    response = TestClient(api_module.app).post(
        "/api/studies",
        json=_studies_body(
            studies=[{"kind": "squeeze_momentum", **overrides}]
        ),
    )

    assert response.status_code == 422
