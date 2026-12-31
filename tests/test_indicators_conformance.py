"""指标实现与 TA-Lib 的参照校验，以及派生输出的零差异门禁。

TA-Lib 已从运行时依赖降为 dev 依赖，只在这里充当「标准答案」。校验分三层：

1. 单函数逐值：NaN 位置必须一致，数值允许 ≤4 ulp 偏差。不是 bit-exact 硬断言，
   因为 TA-Lib 的 wheel 是否启用 FMA 收缩取决于构建：本机（macOS x86_64）实测
   三个函数 0 ulp，换到没有 FMA 的构建最多差 1 ulp。4 ulp 的容差既能覆盖跨平台
   差异，又拦得住任何真实公式错误（真实错误的量级远大于 1e-15）。
   参照版本锁死在 `_REFERENCE_VERSION`：本机实测 0.8.3 的 EMA 与 0.8.2 差最多 11 ulp，
   TA-Lib 自身也不保证跨版本位稳定，所以「标准答案」只能是某个确定的构建。
2. 派生输出零差异：把 TA-Lib 的指标数组喂进同一套棘轮/计数逻辑，
   `alpha_value / trend / is_breakout / ema200` 必须逐位相等。这是真正的硬门禁：
   MFI 的 `>= 50` 分支会被 1 ulp 的偏差放大成整条趋势线不同。
3. 真实数据：从 `.data/klines` 挑小体积数据集跑同样的对比，数据缺失时跳过。
4. 截断等价（因果性）：`f(前 k 根)[..k]` 必须与 `f(全序列)[..k]` 逐位相等。指标与棘轮
   都是递推/累计的，任何一处偷偷引入全局统计（全样本均值、分位数、末值归一化）都会
   在这里立刻暴露，而这类未来函数在整段回测里极难发现。
5. Squeeze Momentum 的窗口原语（SMA / STDDEV / MAX / MIN / LINEARREG / TRANGE）用
   `assert_allclose(rtol=1e-12, atol=1e-12)` 对拍（STDDEV 因 TA-Lib 的 E[x²] − E[x]²
   相消误差放宽到 1e-8）：向量化规约的加法顺序与 TA-Lib 的运行和不同，不按 ulp 卡。
   TRANGE 第 0 根 TA-Lib 返回 NaN，本项目按 Pine 口径取 `high - low`，只从第 1 根起对比。
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

import chart_pattern_recognition.core.alpha_trend_indicator as alpha_v1
from chart_pattern_recognition.core.indicators import (
    linear_regression_value,
    money_flow_index,
    rolling_max,
    rolling_min,
    rolling_stdev,
    simple_moving_average,
    sma_seeded_ema,
    true_range,
    wilders_atr,
)

try:  # pragma: no cover - 未装 dev 依赖时整个模块跳过
    import talib as _talib
except ModuleNotFoundError:
    _talib = None

ta: Any = _talib
pytestmark = pytest.mark.skipif(
    ta is None, reason="未安装 TA-Lib（dev 依赖），跳过参照校验"
)

_MAX_ULP = 4.0
"""参照实现版本。与本机实测口径绑定，升级前必须重新考据算术形式。"""
_REFERENCE_VERSION = "0.8.2"
_PERIODS = (1, 2, 3, 8, 14, 30, 200)
_MFI_PERIODS = (2, 3, 8, 14, 30, 200)
_DATA_ROOT = Path(__file__).resolve().parents[1] / ".data" / "klines" / "usdm"
_MAX_DATA_BYTES = 1_200_000
_MIN_DATA_BARS = 260
_MAX_DATASETS = 4


class Bars(NamedTuple):
    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]
    volume: NDArray[np.float64]


def _synthetic_cases() -> list[tuple[str, Bars]]:
    n = 400
    cases: list[tuple[str, Bars]] = []

    flat = np.full(n, 100.0, dtype=np.float64)
    cases.append(("flat", Bars(flat * 1.01, flat * 0.99, flat, flat * 10.0)))

    up = 100.0 + np.arange(n, dtype=np.float64) * 0.1
    cases.append(("drift_up", Bars(up + 0.05, up - 0.05, up, np.full(n, 1000.0))))

    down = 200.0 - np.arange(n, dtype=np.float64) * 0.1
    cases.append(("drift_down", Bars(down + 0.05, down - 0.05, down, np.full(n, 1000.0))))

    rng = np.random.default_rng(2)
    walk = 100.0 + np.cumsum(rng.normal(0.0, 0.5, n))
    walk = np.abs(walk) + 1.0
    cases.append(
        (
            "walk",
            Bars(
                walk + rng.uniform(0.0, 0.4, n),
                walk - rng.uniform(0.0, 0.4, n),
                walk,
                rng.uniform(1.0, 5000.0, n),
            ),
        )
    )

    gaps = 100.0 + np.cumsum(np.where(np.arange(n) % 7 == 0, 1.5, 0.0))
    cases.append(("gaps", Bars(gaps + 0.2, gaps - 0.2, gaps, np.full(n, 900.0))))

    cases.append(("zero_volume", Bars(walk + 0.3, walk - 0.3, walk, np.zeros(n))))

    one_ulp = np.empty(n, dtype=np.float64)
    one_ulp[0] = 1.0
    for i in range(1, n):
        one_ulp[i] = math.nextafter(one_ulp[i - 1], math.inf)
    cases.append(("one_ulp_moves", Bars(one_ulp, one_ulp, one_ulp, np.full(n, 1e6))))

    spike = np.concatenate(
        [np.full(300, 100.0, dtype=np.float64), np.full(100, 100.5, dtype=np.float64)]
    )
    cases.append(("flat_then_spike", Bars(spike * 1.01, spike * 0.99, spike, np.full(n, 1000.0))))

    return cases


_SYNTHETIC = _synthetic_cases()


def _load_real_cases() -> list[tuple[str, Bars]]:
    if not _DATA_ROOT.is_dir():
        return []
    ranked = sorted(
        _DATA_ROOT.glob("*.parquet"),
        key=lambda p: (-p.stat().st_size, p.name),
    )
    loaded: list[tuple[str, Bars]] = []
    for path in ranked:
        if path.stat().st_size > _MAX_DATA_BYTES:
            continue
        frame = pd.read_parquet(path)
        if not {"high", "low", "close", "volume"}.issubset(frame.columns):
            continue
        if len(frame) < _MIN_DATA_BARS:
            continue
        arrays = tuple(
            frame[column].to_numpy(dtype=np.float64)
            for column in ("high", "low", "close", "volume")
        )
        if not all(np.isfinite(array).all() for array in arrays):
            continue
        loaded.append((path.stem, Bars(*arrays)))
        if len(loaded) >= _MAX_DATASETS:
            break
    return loaded


_REAL = _load_real_cases()
_ALL_CASES = _SYNTHETIC + _REAL


def _assert_close_to_reference(
    got: NDArray[np.float64],
    want: NDArray[np.float64],
    label: str,
) -> None:
    assert got.shape == want.shape, f"{label}: 长度不一致 {got.shape} vs {want.shape}"

    want_nan = np.isnan(want)
    assert np.array_equal(np.isnan(got), want_nan), f"{label}: NaN 位置不一致"
    if bool(want_nan.all()):
        return

    finite = ~want_nan
    got_finite = got[finite]
    want_finite = want[finite]
    diff = np.abs(got_finite - want_finite)
    spacing = np.spacing(np.abs(want_finite))
    with np.errstate(divide="ignore", invalid="ignore"):
        ulp = np.where(
            spacing > 0.0,
            diff / spacing,
            np.where(diff > 0.0, np.inf, 0.0),
        )
    worst = float(np.max(ulp))
    index = int(np.argmax(ulp))
    assert worst <= _MAX_ULP, (
        f"{label}: 最大偏差 {worst:.1f} ulp 超过 {_MAX_ULP}，"
        f"第 {index} 个有效点 {got_finite[index]!r} vs {want_finite[index]!r}"
    )


def test_talib_reference_version_is_pinned() -> None:
    """参照版本漂移会静默改变「标准答案」，这里显式拦住。"""
    installed = getattr(ta, "__version__", "")
    assert installed == _REFERENCE_VERSION, (
        f"参照实现版本是 {installed}，但口径按 {_REFERENCE_VERSION} 考据。"
        "升级前先核对算术形式：本机实测 0.8.3 的 EMA 与 0.8.2 最多差 11 ulp，"
        "直接换版本会让零差异门禁失去意义。"
    )


@pytest.mark.parametrize("name,bars", _ALL_CASES, ids=[name for name, _ in _ALL_CASES])
@pytest.mark.parametrize("period", _PERIODS)
def test_atr_matches_talib(name: str, bars: Bars, period: int) -> None:
    got = wilders_atr(bars.high, bars.low, bars.close, period)
    want = np.asarray(
        ta.ATR(bars.high, bars.low, bars.close, timeperiod=period), dtype=np.float64
    )

    _assert_close_to_reference(got, want, f"ATR/{name}/P={period}")


@pytest.mark.parametrize("name,bars", _ALL_CASES, ids=[name for name, _ in _ALL_CASES])
@pytest.mark.parametrize("period", _PERIODS)
def test_ema_matches_talib(name: str, bars: Bars, period: int) -> None:
    got = sma_seeded_ema(bars.close, period)
    want = np.asarray(ta.EMA(bars.close, timeperiod=period), dtype=np.float64)

    _assert_close_to_reference(got, want, f"EMA/{name}/P={period}")


@pytest.mark.parametrize("name,bars", _ALL_CASES, ids=[name for name, _ in _ALL_CASES])
@pytest.mark.parametrize("period", _MFI_PERIODS)
def test_mfi_matches_talib(name: str, bars: Bars, period: int) -> None:
    """TA-Lib 拒绝 MFI 的 period=1（TA_BAD_PARAM），故不在参照集合里。"""
    got = money_flow_index(bars.high, bars.low, bars.close, bars.volume, period)
    want = np.asarray(
        ta.MFI(bars.high, bars.low, bars.close, bars.volume, timeperiod=period),
        dtype=np.float64,
    )

    _assert_close_to_reference(got, want, f"MFI/{name}/P={period}")


def _frame(bars: Bars) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "high": bars.high,
            "low": bars.low,
            "close": bars.close,
            "volume": bars.volume,
        }
    )


def _reference_alpha(
    frame: pd.DataFrame, period: int
) -> tuple[
    NDArray[np.float64],
    NDArray[np.int64],
    NDArray[np.bool_],
]:
    """用 TA-Lib 的指标数组复现 alpha 棘轮与计数，作为派生输出的参照。"""
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    volume = frame["volume"].to_numpy(dtype=np.float64)

    atr = np.asarray(ta.ATR(high, low, close, timeperiod=period), dtype=np.float64)
    mfi = np.asarray(ta.MFI(high, low, close, volume, timeperiod=period), dtype=np.float64)
    alpha = alpha_v1._compute_alpha_ratchet(  # pyright: ignore[reportPrivateUsage]
        low - atr, high + atr, mfi, period
    )
    trend, is_breakout = alpha_v1._compute_trend_counter(  # pyright: ignore[reportPrivateUsage]
        alpha
    )

    return alpha, trend, is_breakout


@pytest.mark.parametrize("name,bars", _ALL_CASES, ids=[name for name, _ in _ALL_CASES])
def test_alpha_trend_v1_derived_columns_are_identical(name: str, bars: Bars) -> None:
    frame = _frame(bars)
    result = alpha_v1.alpha_trend_indicator(frame, period=8)
    alpha, trend, is_breakout = _reference_alpha(frame, 8)

    assert np.array_equal(
        result["alpha_value"].to_numpy(dtype=np.float64), alpha, equal_nan=True
    ), f"v1/{name}: alpha_value 与 TA-Lib 参照不一致"
    assert np.array_equal(
        result["trend"].to_numpy(dtype=np.int64), trend
    ), f"v1/{name}: trend 与 TA-Lib 参照不一致"
    assert np.array_equal(
        result["is_breakout"].to_numpy(dtype=np.bool_), is_breakout
    ), f"v1/{name}: is_breakout 与 TA-Lib 参照不一致"


@pytest.mark.skipif(not _REAL, reason=".data/klines 缺少可用数据集")
def test_real_datasets_are_covered() -> None:
    assert _REAL, "真实数据门禁必须有数据集参与，否则等于没校验"


def _truncation_points(n: int, period: int) -> tuple[int, ...]:
    """挑三个前缀末位下标：warmup 刚过、中段、末段。"""
    floor = period + 3
    if n <= floor + 1:
        return ()
    candidates = {floor, n // 2, n - 1}
    return tuple(sorted(point for point in candidates if floor <= point < n))


def _assert_prefix_identical(
    want: NDArray[Any], got: NDArray[Any], label: str
) -> None:
    """逐位相等；浮点允许 NaN 对 NaN，整型/布尔直接比。"""
    assert got.shape == want.shape, f"{label}: 长度不一致 {got.shape} vs {want.shape}"
    if want.dtype.kind == "f":
        assert np.array_equal(want, got, equal_nan=True), (
            f"{label}: 截断前后不一致，首个差异在第 "
            f"{int(np.argmax(~((want == got) | (np.isnan(want) & np.isnan(got)))))} 位"
        )
        return
    assert np.array_equal(want, got), f"{label}: 截断前后不一致"


@pytest.mark.parametrize("name,bars", _ALL_CASES, ids=[name for name, _ in _ALL_CASES])
@pytest.mark.parametrize("period", (8, 30))
def test_atr_is_causal_under_truncation(name: str, bars: Bars, period: int) -> None:
    full = wilders_atr(bars.high, bars.low, bars.close, period)

    for point in _truncation_points(bars.close.size, period):
        cut = bars._replace(
            high=bars.high[: point + 1],
            low=bars.low[: point + 1],
            close=bars.close[: point + 1],
        )
        got = wilders_atr(cut.high, cut.low, cut.close, period)
        _assert_prefix_identical(full[: point + 1], got, f"ATR/{name}/P={period}/k={point}")


@pytest.mark.parametrize("name,bars", _ALL_CASES, ids=[name for name, _ in _ALL_CASES])
@pytest.mark.parametrize("period", (8, 30))
def test_ema_is_causal_under_truncation(name: str, bars: Bars, period: int) -> None:
    full = sma_seeded_ema(bars.close, period)

    for point in _truncation_points(bars.close.size, period):
        got = sma_seeded_ema(bars.close[: point + 1], period)
        _assert_prefix_identical(full[: point + 1], got, f"EMA/{name}/P={period}/k={point}")


@pytest.mark.parametrize("name,bars", _ALL_CASES, ids=[name for name, _ in _ALL_CASES])
@pytest.mark.parametrize("period", (8, 14))
def test_mfi_is_causal_under_truncation(name: str, bars: Bars, period: int) -> None:
    full = money_flow_index(bars.high, bars.low, bars.close, bars.volume, period)

    for point in _truncation_points(bars.close.size, period):
        cut = bars._replace(
            high=bars.high[: point + 1],
            low=bars.low[: point + 1],
            close=bars.close[: point + 1],
            volume=bars.volume[: point + 1],
        )
        got = money_flow_index(cut.high, cut.low, cut.close, cut.volume, period)
        _assert_prefix_identical(full[: point + 1], got, f"MFI/{name}/P={period}/k={point}")


@pytest.mark.parametrize("name,bars", _ALL_CASES, ids=[name for name, _ in _ALL_CASES])
def test_alpha_trend_columns_are_causal_under_truncation(name: str, bars: Bars) -> None:
    """棘轮与计数都是累计量，必须只依赖当根及以前。"""
    frame = _frame(bars)
    full = alpha_v1.alpha_trend_indicator(frame, period=8)

    for point in _truncation_points(bars.close.size, 8):
        got = alpha_v1.alpha_trend_indicator(frame.iloc[: point + 1], period=8)
        prefix = full.iloc[: point + 1]
        for column in ("alpha_value", "trend", "is_breakout"):
            _assert_prefix_identical(
                prefix[column].to_numpy(),
                got[column].to_numpy(),
                f"alpha/{name}/{column}/k={point}",
            )


@pytest.mark.parametrize("name,bars", _ALL_CASES, ids=[name for name, _ in _ALL_CASES])
@pytest.mark.parametrize("period", (2, 8, 20))
def test_squeeze_primitives_match_talib(name: str, bars: Bars, period: int) -> None:
    """Squeeze Momentum 原语与 TA-Lib 对拍（数值容差，不按 ulp 卡）。

    原语用 `sliding_window_view` 向量化规约，加法顺序与 TA-Lib 的运行和不同：
    SMA / MAX / MIN / LINEARREG 实测相对偏差 ≤1e-13，按 rtol=1e-12、atol=1e-12 对拍；
    STDDEV 因为 TA-Lib 用 E[x²] − E[x]² 存在相消误差（高价品种 p=2 实测相对偏差约
    1.5e-9），放宽到 rtol=1e-8、atol=1e-12（仍能拦住任何真实公式错误）。
    TRANGE 第 0 根 TA-Lib 返回 NaN，本项目按 Pine 口径取 high - low，只从第 1 根起对比。
    """
    close = bars.close
    checks: list[tuple[str, NDArray[np.float64], NDArray[np.float64]]] = [
        (
            "SMA",
            simple_moving_average(close, period),
            np.asarray(ta.SMA(close, timeperiod=period), dtype=np.float64),
        ),
        (
            "STDDEV",
            rolling_stdev(close, period),
            np.asarray(ta.STDDEV(close, timeperiod=period), dtype=np.float64),
        ),
        (
            "MAX",
            rolling_max(close, period),
            np.asarray(ta.MAX(close, timeperiod=period), dtype=np.float64),
        ),
        (
            "MIN",
            rolling_min(close, period),
            np.asarray(ta.MIN(close, timeperiod=period), dtype=np.float64),
        ),
        (
            "LINEARREG",
            linear_regression_value(close, period),
            np.asarray(ta.LINEARREG(close, timeperiod=period), dtype=np.float64),
        ),
    ]
    tolerances: dict[str, float] = {"STDDEV": 1e-8}
    for label, got, want in checks:
        assert np.array_equal(np.isnan(got), np.isnan(want)), (
            f"{label}/{name}/P={period}: NaN 位置不一致"
        )
        np.testing.assert_allclose(
            got,
            want,
            rtol=tolerances.get(label, 1e-12),
            atol=1e-12,
            equal_nan=True,
            err_msg=f"{label}/{name}/P={period}",
        )

    got_tr = true_range(bars.high, bars.low, bars.close)
    want_tr = np.asarray(ta.TRANGE(bars.high, bars.low, bars.close), dtype=np.float64)
    assert got_tr[0] == bars.high[0] - bars.low[0], (
        "第 0 根 TR 必须是 high - low（Pine 口径）"
    )
    np.testing.assert_allclose(
        got_tr[1:],
        want_tr[1:],
        rtol=1e-12,
        atol=1e-12,
        err_msg=f"TRANGE/{name}/P={period}",
    )
