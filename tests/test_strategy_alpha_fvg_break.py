"""AlphaTrend FVG 破线反转（`alpha_fvg_break`）的单元与集成测试。

冻结口径（`.memory/59-preregistration-alpha-fvg-break.md`）：
- 看多段内，看跌 FVG 与收盘跌破 `alpha_value` 在 ±1 根缓冲内同时成立 → 做空；
  看空段镜像（看涨 FVG + 收盘升破）→ 做多；
- 信号根 `s = max(破线根 b, FVG 形成根 f)`，在 `s` 收盘入场；
- 止损 = 当前趋势段极值（做空取最近看多翻转根到 `s` 的最高 high，做多镜像最低 low），
  无缓冲；止损不在入场价正确一侧时跳过；
- 无固定止盈；空单等下一次看多翻转根收盘离场，多单等下一次看空翻转根收盘离场；
- 最多 1 多 + 1 空（`max_concurrent=2`、`max_per_direction=1`）。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.analysis.fvg import Fvg, FvgSide
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.core.intervals import SUPPORTED_INTERVALS
from chart_pattern_recognition.strategy.builtins.alpha_fvg_break import (
    AlphaFvgBreak,
    plan_signals,
)
from chart_pattern_recognition.strategy.contracts import (
    CostModel,
    ExitKind,
    ExitMode,
    FrameEnd,
    PositionPolicy,
    SignalFrame,
    validate_exit_mode,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import (
    get_strategy,
    param_defaults,
)

_SPOT = Instrument(Market.SPOT, "BTCUSDT")
_NO_COST = CostModel(fee=0.0, slippage=0.0)


def _f(values: Sequence[float]) -> NDArray[np.float64]:
    return np.array(values, dtype=np.float64)


def _i(values: Sequence[int]) -> NDArray[np.int64]:
    return np.array(values, dtype=np.int64)


def _b(values: Sequence[bool]) -> NDArray[np.bool_]:
    return np.array(values, dtype=np.bool_)


def _fvg(
    side: FvgSide,
    formed_index: int,
    *,
    expires_index: int | None = None,
    gap_low: float = 99.0,
    gap_high: float = 101.0,
) -> Fvg:
    return Fvg(
        side=side,
        formed_index=formed_index,
        expires_index=(
            formed_index + 2 if expires_index is None else expires_index
        ),
        gap_low=gap_low,
        gap_high=gap_high,
        height_atr=1.0,
    )


def _plan(
    *,
    alpha: Sequence[float],
    high: Sequence[float],
    low: Sequence[float],
    close: Sequence[float],
    trend: Sequence[int],
    breakout: Sequence[bool],
    htf_sign: Sequence[int],
    fvgs: Sequence[Fvg] = (),
) -> SignalFrame:
    return plan_signals(
        alpha=_f(alpha),
        high=_f(high),
        low=_f(low),
        close=_f(close),
        trend=_i(trend),
        breakout=_b(breakout),
        htf_sign=_i(htf_sign),
        fvgs=tuple(fvgs),
    )


def _htf_frame(
    closes: Sequence[float],
    *,
    start_time: int,
    step: int = 14_400,
) -> pd.DataFrame:
    close = _f(closes)
    return pd.DataFrame(
        {
            "time": start_time + np.arange(len(close), dtype=np.int64) * step,
            "open": close,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": np.full(len(close), 10.0),
        }
    )


# ---------------------------------------------------------------------------
# 破线事件与 ±1 根缓冲
# ---------------------------------------------------------------------------


def test_short_enters_on_fvg_bar_when_close_breaks_below_alpha() -> None:
    signals = _plan(
        alpha=[100.0] * 7,
        high=[106.0, 107.0, 108.0, 109.0, 100.0, 99.0, 98.0],
        low=[104.0, 105.0, 106.0, 107.0, 97.0, 96.0, 95.0],
        close=[105.0, 106.0, 107.0, 108.0, 99.0, 98.0, 97.0],
        trend=[1, 2, 3, 4, 5, 6, 7],
        breakout=[True, False, False, False, False, False, False],
        htf_sign=[-1] * 7,
        fvgs=(
            _fvg(
                FvgSide.BEARISH,
                4,
                expires_index=6,
                gap_low=100.0,
                gap_high=106.0,
            ),
        ),
    )

    assert signals.entry_short[4], "FVG 当根收盘跌破 alpha 应在该根做空"
    assert not signals.entry_long.any()
    assert int(signals.entry_short.sum()) == 1
    assert signals.barriers is not None
    assert signals.barriers.stop[4] == pytest.approx(109.0), "止损取本轮多头段最高 high"
    assert np.isnan(signals.barriers.stop[0])


def test_short_waits_one_bar_when_fvg_forms_after_break() -> None:
    signals = _plan(
        alpha=[100.0] * 7,
        high=[106.0, 107.0, 108.0, 109.0, 100.0, 99.0, 98.0],
        low=[104.0, 105.0, 106.0, 107.0, 97.0, 96.0, 95.0],
        close=[105.0, 106.0, 107.0, 108.0, 99.0, 98.0, 97.0],
        trend=[1, 2, 3, 4, 5, 6, 7],
        breakout=[True, False, False, False, False, False, False],
        htf_sign=[-1] * 7,
        fvgs=(
            _fvg(
                FvgSide.BEARISH,
                5,
                expires_index=7,
                gap_low=99.0,
                gap_high=107.0,
            ),
        ),
    )

    assert not signals.entry_short[4], "FVG 尚未形成，破线当根不能提前入场"
    assert signals.entry_short[5], "破线后下一根形成 FVG，应在 FVG 根收盘入场"
    assert signals.barriers is not None
    assert signals.barriers.stop[5] == pytest.approx(109.0)


def test_short_enters_on_break_bar_when_fvg_formed_previous_bar() -> None:
    signals = _plan(
        alpha=[100.0] * 7,
        high=[105.0, 116.0, 113.0, 109.0, 100.0, 99.0, 98.0],
        low=[103.0, 114.0, 111.0, 107.0, 97.0, 96.0, 95.0],
        close=[104.0, 115.0, 112.0, 108.0, 99.0, 98.0, 97.0],
        trend=[1, 2, 3, 4, 5, 6, 7],
        breakout=[True, False, False, False, False, False, False],
        htf_sign=[-1] * 7,
        fvgs=(
            _fvg(
                FvgSide.BEARISH,
                3,
                expires_index=5,
                gap_low=109.0,
                gap_high=114.0,
            ),
        ),
    )

    assert signals.entry_short[4], "FVG 形成后下一根破线，应在破线根收盘入场"
    assert signals.barriers is not None
    assert signals.barriers.stop[4] == pytest.approx(116.0)


def test_fvg_outside_one_bar_buffer_is_ignored() -> None:
    late = _plan(
        alpha=[100.0] * 7,
        high=[106.0, 107.0, 108.0, 109.0, 100.0, 99.0, 98.0],
        low=[104.0, 105.0, 106.0, 107.0, 97.0, 96.0, 95.0],
        close=[105.0, 106.0, 107.0, 108.0, 99.0, 98.0, 97.0],
        trend=[1, 2, 3, 4, 5, 6, 7],
        breakout=[True, False, False, False, False, False, False],
        htf_sign=[-1] * 7,
        fvgs=(_fvg(FvgSide.BEARISH, 6, expires_index=8),),
    )
    early = _plan(
        alpha=[100.0] * 7,
        high=[106.0, 107.0, 108.0, 109.0, 100.0, 99.0, 98.0],
        low=[104.0, 105.0, 106.0, 107.0, 97.0, 96.0, 95.0],
        close=[105.0, 106.0, 107.0, 108.0, 99.0, 98.0, 97.0],
        trend=[1, 2, 3, 4, 5, 6, 7],
        breakout=[True, False, False, False, False, False, False],
        htf_sign=[-1] * 7,
        fvgs=(_fvg(FvgSide.BEARISH, 2, expires_index=10),),
    )

    assert not late.entry_short.any(), "FVG 在破线后第 2 根才形成，超出 ±1 根缓冲"
    assert not early.entry_short.any(), "FVG 在破线前第 2 根形成，超出 ±1 根缓冲"


def test_wrong_side_fvg_is_ignored() -> None:
    signals = _plan(
        alpha=[100.0] * 7,
        high=[106.0, 107.0, 108.0, 109.0, 100.0, 99.0, 98.0],
        low=[104.0, 105.0, 106.0, 107.0, 97.0, 96.0, 95.0],
        close=[105.0, 106.0, 107.0, 108.0, 99.0, 98.0, 97.0],
        trend=[1, 2, 3, 4, 5, 6, 7],
        breakout=[True, False, False, False, False, False, False],
        htf_sign=[-1] * 7,
        fvgs=(_fvg(FvgSide.BULLISH, 4, expires_index=6),),
    )

    assert not signals.entry_short.any(), "看多段的做空只认看跌 FVG"
    assert not signals.entry_long.any(), "看多段不触发做多"


def test_invalidated_fvg_is_ignored() -> None:
    signals = _plan(
        alpha=[100.0] * 7,
        high=[105.0, 116.0, 113.0, 109.0, 100.0, 99.0, 98.0],
        low=[103.0, 114.0, 111.0, 107.0, 97.0, 96.0, 95.0],
        close=[104.0, 115.0, 112.0, 108.0, 99.0, 98.0, 97.0],
        trend=[1, 2, 3, 4, 5, 6, 7],
        breakout=[True, False, False, False, False, False, False],
        htf_sign=[-1] * 7,
        fvgs=(
            _fvg(
                FvgSide.BEARISH,
                3,
                expires_index=4,
                gap_low=109.0,
                gap_high=114.0,
            ),
        ),
    )

    assert not signals.entry_short.any(), "信号根时 FVG 已失效（expires_index <= s）"


def test_close_already_below_alpha_is_not_a_new_break() -> None:
    signals = _plan(
        alpha=[100.0] * 7,
        high=[106.0, 100.0, 99.0, 98.0, 97.0, 96.0, 95.0],
        low=[104.0, 98.0, 97.0, 96.0, 95.0, 94.0, 93.0],
        close=[105.0, 99.0, 98.0, 97.0, 96.0, 95.0, 94.0],
        trend=[1, 2, 3, 4, 5, 6, 7],
        breakout=[True, False, False, False, False, False, False],
        htf_sign=[-1] * 7,
        fvgs=(_fvg(FvgSide.BEARISH, 3, expires_index=5),),
    )

    assert not signals.entry_short.any(), (
        "第 1 根已跌破 alpha，第 3 根仍在其下方不算新的破线事件"
    )


def test_duplicate_fvgs_on_same_signal_bar_dedupe() -> None:
    signals = _plan(
        alpha=[100.0] * 7,
        high=[106.0, 107.0, 108.0, 109.0, 100.0, 99.0, 98.0],
        low=[104.0, 105.0, 106.0, 107.0, 97.0, 96.0, 95.0],
        close=[105.0, 106.0, 107.0, 108.0, 99.0, 98.0, 97.0],
        trend=[1, 2, 3, 4, 5, 6, 7],
        breakout=[True, False, False, False, False, False, False],
        htf_sign=[-1] * 7,
        fvgs=(
            _fvg(FvgSide.BEARISH, 4, expires_index=6),
            _fvg(FvgSide.BEARISH, 4, expires_index=6),
        ),
    )

    assert signals.entry_short[4]
    assert int(signals.entry_short.sum()) == 1


# ---------------------------------------------------------------------------
# 止损与镜像
# ---------------------------------------------------------------------------


def test_stop_uses_max_high_since_latest_bull_flip() -> None:
    signals = _plan(
        alpha=[100.0] * 10,
        high=[200.0, 190.0, 180.0, 150.0, 140.0, 130.0, 95.0, 94.0, 93.0, 92.0],
        low=[140.0, 130.0, 120.0, 110.0, 100.0, 98.0, 90.0, 89.0, 88.0, 87.0],
        close=[150.0, 140.0, 130.0, 120.0, 110.0, 105.0, 94.0, 93.0, 92.0, 91.0],
        trend=[-1, -2, -3, 1, 2, 3, 4, 5, 6, 7],
        breakout=[True, False, False, True, False, False, False, False, False, False],
        htf_sign=[-1] * 10,
        fvgs=(
            _fvg(
                FvgSide.BEARISH,
                6,
                expires_index=8,
                gap_low=95.0,
                gap_high=100.0,
            ),
        ),
    )

    assert signals.entry_short[6]
    assert signals.barriers is not None
    assert signals.barriers.stop[6] == pytest.approx(150.0), (
        "止损只取最近看多翻转根（下标 3）以来的最高 high，不含前一段空头趋势的 200"
    )


def test_stop_includes_entry_bar_high() -> None:
    signals = _plan(
        alpha=[100.0] * 7,
        high=[150.0, 140.0, 130.0, 120.0, 125.0, 160.0, 155.0],
        low=[140.0, 130.0, 120.0, 110.0, 100.0, 90.0, 85.0],
        close=[145.0, 135.0, 125.0, 115.0, 95.0, 94.0, 93.0],
        trend=[1, 2, 3, 4, 5, 6, 7],
        breakout=[True, False, False, False, False, False, False],
        htf_sign=[-1] * 7,
        fvgs=(_fvg(FvgSide.BEARISH, 5, expires_index=7),),
    )

    assert signals.entry_short[5]
    assert signals.barriers is not None
    assert signals.barriers.stop[5] == pytest.approx(160.0), (
        "段极值统计包含入场根（下标 5）"
    )


def test_short_skipped_when_stop_not_above_entry_close() -> None:
    signals = _plan(
        alpha=[100.0] * 6,
        high=[111.0, 109.0, 107.0, 99.0, 99.0, 98.0],
        low=[109.0, 107.0, 105.0, 98.0, 98.0, 97.0],
        close=[110.0, 108.0, 106.0, 99.0, 99.0, 98.0],
        trend=[-1, -2, -3, 1, 2, 3],
        breakout=[True, False, False, True, False, False],
        htf_sign=[-1] * 6,
        fvgs=(_fvg(FvgSide.BEARISH, 4, expires_index=6),),
    )

    assert not signals.entry_short.any(), "止损等于入场收盘（不在正确一侧）应跳过"
    assert signals.barriers is not None
    assert np.isnan(signals.barriers.stop).all()


def test_long_is_mirror_of_short() -> None:
    signals = _plan(
        alpha=[100.0] * 7,
        high=[96.0, 95.0, 94.0, 93.0, 102.0, 103.0, 104.0],
        low=[94.0, 93.0, 92.0, 91.0, 100.0, 101.0, 102.0],
        close=[95.0, 94.0, 93.0, 92.0, 101.0, 102.0, 103.0],
        trend=[-1, -2, -3, -4, -5, -6, -7],
        breakout=[True, False, False, False, False, False, False],
        htf_sign=[1] * 7,
        fvgs=(
            _fvg(
                FvgSide.BULLISH,
                4,
                expires_index=6,
                gap_low=94.0,
                gap_high=100.0,
            ),
        ),
    )

    assert signals.entry_long[4], "看空段内看涨 FVG + 收盘升破 alpha 应做多"
    assert not signals.entry_short.any()
    assert signals.barriers is not None
    assert signals.barriers.stop[4] == pytest.approx(91.0), "做多止损取本轮空头段最低 low"
    assert signals.exit_long[0], "看空翻转根应作为多单离场信号"
    assert not signals.exit_short.any()


def test_same_bar_dual_candidates_resolved_by_htf_sign() -> None:
    def _dual(sign: int) -> SignalFrame:
        return _plan(
            alpha=[100.0] * 6,
            high=[106.0, 107.0, 108.0, 100.0, 102.0, 103.0],
            low=[104.0, 105.0, 106.0, 98.0, 100.0, 101.0],
            close=[105.0, 106.0, 107.0, 99.0, 101.0, 102.0],
            trend=[1, 2, 3, 4, -1, -2],
            breakout=[True, False, False, False, True, False],
            htf_sign=[sign] * 6,
            fvgs=(
                _fvg(FvgSide.BEARISH, 4, expires_index=6),
                _fvg(FvgSide.BULLISH, 4, expires_index=6),
            ),
        )

    bull = _dual(1)
    bear = _dual(-1)
    flat = _dual(0)

    assert bull.entry_long[4], "HTF 看多时同根原始多空候选只保留多单"
    assert not bull.entry_short.any()
    assert bull.barriers is not None
    assert bull.barriers.stop[4] == pytest.approx(100.0)
    assert bear.entry_short[4], "HTF 看空时同根原始多空候选只保留空单"
    assert not bear.entry_long.any()
    assert bear.barriers is not None
    assert bear.barriers.stop[4] == pytest.approx(108.0)
    assert not flat.entry_long.any()
    assert not flat.entry_short.any(), "HTF trend==0 时多空都不允许"
    assert flat.barriers is not None
    assert np.isnan(flat.barriers.stop).all()


# ---------------------------------------------------------------------------
# 契约与元数据
# ---------------------------------------------------------------------------


def test_contract_metadata_and_exit_masks() -> None:
    signals = _plan(
        alpha=[100.0] * 5,
        high=[101.0] * 5,
        low=[99.0] * 5,
        close=[100.0] * 5,
        trend=[1, 2, -1, -2, 1],
        breakout=[True, False, True, False, True],
        htf_sign=[1] * 5,
    )

    assert signals.position is PositionPolicy.INDEPENDENT
    assert signals.frame_end is FrameEnd.DROP
    assert signals.max_concurrent == 2
    assert signals.max_per_direction == 1
    assert signals.barriers is not None
    assert signals.barriers.trail is None
    assert np.isnan(signals.barriers.target).all()
    assert (signals.barriers.deadline == -1).all()
    assert signals.exit_short.tolist() == [True, False, False, False, True], (
        "看多翻转根（is_breakout & trend > 0）是空单离场信号"
    )
    assert signals.exit_long.tolist() == [False, False, True, False, False], (
        "看空翻转根（is_breakout & trend < 0）是多单离场信号"
    )
    validate_exit_mode(ExitMode.HYBRID, signals)


def test_strategy_is_registered_with_frozen_metadata() -> None:
    strategy = get_strategy("alpha_fvg_break")

    assert isinstance(strategy, AlphaFvgBreak)
    assert strategy.id == "alpha_fvg_break"
    assert strategy.family == "strategy-alpha-fvg-break"
    assert strategy.hypothesis_id == "ALPHA_FVG_BREAK"
    assert strategy.version == "2.0.0"
    assert strategy.exit_mode is ExitMode.HYBRID
    assert strategy.intervals == SUPPORTED_INTERVALS
    assert strategy.requires_htf is True
    assert param_defaults(strategy) == {
        "atr_period": 8.0,
        "atr_multiple": 1.0,
        "min_gap_atr": 0.25,
        "htf_minutes": 0.0,
    }


def test_empty_and_warmup_inputs_produce_no_signals() -> None:
    empty = plan_signals(
        alpha=_f(()),
        high=_f(()),
        low=_f(()),
        close=_f(()),
        trend=_i(()),
        breakout=_b(()),
        htf_sign=_i(()),
        fvgs=(),
    )
    assert empty.length == 0
    assert empty.max_concurrent == 2
    assert empty.max_per_direction == 1

    warmup = _plan(
        alpha=[float("nan")] * 5,
        high=[101.0] * 5,
        low=[99.0] * 5,
        close=[100.0] * 5,
        trend=[0] * 5,
        breakout=[False] * 5,
        htf_sign=[-1] * 5,
        fvgs=(_fvg(FvgSide.BEARISH, 2),),
    )

    assert not warmup.entry_long.any()
    assert not warmup.entry_short.any()
    assert warmup.barriers is not None
    assert np.isnan(warmup.barriers.stop).all()


# ---------------------------------------------------------------------------
# 真实指标端到端与无前视
# ---------------------------------------------------------------------------


def _down_break_frame() -> pd.DataFrame:
    """稳步上涨后跳空大跌：在多头状态收盘跌破 alpha，下一根形成看跌 FVG。"""
    rows: list[tuple[float, float, float, float]] = []
    for index in range(10):
        close = 100.0 + index * 0.8
        rows.append((close - 0.4, close + 0.5, close - 0.5, close))
    low_8 = 100.0 + 8 * 0.8 - 0.5
    rows.append((108.5, low_8 - 0.5, 99.0, 101.0))
    for close in (100.0, 99.0, 98.0, 97.0, 96.0):
        rows.append((close + 0.8, close + 0.6, close - 0.6, close))
    return pd.DataFrame(
        {
            "time": np.arange(len(rows), dtype=np.int64) * 3600,
            "open": [row[0] for row in rows],
            "high": [row[1] for row in rows],
            "low": [row[2] for row in rows],
            "close": [row[3] for row in rows],
            "volume": np.full(len(rows), 10.0),
        }
    )


def test_signals_end_to_end_detects_break_and_next_bar_fvg() -> None:
    strategy = get_strategy("alpha_fvg_break")
    frame = _down_break_frame()
    htf = _htf_frame([120.0 - index for index in range(16)], start_time=-144_000)

    signals = strategy.signals(frame, param_defaults(strategy), htf=htf)

    assert signals.entry_short[11], "第 10 根破线、第 11 根形成看跌 FVG，应在第 11 根做空"
    assert not signals.entry_long.any()
    assert int(signals.entry_short.sum()) == 1
    assert signals.barriers is not None
    assert signals.barriers.stop[11] == pytest.approx(105.4)
    assert signals.exit_short[10]
    assert signals.exit_long[14]
    validate_exit_mode(strategy.exit_mode, signals)


def test_signals_are_idempotent_and_do_not_mutate_frame() -> None:
    strategy = get_strategy("alpha_fvg_break")
    params = param_defaults(strategy)
    frame = _down_break_frame()
    htf = _htf_frame([120.0 - index for index in range(16)], start_time=-144_000)
    frame_snapshot = frame.copy(deep=True)
    htf_snapshot = htf.copy(deep=True)

    first = strategy.signals(frame, params, htf=htf)
    second = strategy.signals(frame, params, htf=htf)

    pd.testing.assert_frame_equal(frame, frame_snapshot)
    pd.testing.assert_frame_equal(htf, htf_snapshot)
    assert np.array_equal(first.entry_long, second.entry_long)
    assert np.array_equal(first.entry_short, second.entry_short)
    assert np.array_equal(first.exit_long, second.exit_long)
    assert np.array_equal(first.exit_short, second.exit_short)
    assert first.barriers is not None
    assert second.barriers is not None
    np.testing.assert_allclose(first.barriers.stop, second.barriers.stop, equal_nan=True)


def _swing_frame(length: int = 420, *, step: int = 3600, seed: int = 11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    index = np.arange(length, dtype=np.float64)
    drift = 0.0012 * np.sign(np.sin(index / 35.0))
    close = 100.0 * np.exp(np.cumsum(drift + 0.005 * rng.standard_normal(length)))
    span = np.abs(np.diff(close, prepend=close[0])) * 0.5 + 0.2
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * step,
            "open": close,
            "high": close + span,
            "low": close - span,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )


def test_signals_have_no_lookahead_on_prefix() -> None:
    strategy = get_strategy("alpha_fvg_break")
    params = param_defaults(strategy)
    frame = _swing_frame()
    htf = _swing_frame(length=120, step=14_400, seed=5)
    full = strategy.signals(frame, params, htf=htf)
    cut = 380
    prefix = strategy.signals(
        frame.iloc[:cut].reset_index(drop=True),
        params,
        htf=htf,
    )

    assert int(full.entry_long.sum() + full.entry_short.sum()) > 0, (
        "合成行情应至少产生一笔入场，否则无前视测试没有意义"
    )
    assert np.array_equal(prefix.entry_long, full.entry_long[:cut])
    assert np.array_equal(prefix.entry_short, full.entry_short[:cut])
    assert np.array_equal(prefix.exit_long, full.exit_long[:cut])
    assert np.array_equal(prefix.exit_short, full.exit_short[:cut])
    assert full.barriers is not None
    assert prefix.barriers is not None
    np.testing.assert_allclose(
        prefix.barriers.stop,
        full.barriers.stop[:cut],
        equal_nan=True,
    )


# ---------------------------------------------------------------------------
# 引擎集成：1 多 + 1 空、同向上限、翻转离场与止损
# ---------------------------------------------------------------------------


def _engine_frame(
    closes: Sequence[float],
    highs: Sequence[float],
    lows: Sequence[float],
) -> pd.DataFrame:
    close = _f(closes)
    return pd.DataFrame(
        {
            "time": np.arange(len(close), dtype=np.int64) * 3600,
            "open": close,
            "high": _f(highs),
            "low": _f(lows),
            "close": close,
            "volume": np.full(len(close), 10.0),
        }
    )


def test_engine_holds_long_and_short_then_exits_short_on_bull_flip() -> None:
    frame = _engine_frame(
        closes=[100.0, 100.0, 99.5, 99.0, 101.0, 101.0, 101.0, 101.0],
        highs=[105.0, 104.0, 103.0, 102.0, 103.0, 103.0, 103.0, 103.0],
        lows=[99.0, 99.0, 98.0, 98.0, 100.0, 100.5, 100.5, 100.5],
    )
    signals = _plan(
        alpha=[100.0] * 8,
        high=frame["high"].tolist(),
        low=frame["low"].tolist(),
        close=frame["close"].tolist(),
        trend=[1, 2, 3, 4, -1, -2, 1, 2],
        breakout=[True, False, False, False, True, False, True, False],
        htf_sign=[-1, -1, -1, -1, 1, 1, 1, 1],
        fvgs=(
            _fvg(
                FvgSide.BEARISH,
                2,
                expires_index=4,
                gap_low=99.0,
                gap_high=103.0,
            ),
            _fvg(
                FvgSide.BULLISH,
                4,
                expires_index=6,
                gap_low=99.0,
                gap_high=101.0,
            ),
        ),
    )
    assert signals.entry_short[2]
    assert signals.entry_long[4]

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.trades) == 1
    trade = outcome.trades[0]
    assert (trade.direction, trade.entry_index, trade.exit_index) == (-1, 2, 6)
    assert trade.exit_kind is ExitKind.SIGNAL
    assert trade.entry_price == pytest.approx(99.5)
    assert trade.exit_price == pytest.approx(101.0)
    assert [
        (position.entry_index, position.direction)
        for position in outcome.open_positions
    ] == [(4, 1)], "多单与空单曾在 [4, 6) 同时在场，空单翻转离场后多单保留"


def test_engine_caps_short_at_one_while_signal_still_fires() -> None:
    frame = _engine_frame(
        closes=[100.0, 100.0, 99.5, 101.0, 99.5, 98.0, 100.0],
        highs=[105.0, 104.0, 103.0, 102.0, 103.0, 102.0, 103.0],
        lows=[99.0, 99.0, 98.0, 100.0, 98.0, 97.0, 99.0],
    )
    signals = _plan(
        alpha=[100.0] * 7,
        high=frame["high"].tolist(),
        low=frame["low"].tolist(),
        close=frame["close"].tolist(),
        trend=[1, 2, 3, 4, 5, -1, 1],
        breakout=[True, False, False, False, False, True, True],
        htf_sign=[-1] * 7,
        fvgs=(
            _fvg(
                FvgSide.BEARISH,
                2,
                expires_index=4,
                gap_low=99.0,
                gap_high=103.0,
            ),
            _fvg(
                FvgSide.BEARISH,
                4,
                expires_index=6,
                gap_low=99.0,
                gap_high=103.0,
            ),
        ),
    )
    assert signals.entry_short[2]
    assert signals.entry_short[4], "第二个空头信号仍在信号层输出，由引擎按同向上限忽略"

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.trades) == 1
    trade = outcome.trades[0]
    assert (trade.direction, trade.entry_index, trade.exit_index) == (-1, 2, 6)
    assert trade.exit_kind is ExitKind.SIGNAL
    assert outcome.open_positions == ()


def test_engine_stops_short_at_segment_high() -> None:
    frame = _engine_frame(
        closes=[100.0, 100.0, 99.5, 99.0, 98.0],
        highs=[105.0, 104.0, 103.0, 106.0, 104.0],
        lows=[99.0, 99.0, 98.0, 98.0, 97.0],
    )
    signals = _plan(
        alpha=[100.0] * 5,
        high=frame["high"].tolist(),
        low=frame["low"].tolist(),
        close=frame["close"].tolist(),
        trend=[1, 2, 3, 4, 5],
        breakout=[True, False, False, False, False],
        htf_sign=[-1] * 5,
        fvgs=(
            _fvg(
                FvgSide.BEARISH,
                2,
                expires_index=4,
                gap_low=99.0,
                gap_high=103.0,
            ),
        ),
    )

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.trades) == 1
    trade = outcome.trades[0]
    assert (trade.direction, trade.entry_index, trade.exit_index) == (-1, 2, 3)
    assert trade.exit_kind is ExitKind.STOP
    assert trade.exit_price == pytest.approx(105.0)


def test_engine_stop_takes_priority_over_flip_exit() -> None:
    frame = _engine_frame(
        closes=[100.0, 100.0, 99.5, 99.0, 101.0],
        highs=[105.0, 104.0, 103.0, 102.0, 106.0],
        lows=[99.0, 99.0, 98.0, 98.0, 100.0],
    )
    signals = _plan(
        alpha=[100.0] * 5,
        high=frame["high"].tolist(),
        low=frame["low"].tolist(),
        close=frame["close"].tolist(),
        trend=[1, 2, 3, -1, 1],
        breakout=[True, False, False, True, True],
        htf_sign=[-1] * 5,
        fvgs=(
            _fvg(
                FvgSide.BEARISH,
                2,
                expires_index=4,
                gap_low=99.0,
                gap_high=103.0,
            ),
        ),
    )
    assert signals.entry_short[2]
    assert signals.exit_short[4], "第 4 根同时触发止损与看多翻转离场"

    outcome = run_backtest(frame, signals, _SPOT, cost=_NO_COST)

    assert len(outcome.trades) == 1
    trade = outcome.trades[0]
    assert trade.exit_index == 4
    assert trade.exit_kind is ExitKind.STOP, "同根止损优先于逻辑离场"
    assert trade.exit_price == pytest.approx(105.0)
