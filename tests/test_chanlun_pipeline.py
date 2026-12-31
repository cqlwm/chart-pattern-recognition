"""缠论流水线集成测试：合成行情 → 笔/线段/中枢/走势/背驰/信号。"""

from __future__ import annotations

from itertools import pairwise

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.chanlun import (
    CHANLUN_VERSION,
    BiDirection,
    chanlun_analysis,
    chanlun_from_zigzag,
)
from chart_pattern_recognition.core.zigzag import zigzag_indicator


def _bars(seed: int = 42, legs: int = 40) -> pd.DataFrame:
    """构造带变化高低点的随机折线，保证 AlphaTrend 产生足够多的腿。"""
    rng = np.random.default_rng(seed)
    pivots = [100.0]
    for index in range(legs):
        amplitude = rng.uniform(8.0, 25.0) * (1 if index % 2 == 0 else -1)
        pivots.append(pivots[-1] + amplitude)

    prices: list[float] = []
    for start, end in pairwise(pivots):
        count = int(rng.integers(4, 16))
        prices.extend(np.linspace(start, end, count, endpoint=False))
    prices.append(pivots[-1])

    close = np.asarray(prices, dtype=np.float64)
    return pd.DataFrame(
        {
            "datetime": pd.date_range(
                "2026-01-01", periods=len(close), freq="h"
            ),
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(len(close), 1000.0),
        }
    )


def test_pipeline_outputs_consistent_structures() -> None:
    result = chanlun_analysis(_bars(seed=13))

    assert result.version == CHANLUN_VERSION
    assert result.bis
    assert result.segments
    assert result.zhongshus
    assert result.trends

    for bi in result.bis:
        assert bi.start_index < bi.end_index
        if bi.confirmed:
            assert bi.known_index is not None
            assert bi.known_index >= bi.end_index

    for segment in result.segments:
        assert segment.confirmed is True
        assert segment.known_index is not None
        assert segment.bi_count >= 3
        assert segment.bi_count % 2 == 1
        assert segment.bi_end - segment.bi_start + 1 == segment.bi_count

    for zhongshu in result.zhongshus:
        assert zhongshu.confirmed is True
        assert zhongshu.segment_count >= 3
        assert zhongshu.gg >= zhongshu.zg > zhongshu.zd >= zhongshu.dd
        assert zhongshu.known_index is not None

    for trend in result.trends:
        assert trend.zhongshu_count >= 1
        assert trend.known_index is not None

    for divergence in result.divergences:
        assert divergence.area_c < divergence.area_a
        assert divergence.ratio == pytest.approx(
            divergence.area_c / divergence.area_a
        )

    for signal in result.signals:
        assert signal.confirmed is True
        assert signal.known_index is not None


def test_pipeline_is_idempotent() -> None:
    df = _bars()

    assert chanlun_analysis(df) == chanlun_analysis(df)


def test_up_segment_end_uses_merged_feature_element_high() -> None:
    """合并特征元素的极值可能不在 first_bi，线段终点必须取元素内实际高点。"""
    result = chanlun_analysis(_bars())

    up = next(
        segment
        for segment in result.segments
        if segment.direction is BiDirection.UP
    )
    span = result.bis[up.bi_start : up.bi_end + 1]
    highest = max(max(bi.start_price, bi.end_price) for bi in span)
    assert up.end_price == pytest.approx(highest)


def test_confirmed_structures_do_not_repaint_when_future_bars_are_added() -> None:
    df = _bars(seed=13)
    first = chanlun_analysis(df.iloc[:380])
    second = chanlun_analysis(df)

    second_bis = {
        (bi.start_index, bi.end_index): bi for bi in second.bis
    }
    for bi in first.bis:
        if bi.confirmed:
            assert second_bis[(bi.start_index, bi.end_index)] == bi

    # 终点结构不重绘；known_index 允许因反向段确认而推迟。
    assert len(second.segments) >= len(first.segments)
    for old, new in zip(first.segments, second.segments):
        assert (
            old.bi_start,
            old.bi_end,
            old.direction,
            old.start_price,
            old.end_price,
            old.bi_count,
        ) == (
            new.bi_start,
            new.bi_end,
            new.direction,
            new.start_price,
            new.end_price,
            new.bi_count,
        )
        assert old.known_index is not None
        assert new.known_index is not None
        assert new.known_index >= old.known_index

    second_zhongshus = {
        zhongshu.segment_start: zhongshu for zhongshu in second.zhongshus
    }
    for zhongshu in first.zhongshus:
        extended = second_zhongshus[zhongshu.segment_start]
        assert extended.start_index == zhongshu.start_index
        assert extended.zg == zhongshu.zg
        assert extended.zd == zhongshu.zd
        assert extended.end_index >= zhongshu.end_index
        assert extended.gg >= zhongshu.gg
        assert extended.dd <= zhongshu.dd

    assert set(first.divergences) <= set(second.divergences)
    assert set(first.signals) <= set(second.signals)


def test_pipeline_rejects_mismatched_dataframe_length() -> None:
    df = _bars()
    zigzag = zigzag_indicator(df)

    with pytest.raises(ValueError, match="长度"):
        chanlun_from_zigzag(zigzag, df.iloc[:-1])
