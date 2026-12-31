"""L4.0 评估底座测试：结构段 → 三重屏障。

口径见 `.memory/04-evaluation.md`：
- 一个已确认段 = 一行样本，样本天然非重叠
- 入场用 `confirm_index` 收盘价，绝不用 `pivot.price`
- 风险单位 = 入场 ATR，屏障按 ATR 倍数设置
- 同一根同时触及止盈与止损时，按止损成交（保守）
- 不依赖任何策略状态机
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.research.episodes import (
    DEFAULT_EPISODE_CONFIG,
    EpisodeConfig,
    Outcome,
    build_episode,
    build_episodes,
)


def _frame(
    close: list[float],
    *,
    high: list[float] | None = None,
    low: list[float] | None = None,
) -> pd.DataFrame:
    c = np.asarray(close, dtype=np.float64)
    h = c + 0.5 if high is None else np.asarray(high, dtype=np.float64)
    lower = c - 0.5 if low is None else np.asarray(low, dtype=np.float64)
    return pd.DataFrame({"close": c, "high": h, "low": lower})


def _pivots(
    *,
    low_confirm: int | None = 3,
    high_confirm: int | None = 7,
    last_confirm: int | None = None,
) -> list[ZigzagPivot]:
    return [
        ZigzagPivot(
            index=1,
            datetime=None,
            price=9.0,
            kind=PivotKind.LOW,
            confirmed=low_confirm is not None,
            confirm_index=low_confirm,
        ),
        ZigzagPivot(
            index=5,
            datetime=None,
            price=15.0,
            kind=PivotKind.HIGH,
            confirmed=high_confirm is not None,
            confirm_index=high_confirm,
        ),
        ZigzagPivot(
            index=8,
            datetime=None,
            price=10.0,
            kind=PivotKind.LOW,
            confirmed=last_confirm is not None,
            confirm_index=last_confirm,
        ),
    ]


_CLOSE = [10.0, 9.0, 11.0, 12.0, 13.0, 15.0, 14.0, 13.0, 10.0, 11.0]
_ATR = np.ones(10, dtype=np.float64)


def _build(
    frame: pd.DataFrame,
    pivots: list[ZigzagPivot],
    *,
    config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
    ema: np.ndarray | None = None,
):
    return build_episodes(
        df=frame,
        pivots=pivots,
        atr=_ATR,
        symbol="BTCUSDT",
        interval="1h",
        config=config,
        ema=ema,
    )


# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------


def test_entry_uses_confirm_close_not_pivot_price() -> None:
    episode = _build(_frame(_CLOSE), _pivots())[0]

    assert episode.confirm_index == 3
    assert episode.direction == 1, "低点被确认 → 向上突破 → 做多"
    assert episode.entry_price == 12.0
    assert episode.entry_price != 9.0, "不得用 pivot.price，那是过去的极值"
    assert episode.atr_at_entry == 1.0
    assert episode.segment_bars == 4
    assert episode.tp_price == pytest.approx(14.0)
    assert episode.sl_price == pytest.approx(11.0)


def test_target_is_hit_before_stop() -> None:
    episode = _build(_frame(_CLOSE), _pivots())[0]

    assert episode.outcome is Outcome.TARGET
    assert episode.exit_index == 5
    assert episode.exit_price == pytest.approx(14.0), "按屏障价成交"
    assert episode.r_gross == pytest.approx(2.0)


def test_stop_is_hit_when_price_breaks_risk_unit() -> None:
    close = [10.0, 9.0, 11.0, 12.0, 11.0, 10.0, 9.0, 10.0, 10.0, 11.0]

    episode = _build(_frame(close), _pivots())[0]

    assert episode.outcome is Outcome.STOP
    assert episode.exit_index == 4
    assert episode.exit_price == pytest.approx(11.0)
    assert episode.r_gross == pytest.approx(-1.0)


def test_both_barriers_in_one_bar_are_resolved_as_stop() -> None:
    high = [10.5, 9.5, 11.5, 12.5, 15.0, 15.5, 14.5, 13.5, 10.5, 11.5]
    low = [9.5, 8.5, 10.5, 11.5, 10.5, 14.5, 13.5, 12.5, 9.5, 10.5]

    episode = _build(_frame(_CLOSE, high=high, low=low), _pivots())[0]

    assert episode.exit_index == 4, "同根双触发必须按止损处理"
    assert episode.outcome is Outcome.STOP


def test_timeout_exits_at_segment_end_close() -> None:
    close = [10.0, 9.0, 11.0, 12.0, 12.2, 12.5, 12.3, 12.6, 10.0, 11.0]

    episode = _build(_frame(close), _pivots())[0]

    assert episode.outcome is Outcome.TIMEOUT
    assert episode.exit_index == 7
    assert episode.exit_price == pytest.approx(12.6)
    assert episode.r_gross == pytest.approx(0.6)


def test_r_net_subtracts_round_trip_costs() -> None:
    episode = _build(_frame(_CLOSE), _pivots())[0]

    fee = DEFAULT_EPISODE_CONFIG.fee
    slippage = DEFAULT_EPISODE_CONFIG.slippage
    expected_cost = 12.0 * (2 * fee + 2 * slippage) / 1.0

    assert episode.r_net == pytest.approx(2.0 - expected_cost)
    assert episode.r_net is not None and episode.r_gross is not None
    assert episode.r_net < episode.r_gross


def test_higher_fee_lowers_net_r() -> None:
    frame = _frame(_CLOSE)

    base = _build(frame, _pivots())[0]
    costly = _build(
        frame, _pivots(), config=EpisodeConfig(fee=0.01, slippage=0.0)
    )[0]

    assert base.r_net is not None and costly.r_net is not None
    assert costly.r_net < base.r_net


def test_mfe_and_mae_cover_entry_to_exit() -> None:
    episode = _build(_frame(_CLOSE), _pivots())[0]

    # 区间 [3, 5]：high = 12.5,13.5,15.5；low = 11.5,12.5,14.5
    assert episode.mfe_atr == pytest.approx(3.5)
    assert episode.mae_atr == pytest.approx(0.5)


def test_short_direction_mirrors_long() -> None:
    episode = _build(_frame(_CLOSE), _pivots(last_confirm=9))[1]

    assert episode.direction == -1
    assert episode.entry_price == 13.0
    assert episode.tp_price == pytest.approx(11.0), "做空止盈在下方"
    assert episode.sl_price == pytest.approx(14.0), "做空止损在上方"
    assert episode.outcome is Outcome.TARGET
    assert episode.r_gross == pytest.approx(2.0)


def test_build_episode_accepts_explicit_direction() -> None:
    frame = _frame(_CLOSE)
    pivot = _pivots()[0]

    long_episode = build_episode(
        frame,
        pivot=pivot,
        confirm_index=3,
        boundary=7,
        direction=1,
        atr=_ATR,
        symbol="BTCUSDT",
        interval="1h",
    )
    short_episode = build_episode(
        frame,
        pivot=pivot,
        confirm_index=3,
        boundary=7,
        direction=-1,
        atr=_ATR,
        symbol="BTCUSDT",
        interval="1h",
    )

    assert long_episode.direction == 1
    assert long_episode.tp_price == pytest.approx(14.0)
    assert long_episode.sl_price == pytest.approx(11.0)
    assert short_episode.direction == -1
    assert short_episode.tp_price == pytest.approx(10.0)
    assert short_episode.sl_price == pytest.approx(13.0)
    assert short_episode.outcome is Outcome.STOP
    assert short_episode.r_gross == pytest.approx(-1.0)


def test_build_episode_rejects_invalid_direction() -> None:
    with pytest.raises(ValueError, match="direction"):
        build_episode(
            _frame(_CLOSE),
            pivot=_pivots()[0],
            confirm_index=3,
            boundary=7,
            direction=0,
            atr=_ATR,
            symbol="BTCUSDT",
            interval="1h",
        )


def test_custom_barrier_widths_are_applied() -> None:
    episode = _build(
        _frame(_CLOSE), _pivots(), config=EpisodeConfig(tp_atr=3.0, sl_atr=0.5)
    )[0]

    assert episode.tp_price == pytest.approx(15.0)
    assert episode.sl_price == pytest.approx(11.5)


# ---------------------------------------------------------------------------
# 边界与异常
# ---------------------------------------------------------------------------


def test_last_segment_without_next_confirm_is_unresolved() -> None:
    episode = _build(_frame(_CLOSE), _pivots())[1]

    assert episode.outcome is Outcome.UNRESOLVED
    assert episode.exit_index is None
    assert episode.r_net is None
    assert episode.tp_price is None
    assert episode.label_atr is None, "未平仓段的标签未知，不得猜测"
    assert episode.segment_bars is None


def test_label_is_structural_return_at_next_confirm() -> None:
    episode = _build(_frame(_CLOSE), _pivots())[0]

    assert episode.label_atr == pytest.approx(1.0), "(13 - 12) / 1"
    assert episode.label_sign == 1


def test_no_episode_without_a_confirm_bar() -> None:
    pivots = [
        ZigzagPivot(
            index=1,
            datetime=None,
            price=9.0,
            kind=PivotKind.LOW,
            confirmed=False,
            confirm_index=None,
        )
    ]

    assert _build(_frame(_CLOSE), pivots) == []


def test_episode_ids_are_unique_and_stable() -> None:
    frame = _frame(_CLOSE)

    first = _build(frame, _pivots(last_confirm=9))
    second = _build(frame, _pivots(last_confirm=9))

    assert len({e.episode_id for e in first}) == len(first)
    assert first == second
    assert first[0].episode_id == "BTCUSDT:1h:3"


def test_segments_are_adjacent_and_non_overlapping() -> None:
    episodes = _build(_frame(_CLOSE), _pivots(last_confirm=9))

    assert episodes[0].segment_bars is not None
    assert episodes[1].confirm_index == episodes[0].confirm_index + episodes[0].segment_bars


def test_mismatched_atr_length_raises() -> None:
    with pytest.raises(ValueError, match="atr"):
        build_episodes(
            df=_frame(_CLOSE),
            pivots=_pivots(),
            atr=np.ones(5, dtype=np.float64),
            symbol="BTCUSDT",
            interval="1h",
        )


def test_mismatched_ema_length_raises() -> None:
    with pytest.raises(ValueError, match="ema"):
        build_episodes(
            df=_frame(_CLOSE),
            pivots=_pivots(),
            atr=_ATR,
            symbol="BTCUSDT",
            interval="1h",
            ema=np.ones(5, dtype=np.float64),
        )


def test_non_positive_atr_raises() -> None:
    atr = np.ones(10, dtype=np.float64)
    atr[3] = 0.0

    with pytest.raises(ValueError, match="ATR"):
        build_episodes(
            df=_frame(_CLOSE),
            pivots=_pivots(),
            atr=atr,
            symbol="BTCUSDT",
            interval="1h",
        )


def test_regime_uses_trailing_window_and_optional_ema() -> None:
    episode = _build(_frame(_CLOSE), _pivots())[0]

    assert episode.regime == "vol_low/trend_na", "c=3 的 atr_pct 是历史最低"

    with_ema = _build(_frame(_CLOSE), _pivots(), ema=np.full(10, 10.0))[0]
    assert with_ema.regime == "vol_low/above"
