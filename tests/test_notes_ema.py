"""交易心得 C99 / C56 EMA200 规则（evaluation/notes_ema.py）单元测试。"""

from __future__ import annotations

import math
from datetime import UTC, datetime

import pandas as pd

from chart_pattern_recognition.evaluation.notes_ema import (
    break_arm_outcome,
    break_basket,
    break_series,
    cross_exit_index,
    daily_ema_series,
    ema_spec_hash,
)

_T0 = int(datetime(2026, 1, 15, 0, 0, tzinfo=UTC).timestamp())
_DAY = 86_400


# ------------------------------------------------------------------ 5m 穿越


def test_cross_exit_index_long_and_short() -> None:
    emas = [100.0] * 4
    assert cross_exit_index([100.0, 105.0, 95.0, 94.0], emas, 1) == 2
    assert cross_exit_index([95.0, 94.0, 93.0], [100.0] * 3, 1) is None

    assert cross_exit_index([100.0, 95.0, 105.0, 106.0], emas, -1) == 2
    assert cross_exit_index([105.0, 106.0, 107.0], [100.0] * 3, -1) is None


def test_cross_exit_index_requires_previous_bar_other_side() -> None:
    # 第 1 根已经在均线下方，第 2 根继续在下方：不是“穿越事件”
    closes = [95.0, 94.0, 93.0]
    emas = [100.0, 100.0, 100.0]
    assert cross_exit_index(closes, emas, 1) is None


def test_break_arm_outcome_long_triggered_vs_baseline() -> None:
    closes = [100.0, 105.0, 95.0, 106.0]
    emas = [100.0, 100.0, 100.0, 100.0]
    opens = [100.0, 102.0, 105.0, 95.0]
    outcome = break_arm_outcome(opens, closes, emas, 1)
    assert outcome.triggered is True
    assert outcome.exit_index == 2
    assert math.isclose(outcome.treat_net, (95.0 / 100.0 - 1.0) - 0.0014)
    assert math.isclose(outcome.baseline_net, (106.0 / 100.0 - 1.0) - 0.0014)
    assert math.isclose(outcome.diff, outcome.treat_net - outcome.baseline_net)


def test_break_arm_outcome_no_trigger_equals_baseline() -> None:
    closes = [100.0, 105.0, 106.0]
    emas = [100.0, 100.0, 100.0]
    opens = [100.0, 101.0, 105.0]
    outcome = break_arm_outcome(opens, closes, emas, 1)
    assert outcome.triggered is False
    assert outcome.exit_index == 2
    assert math.isclose(outcome.treat_net, outcome.baseline_net)
    assert math.isclose(outcome.diff, 0.0)


def test_break_arm_outcome_short_triggered() -> None:
    closes = [100.0, 95.0, 105.0, 100.0]
    emas = [100.0, 100.0, 100.0, 100.0]
    opens = [100.0, 100.0, 100.0, 105.0]
    outcome = break_arm_outcome(opens, closes, emas, -1)
    assert outcome.triggered is True
    assert outcome.exit_index == 2
    # 做空：100→105 亏 5%，再扣成本
    assert math.isclose(outcome.treat_net, -(105.0 / 100.0 - 1.0) - 0.0014)
    assert math.isclose(outcome.baseline_net, -(100.0 / 100.0 - 1.0) - 0.0014)


# ------------------------------------------------------------------ 5m 日序列


def _full_day_bars(day_start: int) -> dict[int, tuple[float, float, float, float]]:
    return {
        day_start + idx * 300: (100.0, 100.0, 100.0, 100.0) for idx in range(288)
    }


def _full_day_emas(day_start: int, value: float = 100.0) -> dict[int, float]:
    return {day_start + idx * 300: value for idx in range(288)}


def test_break_series_skips_missing_bar_and_nan_ema() -> None:
    bars = _full_day_bars(_T0)
    emas = _full_day_emas(_T0)
    del bars[_T0 + 600]
    assert break_series(bars, emas, [_T0], 1) == []

    bars = _full_day_bars(_T0)
    emas = _full_day_emas(_T0)
    emas[_T0 + 900] = float("nan")
    assert break_series(bars, emas, [_T0], 1) == []


def test_break_series_triggers_and_records() -> None:
    bars = _full_day_bars(_T0)
    emas = _full_day_emas(_T0)
    # 00:00 open=100；00:05 close=105（上方）；00:10 close=95（下穿 EMA=100）
    bars[_T0] = (100.0, 100.0, 100.0, 100.0)
    bars[_T0 + 300] = (100.0, 105.0, 100.0, 105.0)
    bars[_T0 + 600] = (105.0, 105.0, 95.0, 95.0)
    obs = break_series(bars, emas, [_T0], 1)
    assert len(obs) == 1
    assert obs[0].triggered is True
    assert obs[0].exit_index == 2
    assert math.isclose(obs[0].treat_net, -0.05 - 0.0014)


def test_break_basket_requires_all_four_legs() -> None:
    from chart_pattern_recognition.evaluation.notes_ema import BreakObs

    legs = {
        "BTCUSDT": [BreakObs(_T0, "BTCUSDT", 0.01, 0.0, 0.01, True, 2)],
        "ETHUSDT": [BreakObs(_T0, "ETHUSDT", 0.03, 0.0, 0.03, False, 287)],
        "SOLUSDT": [BreakObs(_T0, "SOLUSDT", 0.05, 0.0, 0.05, True, 3)],
    }
    assert break_basket(legs) == []
    legs["DOGEUSDT"] = [BreakObs(_T0, "DOGEUSDT", -0.01, 0.0, -0.01, False, 287)]
    basket = break_basket(legs)
    assert len(basket) == 1
    assert math.isclose(basket[0].treat_net, (0.01 + 0.03 + 0.05 - 0.01) / 4)
    assert basket[0].triggered is True


# ------------------------------------------------------------------ 日线双 EMA


def _daily_frame(rows: list[tuple[int, float, float, float]]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": [r[0] for r in rows],
            "open": [r[1] for r in rows],
            "close": [r[2] for r in rows],
            "ema": [r[3] for r in rows],
        }
    )


def _four_hour_frame(rows: list[tuple[int, float, float]]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": [r[0] for r in rows],
            "close": [r[1] for r in rows],
            "ema": [r[2] for r in rows],
        }
    )


def test_daily_ema_series_uses_previous_closed_bars_only() -> None:
    daily = _daily_frame(
        [
            (_T0 - _DAY, 100.0, 110.0, 100.0),  # 前日收盘 110 > ema 100
            (_T0, 110.0, 121.0, 105.0),  # 交易日：open 110 → close 121
        ]
    )
    # 最近已收盘 4h：time <= D-4h；time == D 的那根未来 bar 必须被忽略
    four_h = _four_hour_frame(
        [
            (_T0 - 2 * 14400, 100.0, 100.0),
            (_T0 - 14400, 108.0, 100.0),  # 前日 20:00，收盘 108 > ema 100
            (_T0, 90.0, 100.0),  # 当日 00:00 开始，未收盘，不可用
        ]
    )
    series = daily_ema_series(
        {"BTCUSDT": daily},
        {"BTCUSDT": four_h},
        window_start=_T0,
        window_end=_T0 + _DAY,
    )
    obs = series["BTCUSDT"]
    assert len(obs) == 1
    assert obs[0].direction == 1
    assert math.isclose(obs[0].gross, 0.10)
    assert math.isclose(obs[0].net, 0.10 - 0.0014)


def test_daily_ema_series_skips_disagreement_and_nan() -> None:
    daily = _daily_frame(
        [
            (_T0 - _DAY, 100.0, 110.0, 100.0),
            (_T0, 110.0, 121.0, 105.0),
            (_T0 + _DAY, 121.0, 115.0, 105.0),
        ]
    )
    four_h = _four_hour_frame(
        [
            (_T0 - 14400, 90.0, 100.0),  # close < ema，与日线分歧 → 跳过
        ]
    )
    series = daily_ema_series(
        {"BTCUSDT": daily},
        {"BTCUSDT": four_h},
        window_start=_T0,
        window_end=_T0 + 2 * _DAY,
    )
    assert series["BTCUSDT"] == []


def test_ema_spec_hashes_stable() -> None:
    assert ema_spec_hash("daily_ema200_dual") == "4612da5898a1c27a"
    assert ema_spec_hash("ema200_break_long") == "a3e5681801a7ef81"
    assert ema_spec_hash("ema200_break_short") == "d1ca7e379d51d933"
