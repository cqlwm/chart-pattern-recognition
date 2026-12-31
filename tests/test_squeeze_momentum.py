"""Squeeze Momentum 叶子模块测试：原语口径、Pine 参考实现对照、warmup、三态、边界、因果性与入参纯净。

口径的「标准答案」是 LazyBear 的 Pine 脚本（SQZMOM_LB）逐行直译出来的朴素循环
`_pine_reference`；本模块的向量化实现必须与它在容差内一致。冻结参数口径：

- BB：中轨 = SMA(close, bb_length)，偏移 = kc_mult × 总体标准差（除以 N；原 Pine 脚本
  实际把 `multKC` 用作 BB 偏移，`bb_mult` 默认 1.5 与之对齐，显式传参可覆写）；
- KC：中轨 = SMA(close, kc_length)，半宽 = kc_mult × SMA(range, kc_length)，range 默认 TR；
- 动量：mixed midpoint 偏离序列的 kc_length 根线性回归在当根的取值；
- 三态：BB 完全在 KC 内 → ON，完全在外 → OFF，其余（含 warmup）→ NONE。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple

import numpy as np
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.core.indicators import (
    linear_regression_value,
    rolling_max,
    rolling_min,
    rolling_stdev,
    simple_moving_average,
    true_range,
)
from chart_pattern_recognition.core.squeeze_momentum import (
    SqueezeMomentum,
    SqueezeState,
    bollinger_bands,
    classify_squeeze,
    keltner_bands,
    squeeze_momentum,
    squeeze_momentum_value,
)


class _Expected(NamedTuple):
    """Pine 参照实现的输出，字段顺序与 `SqueezeMomentum` 一致。"""

    bb_lower: NDArray[np.float64]
    bb_upper: NDArray[np.float64]
    kc_lower: NDArray[np.float64]
    kc_upper: NDArray[np.float64]
    momentum: NDArray[np.float64]
    state: NDArray[np.int8]


def _walk(
    n: int = 160, seed: int = 5
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    rng = np.random.default_rng(seed)
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.5, n))
    high = close + rng.uniform(0.05, 0.4, n)
    low = close - rng.uniform(0.05, 0.4, n)
    return high, low, close


def _pine_reference(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    *,
    bb_length: int,
    kc_length: int,
    kc_mult: float,
    use_true_range: bool = True,
    bb_mult: float | None = None,
) -> _Expected:
    """把 LazyBear 的 Pine 脚本逐行直译成朴素循环，作为口径对照的参照实现。

    原脚本 `dev = multKC * stdev(...)`；只有显式传 `bb_mult` 时才用参数本义覆写。
    """
    size = close.shape[0]

    def sma(series: NDArray[np.float64], period: int) -> NDArray[np.float64]:
        out = np.full(size, np.nan, dtype=np.float64)
        for i in range(period - 1, size):
            out[i] = float(np.sum(series[i - period + 1 : i + 1])) / period
        return out

    def stdev(series: NDArray[np.float64], period: int) -> NDArray[np.float64]:
        out = np.full(size, np.nan, dtype=np.float64)
        for i in range(period - 1, size):
            window = series[i - period + 1 : i + 1]
            mean = float(np.sum(window)) / period
            out[i] = float(np.sqrt(np.sum((window - mean) ** 2) / period))
        return out

    def roll(
        series: NDArray[np.float64],
        period: int,
        reducer: Callable[[NDArray[np.float64]], float],
    ) -> NDArray[np.float64]:
        out = np.full(size, np.nan, dtype=np.float64)
        for i in range(period - 1, size):
            out[i] = reducer(series[i - period + 1 : i + 1])
        return out

    tr = np.empty(size, dtype=np.float64)
    tr[0] = high[0] - low[0]
    for i in range(1, size):
        tr[i] = max(
            high[i] - low[i],
            abs(close[i - 1] - high[i]),
            abs(close[i - 1] - low[i]),
        )

    basis = sma(close, bb_length)
    effective_bb_mult = kc_mult if bb_mult is None else bb_mult
    dev = effective_bb_mult * stdev(close, bb_length)
    bb_upper = basis + dev
    bb_lower = basis - dev

    middle_kc = sma(close, kc_length)
    span = tr if use_true_range else high - low
    range_ma = sma(span, kc_length)
    kc_upper = middle_kc + range_ma * kc_mult
    kc_lower = middle_kc - range_ma * kc_mult

    highest = roll(high, kc_length, np.max)
    lowest = roll(low, kc_length, np.min)
    reference = ((highest + lowest) / 2.0 + middle_kc) / 2.0
    deviation = close - reference

    t = np.arange(kc_length, dtype=np.float64)
    centered = t - (kc_length - 1) / 2.0
    denom = float(np.sum(centered * centered))
    momentum = np.full(size, np.nan, dtype=np.float64)
    for i in range(kc_length - 1, size):
        window = deviation[i - kc_length + 1 : i + 1]
        if not bool(np.isfinite(window).all()):
            continue
        mean = float(np.mean(window))
        slope = float(np.sum((window - mean) * centered)) / denom
        momentum[i] = mean + slope * (kc_length - 1) / 2.0

    state = np.zeros(size, dtype=np.int8)
    for i in range(size):
        if not (
            np.isfinite(bb_lower[i])
            and np.isfinite(bb_upper[i])
            and np.isfinite(kc_lower[i])
            and np.isfinite(kc_upper[i])
        ):
            continue
        if bb_lower[i] > kc_lower[i] and bb_upper[i] < kc_upper[i]:
            state[i] = int(SqueezeState.ON)
        elif bb_lower[i] < kc_lower[i] and bb_upper[i] > kc_upper[i]:
            state[i] = int(SqueezeState.OFF)
    return _Expected(bb_lower, bb_upper, kc_lower, kc_upper, momentum, state)


# ------------------------------------------------------------ 原语 ----
def test_simple_moving_average_warmup_and_window_mean() -> None:
    values = np.array([1.0, 2.0, 3.0, 4.0])

    got = simple_moving_average(values, 2)

    assert np.isnan(got[0]), "前 period - 1 根必须是 NaN warmup"
    assert got[1] == 1.5 and got[2] == 2.5 and got[3] == 3.5, f"窗口均值不对：{got}"
    assert bool(np.isnan(simple_moving_average(values, 5)).all()), (
        "样本不足 period 根时全 NaN"
    )


def test_rolling_stdev_is_population_std() -> None:
    values = np.array([1.0, 2.0, 3.0, 4.0])

    got = rolling_stdev(values, 2)

    assert np.isnan(got[0]), "前 period - 1 根必须是 NaN warmup"
    # 窗口 [1,2]：均值 1.5，平方偏差均值 (0.25 + 0.25) / 2 = 0.25 → 0.5
    assert got[1] == 0.5 and got[2] == 0.5 and got[3] == 0.5, (
        f"总体标准差（除以 N）应为 0.5，实际 {got}"
    )
    three = rolling_stdev(values, 3)
    # 窗口 [1,2,3]：均值 2，方差 (1+0+1)/3 → sqrt(2/3)
    assert three[2] == pytest.approx(np.sqrt(2.0 / 3.0)), (
        f"总体标准差口径应为除以 N，实际 {three[2]!r}"
    )


def test_rolling_extremes_match_trailing_window() -> None:
    values = np.array([3.0, 1.0, 4.0, 1.0, 5.0])

    high = rolling_max(values, 2)
    low = rolling_min(values, 2)

    assert np.isnan(high[0]) and np.isnan(low[0])
    assert np.array_equal(high[1:], np.array([3.0, 4.0, 4.0, 5.0])), (
        f"滚动最大不对：{high}"
    )
    assert np.array_equal(low[1:], np.array([1.0, 1.0, 1.0, 1.0])), (
        f"滚动最小不对：{low}"
    )


def test_linear_regression_value_hand_computed() -> None:
    # 线性序列 [1,2,3] 的拟合线在当前根取值 3；窗口 [2,3,4] 取 4
    linear = linear_regression_value(np.array([1.0, 2.0, 3.0, 4.0]), 3)
    assert bool(np.isnan(linear[:2]).all()), "前 period - 1 根必须是 NaN warmup"
    assert linear[2] == pytest.approx(3.0) and linear[3] == pytest.approx(4.0), (
        f"线性序列的回归端点应等于末值，实际 {linear}"
    )

    # 对称序列 [0,1,0]：均值 1/3，斜率 0 → 端点 1/3
    symmetric = linear_regression_value(np.array([0.0, 1.0, 0.0]), 3)
    assert symmetric[2] == pytest.approx(1.0 / 3.0), (
        f"对称序列斜率应为 0，端点等于均值 1/3，实际 {symmetric[2]!r}"
    )

    # [0,1,1]：均值 2/3，x_centered=(-1,0,1)，斜率 (0*(-1)+1*0+1*1)/2=0.5 → 端点 2/3+0.5
    tilted = linear_regression_value(np.array([0.0, 1.0, 1.0]), 3)
    assert tilted[2] == pytest.approx(2.0 / 3.0 + 0.5), (
        f"[0,1,1] 的回归端点应为 7/6，实际 {tilted[2]!r}"
    )


def test_linear_regression_value_period_one_returns_copy() -> None:
    values = np.array([1.0, 2.0, 3.0])

    got = linear_regression_value(values, 1)

    assert np.array_equal(got, values), "period=1 的回归值应等于输入本身"
    got[0] = 99.0
    assert values[0] == 1.0, "返回值必须是副本，不得与输入共享内存"


def test_true_range_first_bar_and_gap() -> None:
    high = np.array([10.0, 20.0, 20.0])
    low = np.array([9.0, 18.0, 18.0])
    close = np.array([9.5, 19.0, 19.0])

    tr = true_range(high, low, close)

    assert tr[0] == 1.0, f"第 0 根没有前收，TR 退化为 high - low，实际 {tr[0]!r}"
    assert tr[1] == 10.5, f"跳空应计入昨收距离，实际 {tr[1]!r}"
    assert tr[2] == 2.0, f"无跳空时退化为 high - low，实际 {tr[2]!r}"


@pytest.mark.parametrize(
    "func",
    [
        simple_moving_average,
        rolling_stdev,
        rolling_max,
        rolling_min,
        linear_regression_value,
    ],
)
def test_primitives_reject_non_positive_period(
    func: Callable[[NDArray[np.float64], int], NDArray[np.float64]],
) -> None:
    values = np.array([1.0, 2.0, 3.0])

    with pytest.raises(ValueError, match="period 必须为正"):
        func(values, 0)
    with pytest.raises(ValueError, match="period 必须为正"):
        func(values, -3)


def test_primitives_empty_input_returns_empty_array() -> None:
    empty = np.asarray([], dtype=np.float64)

    for func in (
        simple_moving_average,
        rolling_stdev,
        rolling_max,
        rolling_min,
        linear_regression_value,
    ):
        got = func(empty, 3)
        assert got.shape == (0,), f"{func.__name__} 空输入应返回空数组，实际 {got.shape}"

    assert true_range(empty, empty, empty).shape == (0,), "true_range 空输入应返回空数组"


# --------------------------------------------------------- 布林带 ----
def test_bollinger_bands_hand_computed() -> None:
    close = np.array([1.0, 2.0, 3.0, 4.0])

    lower, upper = bollinger_bands(close, length=2, mult=2.0)

    assert np.isnan(lower[0]) and np.isnan(upper[0]), "warmup 区为 NaN"
    # [1,2]：中轨 1.5，偏移 2 × 0.5 = 1.0 → 0.5 / 2.5
    assert lower[1:] == pytest.approx(np.array([0.5, 1.5, 2.5]))
    assert upper[1:] == pytest.approx(np.array([2.5, 3.5, 4.5]))


def test_bollinger_bands_mult_scales_width_only() -> None:
    close = np.array([1.0, 3.0, 2.0, 5.0, 4.0])

    narrow_lower, narrow_upper = bollinger_bands(close, length=3, mult=1.5)
    wide_lower, wide_upper = bollinger_bands(close, length=3, mult=2.0)

    assert bool(np.array_equal(np.isnan(narrow_lower), np.isnan(wide_lower))), (
        "倍数不应改变 warmup 位置"
    )
    assert np.all(wide_upper[2:] > narrow_upper[2:])
    assert np.all(wide_lower[2:] < narrow_lower[2:])


# --------------------------------------------------------- 肯特纳 ----
def test_keltner_bands_hand_computed_true_range_and_high_low() -> None:
    # 跳空：close 1→9，high/low 也跟着跳；TR 计入昨收距离，high-low 不计
    high = np.array([2.0, 10.0, 10.0])
    low = np.array([0.0, 8.0, 8.0])
    close = np.array([1.0, 9.0, 9.0])

    # TR = [2, 9, 2]；[TR]_2：i1=(2+9)/2=5.5，i2=(9+2)/2=5.5
    lower, upper = keltner_bands(high, low, close, length=2, mult=1.5)

    assert np.isnan(lower[0]) and np.isnan(upper[0]), "warmup 区为 NaN"
    assert lower[1:] == pytest.approx(np.array([-3.25, 0.75]))
    assert upper[1:] == pytest.approx(np.array([13.25, 17.25]))

    # high-low = 2 恒等；[2,2] 均值 2 → 半宽 3
    plain_lower, plain_upper = keltner_bands(
        high, low, close, length=2, mult=1.5, use_true_range=False
    )
    assert plain_lower[1:] == pytest.approx(np.array([2.0, 6.0]))
    assert plain_upper[1:] == pytest.approx(np.array([8.0, 12.0]))


# --------------------------------------------------------- 三态 ----
def test_classify_squeeze_three_states_boundary_and_nan() -> None:
    bb_lower = np.array([np.nan, 101.0, 95.0, 100.0, 99.0, np.nan, 95.0])
    bb_upper = np.array([np.nan, 105.0, 115.0, 115.0, 105.0, 105.0, 115.0])
    kc_lower = np.array([np.nan, 99.0, 99.0, 99.0, 99.0, 99.0, 99.0])
    kc_upper = np.array([np.nan, 109.0, 109.0, 109.0, 109.0, 109.0, 109.0])

    state = classify_squeeze(bb_lower, bb_upper, kc_lower, kc_upper)

    assert state.dtype == np.int8, f"state 必须用 int8 编码，实际 {state.dtype}"
    expected = np.array(
        [
            SqueezeState.NONE,  # 全 NaN → 不可判定
            SqueezeState.ON,  # BB 完全在 KC 内
            SqueezeState.OFF,  # BB 完全在 KC 外
            SqueezeState.NONE,  # 部分重叠：下轨在里、上轨在外
            SqueezeState.NONE,  # 边界相等不算 ON/OFF
            SqueezeState.NONE,  # 有一个轨道 NaN
            SqueezeState.OFF,  # 完全在外
        ],
        dtype=np.int8,
    )
    assert np.array_equal(state, expected), f"三态判定不对：{state} vs {expected}"


def test_classify_squeeze_empty_input_returns_empty_int8() -> None:
    empty = np.asarray([], dtype=np.float64)

    state = classify_squeeze(empty, empty, empty, empty)

    assert state.shape == (0,) and state.dtype == np.int8, (
        f"空输入应返回空 int8 数组，实际 {state.shape}/{state.dtype}"
    )


def test_classify_squeeze_rejects_bad_input() -> None:
    ones = np.asarray([1.0, 2.0])

    with pytest.raises(ValueError, match="长度必须一致"):
        classify_squeeze(ones, ones, ones, ones[:-1])
    with pytest.raises(ValueError, match="必须是一维序列"):
        classify_squeeze(np.ones((2, 2)), ones, ones, ones)
    with pytest.raises(ValueError, match="含无穷值"):
        classify_squeeze(
            np.asarray([np.inf, 1.0]), ones, ones, ones
        )


# ------------------------------------------------------- 回归动量 ----
def test_squeeze_momentum_value_hand_computed_linear_and_curved() -> None:
    # 线性上涨：每个窗口的偏离恒为 1 → 回归端点 1，首个有效值在 index 4
    linear = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    linear_value = squeeze_momentum_value(linear, linear, linear, length=3)
    assert bool(np.isnan(linear_value[:4]).all()), "首个有效值应在 index = 2×length - 2"
    assert linear_value[4] == pytest.approx(1.0), (
        f"线性序列偏离恒为 1，回归端点应为 1，实际 {linear_value[4]!r}"
    )

    # 阶梯 [1,1,1,4,4]：偏离 = [nan,nan,0,1.75,1.25] → 回归端点 1.625
    curved = np.array([1.0, 1.0, 1.0, 4.0, 4.0])
    curved_value = squeeze_momentum_value(curved, curved, curved, length=3)
    assert curved_value[4] == pytest.approx(1.625), (
        f"阶梯序列的回归端点应为 1.625，实际 {curved_value[4]!r}"
    )


# --------------------------------------------------------- 汇总 ----
def test_squeeze_momentum_warmup_positions() -> None:
    high, low, close = _walk(160, seed=3)

    result = squeeze_momentum(
        high, low, close, bb_length=10, bb_mult=2.0, kc_length=15, kc_mult=1.5
    )

    assert result.momentum.shape == (160,), "输出必须与输入等长"
    assert bool(np.isnan(result.bb_lower[:9]).all()), "BB 前 bb_length - 1 根为 NaN"
    assert bool(np.isfinite(result.bb_lower[9:]).all()), "BB warmup 之后必须有限"
    assert bool(np.isnan(result.kc_lower[:14]).all()), "KC 前 kc_length - 1 根为 NaN"
    assert bool(np.isfinite(result.kc_lower[14:]).all()), "KC warmup 之后必须有限"
    assert bool(np.isnan(result.momentum[:28]).all()), "动量前 2×kc_length - 2 根为 NaN"
    assert bool(np.isfinite(result.momentum[28:]).all()), "动量 warmup 之后必须有限"
    assert bool(np.all(result.state[:14] == SqueezeState.NONE)), (
        "两条轨道任一未就绪的 bar 必须归 NONE"
    )


@pytest.mark.parametrize(
    "bb_length,bb_mult,kc_length,kc_mult,use_true_range",
    [
        pytest.param(20, 1.5, 20, 1.5, True, id="defaults"),
        pytest.param(20, 1.5, 20, 1.5, False, id="high-low-range"),
        pytest.param(10, 1.5, 30, 1.5, True, id="mixed-lengths"),
        pytest.param(20, 2.0, 20, 1.5, True, id="explicit-bb-mult-override"),
    ],
)
def test_squeeze_momentum_matches_pine_reference(
    bb_length: int,
    bb_mult: float,
    kc_length: int,
    kc_mult: float,
    use_true_range: bool,
) -> None:
    high, low, close = _walk(150, seed=9)
    expected = _pine_reference(
        high,
        low,
        close,
        bb_length=bb_length,
        kc_length=kc_length,
        kc_mult=kc_mult,
        use_true_range=use_true_range,
        bb_mult=bb_mult,
    )

    result = squeeze_momentum(
        high,
        low,
        close,
        bb_length=bb_length,
        bb_mult=bb_mult,
        kc_length=kc_length,
        kc_mult=kc_mult,
        use_true_range=use_true_range,
    )

    pairs: list[tuple[str, NDArray[np.float64], NDArray[np.float64]]] = [
        ("bb_lower", result.bb_lower, expected.bb_lower),
        ("bb_upper", result.bb_upper, expected.bb_upper),
        ("kc_lower", result.kc_lower, expected.kc_lower),
        ("kc_upper", result.kc_upper, expected.kc_upper),
        ("momentum", result.momentum, expected.momentum),
    ]
    for label, got, want in pairs:
        assert got.shape == want.shape, f"{label}: 长度不一致"
        np.testing.assert_allclose(
            got,
            want,
            rtol=1e-9,
            atol=1e-9,
            equal_nan=True,
            err_msg=f"{label} 与 Pine 参照实现不一致",
        )
    assert np.array_equal(result.state, expected.state), (
        "三态与 Pine 参照实现不一致"
    )


def test_default_bb_mult_matches_literal_pine_script() -> None:
    """原脚本把 BB 偏移写成 kc_mult × stdev；默认 bb_mult=1.5 必须逐值对齐。"""
    high, low, close = _walk(120, seed=21)

    default = squeeze_momentum(high, low, close)
    pine = squeeze_momentum(high, low, close, bb_mult=1.5, kc_mult=1.5)
    wide = squeeze_momentum(high, low, close, bb_mult=2.0, kc_mult=1.5)
    literal = _pine_reference(
        high, low, close, bb_length=20, kc_length=20, kc_mult=1.5
    )

    np.testing.assert_allclose(default.bb_lower, literal.bb_lower, equal_nan=True)
    np.testing.assert_allclose(default.bb_upper, literal.bb_upper, equal_nan=True)
    assert np.array_equal(default.momentum, pine.momentum, equal_nan=True), (
        "默认参数必须逐值复现原 Pine 脚本"
    )
    assert np.array_equal(default.bb_lower, pine.bb_lower, equal_nan=True)
    assert np.array_equal(default.bb_upper, pine.bb_upper, equal_nan=True)
    assert np.array_equal(default.state, pine.state), "默认状态必须与原 Pine 一致"
    valid = np.isfinite(pine.bb_upper)
    assert bool(np.all(wide.bb_upper[valid] > pine.bb_upper[valid])), (
        "显式 bb_mult=2.0 带宽必须严格宽于默认的 1.5 倍"
    )
    assert bool(np.all(wide.bb_lower[valid] < pine.bb_lower[valid])), (
        "显式 bb_mult=2.0 下轨必须严格低于默认的 1.5 倍"
    )


def test_flat_market_is_squeeze_on_with_zero_momentum() -> None:
    """完全横盘：BB 退化成一条线（在 KC 内）→ ON；偏离恒 0 → 动量恒 0。"""
    n = 80
    close = np.full(n, 100.0, dtype=np.float64)
    high = np.full(n, 101.0, dtype=np.float64)
    low = np.full(n, 99.0, dtype=np.float64)

    result = squeeze_momentum(high, low, close)

    assert bool(np.all(result.momentum[38:] == 0.0)), (
        f"横盘时动量必须恒为 0，实际范围 "
        f"[{float(np.nanmin(result.momentum)):.3e}, {float(np.nanmax(result.momentum)):.3e}]"
    )
    assert bool(np.all(result.state[:19] == SqueezeState.NONE)), "warmup 区必须是 NONE"
    assert bool(np.all(result.state[19:] == SqueezeState.ON)), (
        "横盘时 BB 退化为一条线、完全落在 KC 内，19 根之后必须恒为 ON"
    )


def test_steady_trend_is_squeeze_off() -> None:
    """稳步单边上涨：收盘价离散度远大于平均波幅，BB 完全包住 KC → OFF。"""
    n = 80
    close = 100.0 + np.arange(n, dtype=np.float64)
    high = close + 0.1
    low = close - 0.1

    result = squeeze_momentum(high, low, close)

    assert bool(np.all(result.state[:19] == SqueezeState.NONE)), "warmup 区必须是 NONE"
    assert bool(np.all(result.state[19:] == SqueezeState.OFF)), (
        "单边趋势里 BB 半宽（1.5×stdev≈8.7）远大于 KC 半宽（1.5×1.1=1.65），必须恒为 OFF，"
        f"实际状态集合 {np.unique(result.state[19:])}"
    )
    assert bool(np.all(result.momentum[38:] > 0.0)), "单边上涨的动量必须为正"


def test_state_is_consistent_with_bands_on_random_walk() -> None:
    high, low, close = _walk(200, seed=13)
    result = squeeze_momentum(high, low, close)

    valid = (
        np.isfinite(result.bb_lower)
        & np.isfinite(result.bb_upper)
        & np.isfinite(result.kc_lower)
        & np.isfinite(result.kc_upper)
    )
    squeeze_on = valid & (result.bb_lower > result.kc_lower) & (
        result.bb_upper < result.kc_upper
    )
    squeeze_off = valid & (result.bb_lower < result.kc_lower) & (
        result.bb_upper > result.kc_upper
    )
    expected = np.zeros(close.shape, dtype=np.int8)
    expected[squeeze_on] = int(SqueezeState.ON)
    expected[squeeze_off] = int(SqueezeState.OFF)

    assert np.array_equal(result.state, expected), "state 必须与四条轨道满足的谓词逐 bar 一致"
    assert bool(np.all(result.state[~valid] == SqueezeState.NONE)), (
        "任一轨道未就绪的 bar 必须归 NONE"
    )


# ------------------------------------------------- 因果性与入参纯净 ----
def _assert_prefix_identical(
    before: SqueezeMomentum, after: SqueezeMomentum, cut: int
) -> None:
    fields: list[tuple[str, NDArray[np.float64], NDArray[np.float64]]] = [
        ("momentum", before.momentum, after.momentum),
        ("bb_lower", before.bb_lower, after.bb_lower),
        ("bb_upper", before.bb_upper, after.bb_upper),
        ("kc_lower", before.kc_lower, after.kc_lower),
        ("kc_upper", before.kc_upper, after.kc_upper),
    ]
    for label, head, tail in fields:
        assert np.array_equal(head[:cut], tail[:cut], equal_nan=True), (
            f"{label} 前 {cut} 根被未来数据改变：必须严格因果"
        )
    assert np.array_equal(before.state[:cut], after.state[:cut]), (
        f"state 前 {cut} 根被未来数据改变：必须严格因果"
    )


def test_is_causal_future_change_does_not_affect_past() -> None:
    high, low, close = _walk(160, seed=4)
    before = squeeze_momentum(high, low, close)

    poisoned_high = high.copy()
    poisoned_low = low.copy()
    poisoned_close = close.copy()
    poisoned_high[100:] *= 10.0
    poisoned_low[100:] /= 10.0
    poisoned_close[100:] += 50.0
    after = squeeze_momentum(poisoned_high, poisoned_low, poisoned_close)

    _assert_prefix_identical(before, after, 100)


def test_does_not_mutate_inputs() -> None:
    high, low, close = _walk(80, seed=6)
    copies = (high.copy(), low.copy(), close.copy())

    squeeze_momentum(high, low, close)

    assert np.array_equal(high, copies[0]), "high 入参不得被修改"
    assert np.array_equal(low, copies[1]), "low 入参不得被修改"
    assert np.array_equal(close, copies[2]), "close 入参不得被修改"


# ------------------------------------------------- 空值 / 短样本 / 校验 ----
def test_empty_input_returns_empty_arrays() -> None:
    empty = np.asarray([], dtype=np.float64)

    result = squeeze_momentum(empty, empty, empty)

    assert result.momentum.shape == (0,), "空输入应返回空动量数组"
    assert result.state.shape == (0,) and result.state.dtype == np.int8, (
        "空输入应返回空 int8 状态数组"
    )
    for band in (result.bb_lower, result.bb_upper, result.kc_lower, result.kc_upper):
        assert band.shape == (0,), "空输入应返回等长空轨道数组"


def test_input_shorter_than_warmup_is_all_nan_and_none() -> None:
    high, low, close = _walk(10, seed=8)

    result = squeeze_momentum(high, low, close)

    for label, array in (
        ("momentum", result.momentum),
        ("bb_lower", result.bb_lower),
        ("bb_upper", result.bb_upper),
        ("kc_lower", result.kc_lower),
        ("kc_upper", result.kc_upper),
    ):
        assert bool(np.isnan(array).all()), f"样本不足时 {label} 必须全 NaN"
    assert bool(np.all(result.state == SqueezeState.NONE)), "样本不足时 state 必须全 NONE"


def test_raises_when_lengths_differ() -> None:
    high, low, close = _walk(60, seed=2)

    with pytest.raises(ValueError, match="长度必须一致"):
        squeeze_momentum(high, low, close[:-1])
    with pytest.raises(ValueError, match="长度必须一致"):
        keltner_bands(high, low[:-1], close)
    with pytest.raises(ValueError, match="长度必须一致"):
        squeeze_momentum_value(high, low, close[:-1])


def test_raises_on_non_finite_input() -> None:
    high, low, close = _walk(60, seed=2)
    poisoned = close.copy()
    poisoned[10] = np.nan

    with pytest.raises(ValueError, match="含非有限值"):
        squeeze_momentum(high, low, poisoned)
    with pytest.raises(ValueError, match="含非有限值"):
        bollinger_bands(poisoned)
    with pytest.raises(ValueError, match="含非有限值"):
        squeeze_momentum_value(high, low, poisoned)


def test_raises_on_non_one_dimensional_input() -> None:
    high, low, close = _walk(60, seed=2)

    with pytest.raises(ValueError, match="必须是一维序列"):
        squeeze_momentum(high[:, None], low[:, None], close[:, None])


@pytest.mark.parametrize(
    "bb_length,kc_length,bb_mult,kc_mult",
    [
        pytest.param(0, 20, 2.0, 1.5, id="bb-length-zero"),
        pytest.param(-5, 20, 2.0, 1.5, id="bb-length-negative"),
        pytest.param(20, 0, 2.0, 1.5, id="kc-length-zero"),
        pytest.param(20, -1, 2.0, 1.5, id="kc-length-negative"),
        pytest.param(20, 20, 0.0, 1.5, id="bb-mult-zero"),
        pytest.param(20, 20, -1.0, 1.5, id="bb-mult-negative"),
        pytest.param(20, 20, float("nan"), 1.5, id="bb-mult-nan"),
        pytest.param(20, 20, 2.0, 0.0, id="kc-mult-zero"),
        pytest.param(20, 20, 2.0, -2.0, id="kc-mult-negative"),
        pytest.param(20, 20, 2.0, float("inf"), id="kc-mult-inf"),
    ],
)
def test_raises_on_invalid_parameters(
    bb_length: int,
    kc_length: int,
    bb_mult: float,
    kc_mult: float,
) -> None:
    high, low, close = _walk(60, seed=2)

    with pytest.raises(ValueError, match="必须为"):
        squeeze_momentum(
            high,
            low,
            close,
            bb_length=bb_length,
            bb_mult=bb_mult,
            kc_length=kc_length,
            kc_mult=kc_mult,
        )


def test_band_helpers_reject_invalid_parameters() -> None:
    close = np.array([1.0, 2.0, 3.0, 4.0])
    high = close + 0.5
    low = close - 0.5

    with pytest.raises(ValueError, match="length 必须为正"):
        bollinger_bands(close, length=0)
    with pytest.raises(ValueError, match="mult 必须为有限正数"):
        bollinger_bands(close, mult=0.0)
    with pytest.raises(ValueError, match="length 必须为正"):
        keltner_bands(high, low, close, length=0)
    with pytest.raises(ValueError, match="mult 必须为有限正数"):
        keltner_bands(high, low, close, mult=-1.0)
    with pytest.raises(ValueError, match="必须为正"):
        squeeze_momentum_value(high, low, close, length=0)
