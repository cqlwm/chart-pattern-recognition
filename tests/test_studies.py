"""study 组装层测试：独立参数、去重、骨架与最近 N 条通道线。"""

from __future__ import annotations

from collections.abc import Sequence
from math import isfinite

import numpy as np
import pandas as pd
import pytest
from numpy.typing import ArrayLike

from chart_pattern_recognition.analysis.chanlun import (
    CHANLUN_VERSION,
    chanlun_analysis,
)
from chart_pattern_recognition.analysis.labels import PivotLabel
from chart_pattern_recognition.analysis.leg_chips import (
    LEG_CHIP_VERSION,
    build_leg_chips,
)
from chart_pattern_recognition.analysis.structure_health import Grade
from chart_pattern_recognition.analysis.trend_channel import (
    TREND_CHANNEL_VERSION,
    TrendChannel,
    build_trend_channel,
    latest_channel_lines,
)
from chart_pattern_recognition.core.alpha_trend_indicator import alpha_trend_indicator
from chart_pattern_recognition.core.squeeze_momentum import (
    SqueezeState,
    squeeze_momentum,
)
from chart_pattern_recognition.core.zigzag import (
    ZigzagPivot,
    ZigzagResult,
    zigzag_indicator,
)
from chart_pattern_recognition.server import studies as studies_module
from chart_pattern_recognition.server.studies import (
    ALPHA_TREND_STUDY_VERSION,
    CHANLUN_STUDY_VERSION,
    DAILY_OHLC_STUDY_VERSION,
    SQUEEZE_MOMENTUM_STUDY_VERSION,
    STUDY_MAX_CHANNEL_LINES,
    ZIGZAG_STUDY_VERSION,
    AlphaTrendStudy,
    ChanlunStudy,
    DailyOhlcStudy,
    SqueezeMomentumStudy,
    SqueezeSpec,
    StructureHealthStudy,
    StudyKind,
    StudySpec,
    TrendChannelStudy,
    ZigzagStudy,
    build_study_datasets,
)


def _frame(n: int = 300) -> pd.DataFrame:
    """与 test_server 的通道夹具一致：确定性随机游走，含多段趋势与破线。"""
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


def _spec(
    kind: StudyKind,
    period: int = 8,
    atr_multiple: float = 1.0,
) -> StudySpec:
    return StudySpec(kind=kind, period=period, atr_multiple=atr_multiple)


def _alpha_samples(
    df: pd.DataFrame, *, period: int, atr_multiple: float
) -> list[tuple[int, float]]:
    frame = alpha_trend_indicator(
        df, atr_multiple=atr_multiple, period=period
    )
    values = frame["alpha_value"].to_numpy(dtype=np.float64)
    return [
        (index, float(value))
        for index, value in enumerate(values)
        if isfinite(value)
    ]


def test_study_keys_are_stable_and_param_sensitive() -> None:
    assert _spec(StudyKind.ALPHA_TREND).key == "alpha_trend:8:1.000000"
    assert _spec(StudyKind.ZIGZAG, 5, 1.05).key == "zigzag:5:1.050000"
    assert _spec(StudyKind.CHANLUN).key == "chanlun:8:1.000000"
    assert _spec(StudyKind.TREND_CHANNEL, 8, 2.0).key != _spec(
        StudyKind.TREND_CHANNEL, 8, 1.0
    ).key


def test_alpha_study_matches_indicator_with_custom_params() -> None:
    df = _frame()
    [built] = build_study_datasets(
        df, [_spec(StudyKind.ALPHA_TREND, 5, 2.0)]
    )

    dataset = built.dataset
    assert isinstance(dataset, AlphaTrendStudy)
    assert dataset.version == ALPHA_TREND_STUDY_VERSION
    assert [(sample.index, sample.value) for sample in dataset.samples] == (
        _alpha_samples(df, period=5, atr_multiple=2.0)
    )


def test_chanlun_study_matches_pipeline() -> None:
    df = _frame(1500)

    [built] = build_study_datasets(df, [_spec(StudyKind.CHANLUN)])

    dataset = built.dataset
    assert isinstance(dataset, ChanlunStudy)
    assert dataset.version == CHANLUN_STUDY_VERSION == CHANLUN_VERSION
    expected = chanlun_analysis(df)
    assert dataset.bis == expected.bis
    assert dataset.segments == expected.segments
    assert dataset.zhongshus == expected.zhongshus
    assert dataset.trends == expected.trends
    assert dataset.divergences == expected.divergences
    assert dataset.signals == expected.signals
    assert dataset.bis, "夹具必须产生笔"
    assert dataset.segments, "夹具必须产生线段"
    assert dataset.zhongshus, "夹具必须产生中枢"


def test_chanlun_study_short_frame_is_empty() -> None:
    [built] = build_study_datasets(_frame(2), [_spec(StudyKind.CHANLUN)])

    dataset = built.dataset
    assert isinstance(dataset, ChanlunStudy)
    assert dataset.bis == ()
    assert dataset.segments == ()
    assert dataset.zhongshus == ()
    assert dataset.trends == ()
    assert dataset.divergences == ()
    assert dataset.signals == ()


def test_zigzag_study_uses_custom_params_and_labels() -> None:
    df = _frame()
    [built] = build_study_datasets(df, [_spec(StudyKind.ZIGZAG, 5, 2.0)])
    dataset = built.dataset
    assert isinstance(dataset, ZigzagStudy)
    assert dataset.version == ZIGZAG_STUDY_VERSION

    expected = zigzag_indicator(df, period=5, atr_multiple=2.0)
    assert [
        (pivot.index, pivot.price, pivot.kind, pivot.confirmed)
        for pivot in dataset.pivots
    ] == [
        (pivot.index, pivot.price, pivot.kind, pivot.confirmed)
        for pivot in expected.pivots
    ]
    assert len(dataset.pivots) >= 3, "夹具必须产生多个折点"
    assert dataset.pivots[0].label is PivotLabel.NA
    assert any(pivot.label is not PivotLabel.NA for pivot in dataset.pivots[1:])


def test_zigzag_labels_match_chart_for_default_params() -> None:
    from chart_pattern_recognition.core.instruments import Instrument, Market
    from chart_pattern_recognition.server.chart_payloads import build_chart_response

    df = _frame()
    [built] = build_study_datasets(df, [_spec(StudyKind.ZIGZAG)])
    dataset = built.dataset
    assert isinstance(dataset, ZigzagStudy)

    chart = build_chart_response(df, Instrument(Market.SPOT, "BTCUSDT"), "1h")
    index_by_time = {
        int(time): index for index, time in enumerate(df["time"])
    }
    labels = {
        index_by_time[pivot.time]: pivot.label for pivot in chart.pivots
    }
    assert {
        pivot.index: pivot.label for pivot in dataset.pivots
    } == labels


def test_channel_study_includes_skeleton_and_last_lines() -> None:
    df = _frame()
    [built] = build_study_datasets(
        df,
        [_spec(StudyKind.TREND_CHANNEL)],
        max_channel_lines=2,
    )
    dataset = built.dataset
    assert isinstance(dataset, TrendChannelStudy)
    assert dataset.version == TREND_CHANNEL_VERSION

    expected_alpha = _alpha_samples(df, period=8, atr_multiple=1.0)
    assert [(sample.index, sample.value) for sample in dataset.alpha] == (
        expected_alpha
    )

    expected = zigzag_indicator(df, period=8, atr_multiple=1.0)
    channel = build_trend_channel(
        expected.pivots,
        df["close"],
        alpha_trend=expected.df["trend"],
        settled_index=len(df) - 2,
    )
    assert dataset.lines == latest_channel_lines(channel.lines, per_role=2)
    assert dataset.breaks == channel.breaks
    assert dataset.pivots, "骨架必须带自己的 zigzag 折点"
    assert dataset.breaks, "夹具必须产生至少一次破线"
    assert dataset.leg_chip_version == LEG_CHIP_VERSION
    expected_legs = build_leg_chips(
        expected.pivots,
        df["high"],
        df["low"],
        df["close"],
        df["volume"],
    )
    assert expected_legs, "夹具必须产生带成交量的笔"
    assert len(dataset.leg_chips) == len(expected_legs)
    for actual, expected_leg in zip(dataset.leg_chips, expected_legs, strict=True):
        assert (
            actual.start_index,
            actual.end_index,
            actual.direction,
            actual.confirmed,
            actual.known_index,
        ) == (
            expected_leg.start_index,
            expected_leg.end_index,
            expected_leg.direction,
            expected_leg.confirmed,
            expected_leg.known_index,
        )
        assert actual.total_volume == pytest.approx(expected_leg.total_volume)
        assert actual.poc == pytest.approx(expected_leg.poc)
        assert actual.poc_share == pytest.approx(expected_leg.poc_share)
        assert actual.average_cost == pytest.approx(expected_leg.average_cost)
        assert len(actual.bins) == len(expected_leg.bins)
    for leg in dataset.leg_chips:
        assert leg.start_index < leg.end_index
        if leg.confirmed:
            assert leg.known_index is not None
            assert leg.known_index >= leg.end_index
        else:
            assert leg.known_index is None


def test_channel_line_limit_does_not_change_breaks() -> None:
    df = _frame()
    specs = [_spec(StudyKind.TREND_CHANNEL)]
    [narrow] = build_study_datasets(df, specs, max_channel_lines=1)
    [wide] = build_study_datasets(df, specs, max_channel_lines=10)
    narrow_dataset = narrow.dataset
    wide_dataset = wide.dataset
    assert isinstance(narrow_dataset, TrendChannelStudy)
    assert isinstance(wide_dataset, TrendChannelStudy)

    assert narrow_dataset.breaks == wide_dataset.breaks
    assert len(narrow_dataset.lines) <= 2
    assert len(wide_dataset.lines) >= len(narrow_dataset.lines)
    assert len(wide_dataset.lines) <= STUDY_MAX_CHANNEL_LINES * 2


def test_duplicate_specs_compute_zigzag_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    df = _frame()
    calls: list[tuple[int, float]] = []
    real = studies_module.zigzag_indicator

    def counted(
        frame: pd.DataFrame,
        atr_multiple: float = 1.0,
        period: int = 8,
    ) -> ZigzagResult:
        calls.append((period, atr_multiple))
        return real(frame, atr_multiple=atr_multiple, period=period)

    monkeypatch.setattr(studies_module, "zigzag_indicator", counted)
    built = build_study_datasets(
        df,
        [
            _spec(StudyKind.ALPHA_TREND, 8, 1.0),
            _spec(StudyKind.ZIGZAG, 8, 1.0),
            _spec(StudyKind.TREND_CHANNEL, 8, 1.0),
            _spec(StudyKind.ALPHA_TREND, 8, 1.0),
        ],
    )

    assert len(built) == 3, "同 key 的重复 spec 只保留一份"
    assert calls == [(8, 1.0)], "同参的不同 kind 必须共用一次 zigzag 计算"


def test_builder_uses_last_closed_bar_as_settled_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    df = _frame()
    captured: list[int] = []
    real = studies_module.build_trend_channel

    def spy(
        pivots: Sequence[ZigzagPivot],
        close: ArrayLike,
        *,
        alpha_trend: ArrayLike,
        settled_index: int,
    ) -> TrendChannel:
        captured.append(settled_index)
        return real(
            pivots,
            close,
            alpha_trend=alpha_trend,
            settled_index=settled_index,
        )

    monkeypatch.setattr(studies_module, "build_trend_channel", spy)
    build_study_datasets(df, [_spec(StudyKind.TREND_CHANNEL)])

    assert captured == [len(df) - 2]


def test_builder_rejects_short_frame() -> None:
    with pytest.raises(ValueError, match="2 根"):
        build_study_datasets(_frame().iloc[:1], [_spec(StudyKind.ZIGZAG)])


@pytest.mark.parametrize(
    "spec",
    [
        StudySpec(kind=StudyKind.ZIGZAG, period=1, atr_multiple=1.0),
        StudySpec(kind=StudyKind.ZIGZAG, period=8, atr_multiple=0.0),
        StudySpec(kind=StudyKind.ZIGZAG, period=8, atr_multiple=float("nan")),
    ],
)
def test_builder_rejects_invalid_spec(spec: StudySpec) -> None:
    with pytest.raises(ValueError):
        build_study_datasets(_frame(), [spec])


def test_builder_does_not_mutate_input_frame() -> None:
    df = _frame()
    before = df.copy(deep=True)
    build_study_datasets(
        df,
        [
            _spec(StudyKind.ALPHA_TREND, 5, 2.0),
            _spec(StudyKind.TREND_CHANNEL, 8, 1.0),
        ],
    )
    pd.testing.assert_frame_equal(df, before)


def test_structure_health_study_covers_every_bar() -> None:
    df = _frame(300)
    built = build_study_datasets(
        df, [StudySpec(kind=StudyKind.STRUCTURE_HEALTH)]
    )
    assert len(built) == 1
    dataset = built[0].dataset
    assert isinstance(dataset, StructureHealthStudy)
    assert dataset.version == "shi-v1"
    assert [point.index for point in dataset.points] == list(range(len(df)))


def test_structure_health_study_reports_known_grades() -> None:
    df = _frame(300)
    built = build_study_datasets(
        df, [StudySpec(kind=StudyKind.STRUCTURE_HEALTH)]
    )
    dataset = built[0].dataset
    assert isinstance(dataset, StructureHealthStudy)
    grades = {point.grade for point in dataset.points}
    assert Grade.PENDING in grades, "开头两根没有成对的已确认折点"
    assert Grade.INVALID in grades, "小额笔应被判无效"
    assert any(point.ratio is not None for point in dataset.points)


def test_structure_health_key_is_stable() -> None:
    spec = StudySpec(kind=StudyKind.STRUCTURE_HEALTH)
    assert spec.key == "structure_health:8:1.000000"


_DAY = 86_400
_DAY_START = 1_699_920_000  # UTC 00:00


def _daily_intraday_frame() -> pd.DataFrame:
    """D1 全天 + D2 前 6 小时的小时线，用于校验日线价位的窗口裁剪。"""
    times = np.concatenate(
        [
            _DAY_START + _DAY + np.arange(24, dtype=np.int64) * 3600,
            _DAY_START + 2 * _DAY + np.arange(6, dtype=np.int64) * 3600,
        ]
    )
    close = np.full(len(times), 100.0)
    return pd.DataFrame(
        {
            "time": times,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(len(times), 10.0),
        }
    )


def _daily_frame() -> pd.DataFrame:
    """D0–D3 四根日线；只有 D1、D2 与 _daily_intraday_frame 的窗口相交。"""
    return pd.DataFrame(
        {
            "time": _DAY_START + np.arange(4, dtype=np.int64) * _DAY,
            "open": np.array([90.0, 100.0, 110.0, 120.0]),
            "high": np.array([95.0, 112.0, 115.0, 125.0]),
            "low": np.array([85.0, 98.0, 104.0, 118.0]),
            "close": np.array([92.0, 108.0, 105.0, 122.0]),
            "volume": np.array([1.0, 2.0, 3.0, 4.0]),
        }
    )


def test_daily_ohlc_study_returns_utc_days_overlapping_window() -> None:
    [built] = build_study_datasets(
        _daily_intraday_frame(),
        [_spec(StudyKind.DAILY_OHLC)],
        daily_frame=_daily_frame().iloc[[3, 2, 1, 0]],
    )

    dataset = built.dataset
    assert isinstance(dataset, DailyOhlcStudy)
    assert dataset.version == DAILY_OHLC_STUDY_VERSION
    assert built.key == "daily_ohlc:8:1.000000"
    assert [
        (bar.time, bar.open, bar.high, bar.low, bar.close)
        for bar in dataset.bars
    ] == [
        (_DAY_START + _DAY, 100.0, 112.0, 98.0, 108.0),
        (_DAY_START + 2 * _DAY, 110.0, 115.0, 104.0, 105.0),
    ]


def test_daily_ohlc_study_without_daily_frame_is_empty() -> None:
    [built] = build_study_datasets(
        _daily_intraday_frame(),
        [_spec(StudyKind.DAILY_OHLC)],
    )

    dataset = built.dataset
    assert isinstance(dataset, DailyOhlcStudy)
    assert dataset.bars == ()


def test_daily_ohlc_study_does_not_compute_zigzag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: object, **kwargs: object) -> ZigzagResult:
        raise AssertionError("daily_ohlc 不应触发 zigzag 计算")

    monkeypatch.setattr(studies_module, "zigzag_indicator", fail)

    [built] = build_study_datasets(
        _daily_intraday_frame(),
        [_spec(StudyKind.DAILY_OHLC)],
        daily_frame=_daily_frame(),
    )

    assert isinstance(built.dataset, DailyOhlcStudy)
    assert len(built.dataset.bars) == 2


# ---------------------------------------------------------------------------
# squeeze_momentum study
# ---------------------------------------------------------------------------


def test_squeeze_study_key_is_stable_and_param_sensitive() -> None:
    default = StudySpec(kind=StudyKind.SQUEEZE_MOMENTUM)
    assert default.key == "squeeze_momentum:20:1.500000:20:1.500000:1"
    assert (
        StudySpec(
            kind=StudyKind.SQUEEZE_MOMENTUM,
            squeeze=SqueezeSpec(bb_length=14),
        ).key
        != default.key
    )
    assert (
        StudySpec(
            kind=StudyKind.SQUEEZE_MOMENTUM,
            squeeze=SqueezeSpec(bb_multiple=2.0),
        ).key
        == "squeeze_momentum:20:2.000000:20:1.500000:1"
    )
    assert (
        StudySpec(
            kind=StudyKind.SQUEEZE_MOMENTUM,
            squeeze=SqueezeSpec(use_true_range=False),
        ).key
        == "squeeze_momentum:20:1.500000:20:1.500000:0"
    )


def test_squeeze_study_matches_indicator_with_custom_params() -> None:
    df = _frame()
    squeeze = SqueezeSpec(
        bb_length=10,
        bb_multiple=1.8,
        kc_length=12,
        kc_multiple=2.2,
        use_true_range=False,
    )
    [built] = build_study_datasets(
        df,
        [StudySpec(kind=StudyKind.SQUEEZE_MOMENTUM, squeeze=squeeze)],
    )

    dataset = built.dataset
    assert isinstance(dataset, SqueezeMomentumStudy)
    assert dataset.version == SQUEEZE_MOMENTUM_STUDY_VERSION
    expected = squeeze_momentum(
        df["high"],
        df["low"],
        df["close"],
        bb_length=10,
        bb_mult=1.8,
        kc_length=12,
        kc_mult=2.2,
        use_true_range=False,
    )
    finite = [
        index
        for index, value in enumerate(expected.momentum)
        if isfinite(float(value))
    ]
    assert [sample.index for sample in dataset.samples] == finite
    assert [sample.momentum for sample in dataset.samples] == [
        float(expected.momentum[index]) for index in finite
    ]
    assert [sample.state for sample in dataset.samples] == [
        SqueezeState(int(expected.state[index])) for index in finite
    ]


def test_squeeze_study_uses_default_params() -> None:
    df = _frame()
    [built] = build_study_datasets(
        df,
        [StudySpec(kind=StudyKind.SQUEEZE_MOMENTUM)],
    )

    dataset = built.dataset
    assert isinstance(dataset, SqueezeMomentumStudy)
    assert built.key == "squeeze_momentum:20:1.500000:20:1.500000:1"
    assert len(dataset.samples) == len(df) - (2 * 20 - 2)
    assert dataset.samples[0].index == 38


def test_squeeze_study_does_not_compute_zigzag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: object, **kwargs: object) -> ZigzagResult:
        raise AssertionError("squeeze_momentum 不应触发 zigzag 计算")

    monkeypatch.setattr(studies_module, "zigzag_indicator", fail)

    [built] = build_study_datasets(
        _frame(),
        [_spec(StudyKind.SQUEEZE_MOMENTUM)],
    )

    assert isinstance(built.dataset, SqueezeMomentumStudy)
    assert len(built.dataset.samples) == 262


@pytest.mark.parametrize(
    "squeeze",
    [
        SqueezeSpec(bb_length=1),
        SqueezeSpec(kc_length=1),
        SqueezeSpec(bb_multiple=0.0),
        SqueezeSpec(kc_multiple=-1.0),
        SqueezeSpec(bb_multiple=float("nan")),
        SqueezeSpec(kc_multiple=float("inf")),
    ],
)
def test_builder_rejects_invalid_squeeze_params(squeeze: SqueezeSpec) -> None:
    with pytest.raises(ValueError):
        build_study_datasets(
            _frame(),
            [StudySpec(kind=StudyKind.SQUEEZE_MOMENTUM, squeeze=squeeze)],
        )
