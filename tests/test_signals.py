"""L2 信号层测试：入场事件（门禁）与状态机实际入场必须可区分。

`long_entry_event` 是"突破根 + EMA200 门禁"的独立事件，不含持仓过滤；
`long_entry` 是状态机真正开仓的那一根。两者分开，评估层才能回答
"这个形态是因为门禁没过而没做，还是因为已经有仓位"。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from chart_pattern_recognition.alpha_trend_indicator_v2 import alpha_trend_indicator


def _triangle_frame(n: int = 400) -> pd.DataFrame:
    """三角波行情：稳定产生多段趋势与多次突破。"""
    i = np.arange(n, dtype=np.float64)
    phase = np.mod(i, 17.0)
    close = 100.0 + np.where(phase <= 8.5, phase * 3.0, (17.0 - phase) * 3.0)
    return pd.DataFrame(
        {
            "datetime": pd.date_range("2026-01-01", periods=n, freq="h"),
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


def _uptrend_frame(n: int = 600) -> pd.DataFrame:
    """上行趋势叠加震荡：产生多次均线上方的看涨突破（多头开仓样本）。"""
    i = np.arange(n, dtype=np.float64)
    close = 100.0 + 0.08 * i + 6.0 * np.sin(i / 9.0)
    return pd.DataFrame(
        {
            "datetime": pd.date_range("2026-01-01", periods=n, freq="h"),
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


def test_entry_event_columns_are_exposed() -> None:
    result = alpha_trend_indicator(_triangle_frame())

    assert "long_entry_event" in result.columns
    assert "short_entry_event" in result.columns


def test_gate_failure_blocks_event_even_on_a_real_breakout() -> None:
    result = alpha_trend_indicator(_triangle_frame())

    below_ema = (
        result["is_breakout"]
        & (result["trend"] > 0)
        & result["ema200"].notna()
        & (result["close"] < result["ema200"])
    )

    assert int(below_ema.sum()) > 0, "样本里必须真的存在均线下方的看涨突破"
    assert not bool(result.loc[below_ema, "long_entry_event"].any()), (
        "价格在 ema200 下方的看涨突破，门禁必须拦截"
    )


def test_entries_are_a_subset_of_events() -> None:
    long_entry_total = 0
    short_entry_total = 0

    for frame in (_uptrend_frame(), _triangle_frame()):
        result = alpha_trend_indicator(frame)

        long_entry = result["long_entry"].to_numpy(dtype=np.bool_)
        short_entry = result["short_entry"].to_numpy(dtype=np.bool_)
        long_event = result["long_entry_event"].to_numpy(dtype=np.bool_)
        short_event = result["short_entry_event"].to_numpy(dtype=np.bool_)

        assert np.all(long_event[long_entry]), "多头开仓必须同时是门禁事件"
        assert np.all(short_event[short_entry]), "空头开仓必须同时是门禁事件"

        long_entry_total += int(long_entry.sum())
        short_entry_total += int(short_entry.sum())

    assert long_entry_total > 0, "样本里应有真实多头开仓，否则断言无意义"
    assert short_entry_total > 0, "样本里应有真实空头开仓，否则断言无意义"
