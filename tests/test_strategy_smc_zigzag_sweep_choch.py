"""SMC ZigZag 扫流动性 × CHoCH × 回踩破位点/FVG 策略测试。

覆盖：参数与元数据、纯规则（CHoCH 参考位、FVG/OB 区、pool 目标）、合成路径端到端
入场根与屏障、失效/超时/过滤器、多空镜像、同根互斥、撮合与 API 集成、逐位无前视。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from numpy.typing import ArrayLike, NDArray

import chart_pattern_recognition.server.app as api_module
from chart_pattern_recognition.analysis.fvg import Fvg, FvgSide
from chart_pattern_recognition.analysis.price_zigzag import Swing
from chart_pattern_recognition.analysis.swings import PivotKind
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.core.intervals import SUPPORTED_INTERVALS
from chart_pattern_recognition.server import research_api, windows
from chart_pattern_recognition.strategy.builtins.smc_zigzag_sweep_choch import (
    SetupStage,
    SmcZigzagSweepChochStrategy,
    SweepChochSpec,
    choose_reference_level,
    plan_signals,
    pool_target,
    select_zone,
)
from chart_pattern_recognition.strategy.contracts import (
    CostModel,
    ExitKind,
    ExitMode,
    ParamSpec,
    PositionPolicy,
    validate_exit_mode,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import get_strategy, param_defaults

STRATEGY_ID = "smc_zigzag_sweep_choch"
Row = tuple[float, float, float, float]


def _frame_from_rows(rows: list[Row]) -> pd.DataFrame:
    if rows:
        arr = np.asarray(rows, dtype=np.float64)
        assert bool((arr[:, 1] >= np.maximum(arr[:, 0], arr[:, 3])).all()), "high 必须不低于 open/close"
        assert bool((arr[:, 2] <= np.minimum(arr[:, 0], arr[:, 3])).all()), "low 必须不高于 open/close"
        assert bool((arr[:, 1] >= arr[:, 2]).all()), "high 必须 >= low"
    n = len(rows)
    arr = np.asarray(rows, dtype=np.float64).reshape(n, 4)
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + np.arange(n, dtype=np.int64) * 3600,
            "open": arr[:, 0] if n else np.array([], dtype=np.float64),
            "high": arr[:, 1] if n else np.array([], dtype=np.float64),
            "low": arr[:, 2] if n else np.array([], dtype=np.float64),
            "close": arr[:, 3] if n else np.array([], dtype=np.float64),
            "volume": np.full(n, 100.0, dtype=np.float64),
        }
    )


def _leg(
    rows: list[Row],
    target_close: float,
    bars: int,
    wick: float = 0.4,
) -> None:
    start = rows[-1][3]
    for step in range(1, bars + 1):
        close = start + (target_close - start) * step / bars
        open_ = rows[-1][3]
        high = max(open_, close) + wick
        low = min(open_, close) - wick
        rows.append((open_, high, low, close))


def _bearish_fixture(
    *,
    sweep_high: float = 112.4,
    choch_close: float = 104.4,
    retest_high: float = 106.15,
    retest_close: float = 105.7,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """手算可预测的空头路径：等高点 → 扫盘 → Higher Low → CHoCH+FVG/OB → 回踩入场 → 下跌止盈。"""
    rows: list[Row] = [(89.5, 90.4, 89.1, 90.0)]
    _leg(rows, 110.0, 20)  # 上升到第一个等高点（high ≈ 110.4）
    _leg(rows, 103.0, 8)  # 回调 L_a（low ≈ 102.6）
    _leg(rows, 110.1, 8)  # 第二个等高点 H_b（high ≈ 110.5）
    _leg(rows, 105.8, 6)  # 冲刺前 Higher Low（low ≈ 105.4，高于 L_a）
    _leg(rows, 109.6, 4)  # 启动向扫盘高点推进（本腿 high ≤ 110.0，不提前刺破池线 110.5）
    s_peak = len(rows)
    # 扫盘峰值根：若 sweep_high 被调低到 110.2（不扫盘场景），open/close 同步约束合法
    peak_close = min(111.4, sweep_high - 0.1)
    rows.append((109.6, sweep_high, min(109.6, peak_close) - 0.1, peak_close))
    # 初跌保持 close 在 L_b（≈105.4）上方
    d1_close = min(106.5, peak_close - 0.3)
    rows.append((peak_close, max(peak_close + 0.2, peak_close), min(d1_close - 0.3, 106.2), d1_close))
    g = len(rows)
    rows.append((106.3, 107.4, 105.8, 107.0))  # g：OB 阳线，区间 [105.8, 107.4]
    rows.append((107.3, 107.8, 106.3, 106.6))  # g+1：FVG 第 1 根，low = 106.3
    choch = len(rows)
    choch_open = min(106.5, choch_close)
    rows.append((choch_open, max(106.5, choch_close) + 0.1, min(choch_open, choch_close) - 0.3, choch_close))
    c3_close = min(104.0, choch_close - 0.2)
    rows.append((choch_close, max(choch_close, 105.4), c3_close - 0.2, c3_close))  # g+3：FVG [105.4, 106.3]
    retest = len(rows)
    rows.append(
        (
            c3_close,
            max(retest_high, max(c3_close, retest_close)),
            min(c3_close - 0.1, retest_close - 0.2),
            retest_close,
        )
    )
    _leg(rows, 82.0, 45)  # 后续下跌让 2R 目标成交
    _leg(rows, 96.0, 25)
    return _frame_from_rows(rows), {
        "s_peak": s_peak,
        "g": g,
        "choch": choch,
        "zone_ready": choch + 1,
        "retest": retest,
    }


def _reflect_frame(frame: pd.DataFrame, anchor: float = 300.0) -> pd.DataFrame:
    out = frame.copy()
    out["open"] = anchor - frame["open"]
    out["high"] = anchor - frame["low"]
    out["low"] = anchor - frame["high"]
    out["close"] = anchor - frame["close"]
    return out


def _rows_of(frame: pd.DataFrame) -> list[Row]:
    return [
        (float(r[0]), float(r[1]), float(r[2]), float(r[3]))
        for r in frame[["open", "high", "low", "close"]].to_numpy().tolist()
    ]


def _override(**values: float) -> dict[str, float]:
    params = dict(param_defaults(get_strategy(STRATEGY_ID)))
    params.update(values)
    return params


# ---------------------------------------------------------------------------
# Spec 与纯规则：CHoCH 参考位
# ---------------------------------------------------------------------------


def test_spec_from_params_and_validation() -> None:
    spec = SweepChochSpec.from_params(param_defaults(SmcZigzagSweepChochStrategy()))
    assert spec.zigzag_k == pytest.approx(1.5)
    assert spec.inner_k == pytest.approx(0.8)
    assert isinstance(spec.require_ob_overlap, bool)
    assert spec.require_ob_overlap is False
    assert isinstance(spec.sr_retest, bool)
    assert spec.sr_retest is True


def _swing(index: int, confirm: int, kind: PivotKind, price: float) -> Swing:
    return Swing(index=index, confirm_index=confirm, kind=kind, price=price, amplitude_atr=2.0)


def test_choose_reference_level_prefers_latest_visible_inner_hl() -> None:
    inner = [
        _swing(12, 16, PivotKind.LOW, 106.0),
        _swing(18, 22, PivotKind.LOW, 106.8),
        _swing(20, 25, PivotKind.LOW, 107.8),  # confirm=25 >= t=24，当前不可见
    ]

    level, confirm = choose_reference_level(
        24,
        inner,
        hb_index=10,
        s_extreme_index=22,
        fallback_level=104.0,
        fallback_confirm_index=14,
        direction=-1,
    )

    assert (level, confirm) == (106.8, 22)


def test_choose_reference_level_ignores_low_formed_after_sweep_extreme() -> None:
    inner = [_swing(25, 28, PivotKind.LOW, 105.0)]

    level, confirm = choose_reference_level(
        30,
        inner,
        hb_index=10,
        s_extreme_index=20,
        fallback_level=103.0,
        fallback_confirm_index=12,
        direction=-1,
    )

    assert (level, confirm) == (103.0, 12)


def test_choose_reference_level_skips_lower_low_and_falls_back() -> None:
    inner = [_swing(14, 18, PivotKind.LOW, 101.0)]

    level, confirm = choose_reference_level(
        30,
        inner,
        hb_index=10,
        s_extreme_index=20,
        fallback_level=102.0,
        fallback_confirm_index=12,
        direction=-1,
    )

    assert (level, confirm) == (102.0, 12)


def test_choose_reference_level_bullish_mirror() -> None:
    inner = [
        _swing(12, 16, PivotKind.HIGH, 94.0),
        _swing(15, 19, PivotKind.HIGH, 93.0),
        _swing(18, 20, PivotKind.HIGH, 96.0),
    ]

    level, confirm = choose_reference_level(
        25,
        inner,
        hb_index=10,
        s_extreme_index=22,
        fallback_level=97.0,
        fallback_confirm_index=14,
        direction=1,
    )

    assert (level, confirm) == (93.0, 19)


# ---------------------------------------------------------------------------
# 纯规则：FVG/OB 区与 pool 目标
# ---------------------------------------------------------------------------


def _zone_arrays() -> tuple[NDArray[np.float64], ...]:
    open_ = np.array([10.0, 11.0, 10.0, 12.0, 11.0, 10.0], dtype=np.float64)
    high = np.array([11.0, 12.0, 12.5, 12.2, 11.5, 11.0], dtype=np.float64)
    low = np.array([9.5, 10.5, 10.4, 10.0, 9.0, 9.0], dtype=np.float64)
    close = np.array([10.8, 11.5, 12.0, 11.0, 10.0, 9.5], dtype=np.float64)
    return open_, high, low, close


def test_select_zone_intersects_fvg_with_ob_and_requires_post_choch_fvg() -> None:
    open_, high, low, close = _zone_arrays()  # index=2 阳线 OB 区间 [10.4, 12.5]
    fvg_old = Fvg(FvgSide.BEARISH, 2, 100, 10.1, 10.6, 0.5)  # formed_index < choch_index，排除
    fvg_ok = Fvg(FvgSide.BEARISH, 4, 100, 10.2, 11.0, 0.8)

    zone = select_zone(
        [fvg_old, fvg_ok],
        4,
        choch_index=3,
        s_extreme_index=1,
        require_ob_overlap=True,
        open=open_,
        high=high,
        low=low,
        close=close,
        direction=-1,
    )

    assert zone is not None
    assert zone.zone_low == pytest.approx(10.4)
    assert zone.zone_high == pytest.approx(11.0)
    assert zone.far_edge == pytest.approx(11.0)


def test_select_zone_ignores_unformed_or_invalidated_fvg_and_disjoint_ob() -> None:
    open_, high, low, close = _zone_arrays()
    low[2] = 8.0
    high[2] = 9.0  # OB 区间 [8.0, 9.0]，与 FVG [10.2, 11.0] 不相交

    not_formed = select_zone(
        [Fvg(FvgSide.BEARISH, 5, 100, 10.2, 11.0, 0.8)],
        4,
        choch_index=3,
        s_extreme_index=1,
        require_ob_overlap=False,
        open=open_,
        high=high,
        low=low,
        close=close,
        direction=-1,
    )
    invalidated = select_zone(
        [Fvg(FvgSide.BEARISH, 4, 4, 10.2, 11.0, 0.8)],
        4,
        choch_index=3,
        s_extreme_index=1,
        require_ob_overlap=False,
        open=open_,
        high=high,
        low=low,
        close=close,
        direction=-1,
    )
    disjoint = select_zone(
        [Fvg(FvgSide.BEARISH, 4, 100, 10.2, 11.0, 0.8)],
        4,
        choch_index=3,
        s_extreme_index=1,
        require_ob_overlap=True,
        open=open_,
        high=high,
        low=low,
        close=close,
        direction=-1,
    )
    fvg_only = select_zone(
        [Fvg(FvgSide.BEARISH, 4, 100, 10.2, 11.0, 0.8)],
        4,
        choch_index=3,
        s_extreme_index=1,
        require_ob_overlap=False,
        open=open_,
        high=high,
        low=low,
        close=close,
        direction=-1,
    )

    assert not_formed is None
    assert invalidated is None
    assert disjoint is None
    assert fvg_only is not None
    assert (fvg_only.zone_low, fvg_only.zone_high) == pytest.approx((10.2, 11.0))


def test_pool_target_picks_nearest_unbroken_confirmed_opposite_swing() -> None:
    swings = [
        _swing(10, 14, PivotKind.LOW, 90.0),
        _swing(20, 24, PivotKind.LOW, 95.0),
        _swing(30, 32, PivotKind.LOW, 92.0),
        _swing(40, 45, PivotKind.LOW, 99.0),
    ]
    high = np.full(50, 110.0)
    low = np.full(50, 96.0)
    low[26] = 94.0  # 刺破 95.0
    low[38] = 91.5  # 刺破 92.0

    target = pool_target(-1, 100.0, 40, swings, high, low)

    assert target == pytest.approx(90.0)


def test_pool_target_long_direction_and_none_when_missing() -> None:
    swings = [
        _swing(5, 8, PivotKind.HIGH, 110.0),
        _swing(10, 12, PivotKind.HIGH, 105.0),
    ]
    high = np.full(30, 100.0)
    low = np.full(30, 90.0)

    assert pool_target(1, 100.0, 15, swings, high, low) == pytest.approx(105.0)
    assert pool_target(-1, 50.0, 15, swings, high, low) is None


# ---------------------------------------------------------------------------
# 端到端信号与参数契约
# ---------------------------------------------------------------------------


def test_setup_stage_enum_values() -> None:
    assert {stage.value for stage in SetupStage} == {
        "idle",
        "swept",
        "retest",
    }


def test_strategy_metadata_and_defaults_are_frontend_ready() -> None:
    strategy = SmcZigzagSweepChochStrategy()

    assert strategy.id == STRATEGY_ID
    assert strategy.family == "strategy-smc-zigzag-sweep-choch"
    assert strategy.exit_mode is ExitMode.STATIC
    assert not strategy.requires_htf
    assert tuple(strategy.intervals) == SUPPORTED_INTERVALS
    assert strategy.hypothesis_id.strip() != ""
    defaults = param_defaults(strategy)
    for spec in strategy.params:
        assert isinstance(spec, ParamSpec)
        assert spec.min <= defaults[spec.name] <= spec.max, f"{spec.name} 默认值必须在范围内"
    assert defaults["direction_mode"] == 0.0
    assert defaults["target_rule"] == 1.0
    assert defaults["sr_retest"] == 1.0


@pytest.mark.parametrize(
    "bad",
    [
        {"direction_mode": 3.0},
        {"target_rule": 9.0},
        {"zigzag_k": 0.0},
        {"inner_k": 0.0},
        {"eq_tolerance_atr": -0.1},
        {"max_choch_bars": 0.0},
        {"max_retest_bars": 0.0},
        {"rsi_period": 1.0},
        {"min_rr": -1.0},
        {"max_hold": 0.0},
    ],
)
def test_invalid_params_raise_value_error(bad: dict[str, float]) -> None:
    strategy = SmcZigzagSweepChochStrategy()
    params = dict(param_defaults(strategy))
    params.update(bad)
    with pytest.raises(ValueError):
        strategy.signals(_bearish_fixture()[0], params)


def test_sweep_then_choch_then_retest_enters_short_on_first_touch_after_zone_ready() -> None:
    frame, marks = _bearish_fixture()
    # sr_retest=0：隔离验证 FVG 回踩路径，破位点区不参与竞争
    params = _override(target_rule=1.0, stop_buffer_atr=0.25, sr_retest=0.0)

    signals = plan_signals(frame, params)

    assert not signals.entry_long.any()
    entry_indices = np.flatnonzero(signals.entry_short)
    assert list(entry_indices) == [marks["retest"]], (
        f"只在区域就绪后的首次有效回踩根入场，实际 {list(entry_indices)}，标记 {marks}"
    )
    t = marks["retest"]
    close_t = float(frame["close"].iloc[t])
    assert signals.barriers is not None
    stop = float(signals.barriers.stop[t])
    target = float(signals.barriers.target[t])
    assert stop > 112.4
    assert stop > close_t
    assert target < close_t
    assert target == pytest.approx(close_t - 2.0 * (stop - close_t), rel=1e-12)
    assert int(signals.barriers.deadline[t]) == t + int(params["max_hold"])
    assert signals.position is PositionPolicy.SINGLE
    validate_exit_mode(ExitMode.STATIC, signals)


def test_pool_target_rule_uses_outer_pool_and_respects_min_rr() -> None:
    frame, marks = _bearish_fixture()

    filtered = plan_signals(frame, _override(target_rule=0.0, min_rr=1.0, sr_retest=0.0))
    assert not filtered.entry_short.any(), "到 L_a 池的 RR≈0.43 < 默认 min_rr=1.0 应被过滤"

    allowed = plan_signals(frame, _override(target_rule=0.0, min_rr=0.4, sr_retest=0.0))
    assert list(np.flatnonzero(allowed.entry_short)) == [marks["retest"]]
    assert allowed.barriers is not None
    assert float(allowed.barriers.target[marks["retest"]]) == pytest.approx(102.6)


def test_zone_ready_bar_itself_cannot_trigger_entry() -> None:
    frame, marks = _bearish_fixture()
    # FVG 第 3 根（pos=zone_ready）的 high 就是缺口下沿（自引用极易在此误触回踩）；
    # 令其 high=105.9（缺口区间 [105.9, 106.3]），之后所有 K 线 high=105.5 均不再触碰区域。
    pos = marks["zone_ready"]
    r = marks["retest"]
    rows: list[Row] = _rows_of(frame)
    rows[pos] = (104.5, 105.9, 103.8, 105.2)
    for j in range(r, len(rows)):
        rows[j] = (105.0, 105.5, 103.0, 104.0)
    modified = _frame_from_rows(rows)

    signals = plan_signals(modified, _override(target_rule=1.0, sr_retest=0.0))

    assert not signals.entry_short[pos], "区域尚未完整收盘不可在形成根入场"
    assert not signals.entry_short.any(), "仅形成根擦到自身下沿、后续未触碰区域时不得补发入场"


def test_sr_level_retest_enters_short_without_fvg_zone() -> None:
    frame, marks = _bearish_fixture()
    # min_gap_atr=2.0 屏蔽夹具全部 FVG，只剩破位点区（被跌破的 105.4 低点）可触发
    signals = plan_signals(frame, _override(min_gap_atr=2.0))

    entry_indices = list(np.flatnonzero(signals.entry_short))
    assert entry_indices == [marks["zone_ready"]], (
        f"CHoCH 下一根 high 首次回踩破位点应入场，实际 {entry_indices}，标记 {marks}"
    )
    t = marks["zone_ready"]
    close_t = float(frame["close"].iloc[t])
    assert signals.barriers is not None
    stop = float(signals.barriers.stop[t])
    target = float(signals.barriers.target[t])
    assert stop > 112.4 and stop > close_t, "止损仍在扫盘极值 112.4 外侧"
    assert target == pytest.approx(close_t - 2.0 * (stop - close_t), rel=1e-12)

    off = plan_signals(frame, _override(min_gap_atr=2.0, sr_retest=0.0))
    assert not off.entry_short.any(), "关闭 sr_retest 且无 FVG 区时不应产生入场"


def test_sr_retest_switch_selects_broken_level_or_fvg_first() -> None:
    frame, marks = _bearish_fixture()

    with_sr = plan_signals(frame, _override())
    without_sr = plan_signals(frame, _override(sr_retest=0.0))

    assert list(np.flatnonzero(with_sr.entry_short)) == [marks["zone_ready"]], "默认开启破位点区时最先触发"
    assert list(np.flatnonzero(without_sr.entry_short)) == [marks["retest"]], "关掉破位点区后回退到 FVG 区"


def test_sr_retest_later_touch_and_max_retest_expiry() -> None:
    frame, marks = _bearish_fixture()
    rows: list[Row] = _rows_of(frame)
    sr = marks["zone_ready"]  # CHoCH 后第一根；原夹具在此根 high=105.4 就触到破位点
    for i in range(sr, sr + 9):
        rows[i] = (104.0, 104.9, 103.6, 104.2)  # 先横盘 9 根不触碰破位点 105.4
    touch_bar = sr + 9
    rows[touch_bar] = (104.2, 105.5, 104.0, 104.9)  # 第 10 根才上冲触及 105.5 并收在 105.4 下方
    modified = _frame_from_rows(rows)

    signals = plan_signals(modified, _override(min_gap_atr=2.0))
    assert list(np.flatnonzero(signals.entry_short)) == [touch_bar], "首次触碰破位点的那根收盘入场"

    expired = plan_signals(modified, _override(min_gap_atr=2.0, max_retest_bars=8.0))
    assert not expired.entry_short.any(), "触碰时间超过 max_retest_bars 后破位点区应已失效"


def test_sr_retest_close_back_above_broken_level_invalidates_zone() -> None:
    frame, marks = _bearish_fixture()
    rows: list[Row] = _rows_of(frame)
    p = marks["zone_ready"]
    rows[p] = (104.4, 106.2, 104.2, 105.6)  # 收盘 105.6 收回破位点 105.4 上方：支撑阻力转换失败
    modified = _frame_from_rows(rows)

    signals = plan_signals(modified, _override(min_gap_atr=2.0))
    assert not signals.entry_short.any(), "收盘收回破位点上方后该区失效，不得再等后续回踩"


@pytest.mark.parametrize(
    "case",
    ["no_sweep", "no_choch", "invalidate_before_touch", "touch_closes_above_far_edge", "retest_expired"],
)
def test_setup_invalid_or_expired_produces_no_short_entry(case: str) -> None:
    if case == "no_sweep":
        frame, _ = _bearish_fixture(sweep_high=110.2)
    elif case == "no_choch":
        # choch_close=106.2 高于 L_b≈105.4，后续也不应跌破产生同结构入场
        frame, _ = _bearish_fixture(choch_close=106.2)
    elif case == "touch_closes_above_far_edge":
        frame, _ = _bearish_fixture(retest_high=107.6, retest_close=107.2)
    else:
        base, marks = _bearish_fixture()
        rows: list[Row] = _rows_of(base)
        if case == "invalidate_before_touch":
            p = marks["retest"]
            rows[p] = (104.1, 107.6, 104.0, 107.2)  # 收盘站上 FVG 远端 106.3 → 失效且当根不入场
        else:  # retest_expired
            r = marks["retest"]
            for i in range(r, min(len(rows), r + 80)):
                rows[i] = (104.0, 104.8, 102.5, 104.0)
            rows[r + 60] = (104.0, 106.2, 103.9, 105.0)  # 第 60 根才回踩，超过默认 40 根窗口
            rows[r + 61] = (105.0, 105.3, 102.0, 103.0)
        frame = _frame_from_rows(rows)

    signals = plan_signals(frame, _override(target_rule=1.0, sr_retest=0.0))
    assert not signals.entry_short.any(), f"{case} 场景不应产生做空入场"


def test_direction_mode_switches_long_and_short() -> None:
    frame, _ = _bearish_fixture()

    short_only = plan_signals(frame, _override(direction_mode=2.0))
    both = plan_signals(frame, _override(direction_mode=0.0))
    long_only = plan_signals(frame, _override(direction_mode=1.0))

    assert np.array_equal(short_only.entry_short, both.entry_short)
    assert not long_only.entry_short.any()
    assert not long_only.entry_long.any()


def test_rsi_filters_with_controlled_rsi_series(monkeypatch: pytest.MonkeyPatch) -> None:
    frame, marks = _bearish_fixture()
    module = "chart_pattern_recognition.strategy.builtins.smc_zigzag_sweep_choch"

    def rsi_constant(value: float, override_peak: float | None = None):
        def fake(close: ArrayLike, period: int = 14) -> NDArray[np.float64]:
            del close, period
            arr = np.full(len(frame), value, dtype=np.float64)
            if override_peak is not None:
                arr[marks["s_peak"]] = override_peak
            return arr

        return fake

    # 1) RSI 中轴过滤：RSI=60（>50）时空头被 mid_filter 拦截；RSI=40（<50）时放行
    monkeypatch.setattr(f"{module}.rsi_series", rsi_constant(60.0))
    blocked_mid = plan_signals(frame, _override(rsi_mid_filter=1.0, rsi_divergence=0.0, sr_retest=0.0))
    open_mid = plan_signals(frame, _override(rsi_mid_filter=0.0, rsi_divergence=0.0, sr_retest=0.0))
    assert not blocked_mid.entry_short.any()
    assert open_mid.entry_short[marks["retest"]]

    # 2) RSI 看跌背离：扫盘极值根 RSI=60，其他位置（含池折点）RSI=50 → 高点 RSI 抬高、无背离 → 拦截
    monkeypatch.setattr(f"{module}.rsi_series", rsi_constant(50.0, override_peak=60.0))
    no_div = plan_signals(frame, _override(rsi_divergence=1.0, rsi_mid_filter=0.0, sr_retest=0.0))
    assert not no_div.entry_short.any()

    # 扫盘极值根 RSI=40，其他位置 RSI=50 → 价格新高但 RSI 更低 → 底背离（看跌）成立 → 放行
    monkeypatch.setattr(f"{module}.rsi_series", rsi_constant(50.0, override_peak=40.0))
    has_div = plan_signals(frame, _override(rsi_divergence=1.0, rsi_mid_filter=0.0, sr_retest=0.0))
    assert has_div.entry_short[marks["retest"]]

    # 3) 多头镜像：RSI=40（<50）时多头被 mid_filter 拦截；RSI=60（>50）放行
    ref = _reflect_frame(frame)
    monkeypatch.setattr(f"{module}.rsi_series", rsi_constant(40.0))
    assert not plan_signals(ref, _override(direction_mode=1.0, rsi_mid_filter=1.0, sr_retest=0.0)).entry_long.any()
    monkeypatch.setattr(f"{module}.rsi_series", rsi_constant(60.0))
    assert plan_signals(ref, _override(direction_mode=1.0, rsi_mid_filter=1.0, sr_retest=0.0)).entry_long.any()


def test_bullish_and_bearish_patterns_are_exact_mirrors() -> None:
    frame, marks = _bearish_fixture()
    reflected = _reflect_frame(frame)

    short_signals = plan_signals(frame, _override(direction_mode=2.0))
    long_signals = plan_signals(reflected, _override(direction_mode=1.0))

    np.testing.assert_array_equal(long_signals.entry_long, short_signals.entry_short)
    entry_indices = list(np.flatnonzero(short_signals.entry_short))
    assert entry_indices == [marks["zone_ready"]], f"默认参数应经破位点区在 CHoCH 后首次回踩入场，实际 {entry_indices}"
    assert not long_signals.entry_short.any()
    assert short_signals.barriers is not None and long_signals.barriers is not None
    idx = entry_indices[0]
    np.testing.assert_allclose(
        long_signals.barriers.stop[idx],
        300.0 - float(short_signals.barriers.stop[idx]),
        atol=1e-8,
    )


def test_signal_frame_is_pure_and_never_emits_simultaneous_long_short() -> None:
    frame, _ = _bearish_fixture()
    before = frame.copy(deep=True)
    params = _override()

    a = plan_signals(frame, params)
    b = plan_signals(frame, params)

    pd.testing.assert_frame_equal(frame, before)
    for left, right in (
        (a.entry_long, b.entry_long),
        (a.entry_short, b.entry_short),
        (a.exit_long, b.exit_long),
        (a.exit_short, b.exit_short),
    ):
        np.testing.assert_array_equal(left, right)
    assert not bool(np.any(a.entry_long & a.entry_short))
    assert not a.exit_long.any() and not a.exit_short.any()
    assert a.position is PositionPolicy.SINGLE


def test_truncating_frame_never_changes_past_signals_or_barriers() -> None:
    frame, marks = _bearish_fixture()
    params = _override(rsi_divergence=0.0, rsi_mid_filter=0.0)
    full = plan_signals(frame, params)

    for cut in (40, marks["choch"] + 1, marks["retest"], marks["retest"] + 1, len(frame) - 1):
        prefix = plan_signals(frame.iloc[:cut], params)
        np.testing.assert_array_equal(prefix.entry_long, full.entry_long[:cut])
        np.testing.assert_array_equal(prefix.entry_short, full.entry_short[:cut])
        assert full.barriers is not None and prefix.barriers is not None
        np.testing.assert_array_equal(prefix.barriers.stop, full.barriers.stop[:cut])
        np.testing.assert_array_equal(prefix.barriers.target, full.barriers.target[:cut])
        np.testing.assert_array_equal(prefix.barriers.deadline, full.barriers.deadline[:cut])


def test_real_cached_btc_truncation_is_causal_when_available() -> None:
    path = Path(".data/klines/spot/BTCUSDT_1h.parquet")
    if not path.exists():
        pytest.skip("本地无 BTCUSDT 1h 缓存")
    frame = (
        pd.read_parquet(path)
        .sort_values("time")
        .drop_duplicates("time")
        .reset_index(drop=True)
        .iloc[:4000]
    )
    params = param_defaults(get_strategy(STRATEGY_ID))

    full = plan_signals(frame, params)
    for cut in (500, 1333, 2500, len(frame) - 1):
        prefix = plan_signals(frame.iloc[:cut], params)
        np.testing.assert_array_equal(prefix.entry_long, full.entry_long[:cut])
        np.testing.assert_array_equal(prefix.entry_short, full.entry_short[:cut])
        assert full.barriers is not None and prefix.barriers is not None
        np.testing.assert_array_equal(prefix.barriers.stop, full.barriers.stop[:cut])
        np.testing.assert_array_equal(prefix.barriers.target, full.barriers.target[:cut])


def test_signals_survive_uniform_engine_and_static_contract() -> None:
    frame, marks = _bearish_fixture()
    instrument = Instrument(Market.SPOT, "BTCUSDT")
    strategy = get_strategy(STRATEGY_ID)
    assert isinstance(strategy, SmcZigzagSweepChochStrategy)
    signals = strategy.signals(frame, param_defaults(strategy))

    outcome = run_backtest(frame, signals, instrument, cost=CostModel())

    assert outcome.trades, "合成完整路径应在后续下跌中至少完成一笔成交"
    first = outcome.trades[0]
    assert first.entry_index == marks["zone_ready"]
    assert first.direction == -1
    assert first.exit_kind in {ExitKind.TARGET, ExitKind.STOP, ExitKind.TIMEOUT}
    assert first.risk is not None and first.risk > 0.0
    assert first.exit_kind is ExitKind.TARGET and first.r_net is not None and first.r_net > 1.5


# ---------------------------------------------------------------------------
# 注册表、前端元数据与 HTTP 契约
# ---------------------------------------------------------------------------


def test_registered_and_api_exposes_frontend_form_schema(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    strategy = get_strategy(STRATEGY_ID)
    assert isinstance(strategy, SmcZigzagSweepChochStrategy)

    frame, _ = _bearish_fixture()

    def fake_load(instrument: Instrument, request: object) -> pd.DataFrame:
        del instrument, request
        return frame

    ledger = tmp_path / "trials.jsonl"
    monkeypatch.setattr(windows, "load_backtest_frame", fake_load)
    monkeypatch.setattr(research_api, "LEDGER_PATH", ledger)
    client = TestClient(api_module.app)

    listed = client.get("/api/strategies")
    assert listed.status_code == 200
    rows = {row["id"]: row for row in listed.json()["strategies"]}
    assert STRATEGY_ID in rows, "前端添加菜单依赖 /api/strategies 自动列出策略"
    row = rows[STRATEGY_ID]
    assert row["exit_mode"] == "static"
    assert row["intervals"] == list(SUPPORTED_INTERVALS)
    param_names = [p["name"] for p in row["params"]]
    for required in (
        "zigzag_k",
        "inner_k",
        "eq_tolerance_atr",
        "require_ob_overlap",
        "sr_retest",
        "rsi_divergence",
        "target_rule",
    ):
        assert required in param_names

    # 前端任意周期可运行（前端只检查 strategy.intervals），默认展示参数能跑出成交且不写台账
    # 1h 变体：破位点区在 bar 52 收盘 104.0 入场，到对侧池 102.6 的 RR≈0.16，故 min_rr 取 0.1
    # 1M 变体：破位点区入场后 3R 目标（≈77）超出夹具后续跌幅，用 max_hold=30 保证在样本内平仓
    for interval, params in (
        ("5m", {}),
        ("30m", {"direction_mode": 2}),
        ("1h", {"target_rule": 0, "min_rr": 0.1}),
        ("1M", {"target_rule": 2, "max_hold": 30}),
    ):
        response = client.post(
            "/api/backtest",
            json={
                "market": "spot",
                "symbol": "BTCUSDT",
                "interval": interval,
                "strategy_id": STRATEGY_ID,
                "segment": "full",
                "params": params,
            },
        )
        assert response.status_code == 200, f"{interval}: {response.text}"
        body = response.json()
        assert body["strategy_id"] == STRATEGY_ID
        assert body["metrics"]["n"] >= 1, f"{interval}/{params} 应产生可绘制成交: {body['metrics']}"
        assert body["ledger"]["recorded"] is False
        for trade in body["trades"]:
            assert trade["direction"] in (1, -1)
    assert not ledger.exists(), "full 展示回测不得写入 trials.jsonl"


def test_empty_and_tiny_frames_return_valid_empty_static_signals() -> None:
    strategy = SmcZigzagSweepChochStrategy()
    for n in (0, 1, 3, 20):
        frame = _frame_from_rows([(100.0, 101.0, 99.0, 100.0)] * n)
        signals = strategy.signals(frame, {})
        assert signals.entry_long.shape == (n,)
        assert not signals.entry_long.any() and not signals.entry_short.any()
        validate_exit_mode(ExitMode.STATIC, signals)
