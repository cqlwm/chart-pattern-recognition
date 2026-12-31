"""基率池报告：把既有描述性报告适配成 `BaseRateCell` 池并写 `BASE_RATES.{md,json}`。

只读 `.data/trade-review/` 下既有报告 JSON（不重算行情、不触网），口径见
`.memory/89-base-rate-pool.md`：

- `STRUCTURE_CONTAINMENT_{market}_{interval}.json` → `structure_containment` 族：
  每 (方向 × 未来笔数) 出 3 格 —— 顺势结构 / 顺向结构（含区间方向）/ 收盘突破结构边界；
  前两者带同方向同笔数的同端点非事件折点基线，顺势结构格带品种广度。
- `CONVERGENCE_FOLLOW_STRUCTURE_{market}.json` → `convergence_follow` 族：顺势三笔。
- `CONVERGENCE_REVERSE_BREAK_{market}.json` → `convergence_reverse_break` 族：
  反向突破对侧内部顶点。
- `CONVERGENCE_BREAKOUT_{market}.json` → `convergence_breakout` 族：每个
  (周期 × 分组 × 方向 × 未来根数) 一格；基线由同周期全体 bar 的无条件 up 率按方向换算。
- `VOLUME_BREAKOUT_{market}_{interval}.json` → `volume_breakout` 族：放量 / 非放量 ×
  方向 × horizon × (同向离开 / 确认时离开)；放量格以同方向同 horizon 的非放量格为基线。
- `STRUCTURE_ATLAS_{market}_{interval}.json` → `structure_atlas` 族：只收 n ≥ min_samples
  的模式格；基线 n 为同组（锚点 × 腿数 × horizon）全部格的 n 之和，广度 = breadth / symbols，
  并带入 discovery / holdout 分段 lift。
- `SQUEEZE_MOMENTUM_{market}_{interval}.json`（仅默认口径，不带 `_bb*` / `_k*` 参数后缀）
  → `squeeze_expansion` 族：只收 `family == "squeeze_expansion"` 且达到样本门槛的格
  （挤压释放 / 持续 ≥ 8 根 × 未来 3/5/10 根，结果 ATR14 上升）；基线为源报告给出的
  同周期全体结算窗口无条件 ATR14 上升率，并带入品种广度与 discovery / holdout 分段 lift。
  方向类 4 族（release_direction / quadrant / flip / zero_cross）留在描述层，不入池。

`BASE_RATES_CHECKS_{market}.json` 是 `evaluation.base_rate_checks` 产出的核验 sidecar：
按 (周期 × 分组 × 方向 × 窗口) 给 `convergence_breakout` 族回填 `breadth`、
`leave_one_out_lift`（稀疏事件族稳健性）与 `discovery_lift / holdout_lift`（源报告缺这些），
不作为来源报告、不进 `sources`。

池只做描述性统计：不写 `evidence/`、不入 `trials.jsonl`、不做 Tier 判定、不含策略参数。
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from ..research.base_rates import (
    DEFAULT_BASE_RATE_SPEC,
    BaseRateCandidate,
    BaseRateCell,
    BaseRateError,
    BaseRateFamily,
    BaseRatePool,
    BaseRateSpec,
    BaseRateStatus,
    assert_no_strategy_fields,
    candidate_to_dict,
    pool_to_dict,
    rank_candidates,
)

__all__ = [
    "OUTPUT_STEM",
    "REVIEW_DIR",
    "CheckDiagnostics",
    "PoolBuild",
    "build_pool",
    "cells_from_convergence_breakout",
    "cells_from_convergence_follow",
    "cells_from_convergence_reverse",
    "cells_from_squeeze_expansion",
    "cells_from_structure_atlas",
    "cells_from_structure_containment",
    "cells_from_volume_breakout",
    "load_checks",
    "main",
    "render_markdown",
]

REVIEW_DIR = Path(".data/trade-review")
OUTPUT_STEM = "BASE_RATES"

_CONTAINMENT_PREFIX = "STRUCTURE_CONTAINMENT_"
_ATLAS_PREFIX = "STRUCTURE_ATLAS_"
_FOLLOW_PREFIX = "CONVERGENCE_FOLLOW_STRUCTURE_"
_REVERSE_PREFIX = "CONVERGENCE_REVERSE_BREAK_"
_CONV_BREAKOUT_PREFIX = "CONVERGENCE_BREAKOUT_"
_VOLUME_PREFIX = "VOLUME_BREAKOUT_"
_SQUEEZE_PREFIX = "SQUEEZE_MOMENTUM_"
_SQUEEZE_MARKETS = frozenset({"spot", "usdm"})
_SQUEEZE_EXPANSION_FAMILY = "squeeze_expansion"
_CHECKS_PREFIX = "BASE_RATES_CHECKS_"

_CONTAINMENT_DIRECTION_LABELS: dict[int, str] = {
    1: "上升笔包含事件",
    -1: "下降笔包含事件",
}
_GROUP_LABELS: dict[str, str] = {
    "all": "全部",
    "4pt": "4点",
    "6pt": "6点（首发）",
    "4to6": "4→6升级",
}
_CONVERGENCE_DIRECTION_LABELS: dict[str, str] = {"up": "向上", "down": "向下"}
_VOLUME_DIRECTION_LABELS: dict[int, str] = {1: "向上", -1: "向下"}
_VOLUME_GROUP_LABELS: dict[str, str] = {
    "surge": "放量突破摆动点",
    "quiet": "非放量突破摆动点",
}
_ANCHOR_LABELS: dict[str, str] = {"high": "高锚点", "low": "低锚点"}
_UNCHECKED_LABELS: dict[str, str] = {"breadth": "广度", "split": "分段"}

_OUTCOME_TREND = "顺势结构"
_OUTCOME_BROAD = "顺向结构（含区间方向）"
_OUTCOME_BREAKOUT = "收盘突破结构边界"
_OUTCOME_FOLLOW = "顺势三笔"
_OUTCOME_REVERSE = "反向突破对侧内部顶点"
_OUTCOME_CONV_BREAKOUT = "方向化收益为正"
_OUTCOME_VOLUME_LEAVE = "同向离开（方向化为正）"
_OUTCOME_VOLUME_CONFIRM = "确认时离开（方向化为正）"
_OUTCOME_ATLAS = "净位移向上（>0 ATR）"
_WINDOW_FOLLOW = "突破腿+后两笔（三笔结构）"
_WINDOW_REVERSE = "两根反向腿"

_FAMILY_TITLES: dict[BaseRateFamily, str] = {
    BaseRateFamily.STRUCTURE_CONTAINMENT: "包含结构",
    BaseRateFamily.CONVERGENCE_FOLLOW: "收敛突破 · 顺势三笔",
    BaseRateFamily.CONVERGENCE_REVERSE_BREAK: "收敛突破 · 反向突破",
    BaseRateFamily.CONVERGENCE_BREAKOUT: "收敛边界突破 · 未来窗口",
    BaseRateFamily.VOLUME_BREAKOUT: "放量突破 · 同向离开 / 确认",
    BaseRateFamily.STRUCTURE_ATLAS: "结构图谱 · 腿形模式",
    BaseRateFamily.SQUEEZE_EXPANSION: "挤压动量 · 释放后波动扩张",
}

# Markdown 里大家族（结构图谱）只列前 N 格；候选表只列前 N 个。
_LARGE_FAMILY_LIMIT = 30
_FAMILY_FULL_LIMIT = 120
_CANDIDATE_TABLE_LIMIT = 50

_TABLE_HEADER = (
    "| 市场 | 周期 | 情况 | 测量窗 | 结果 | n | 成功 | 概率 | 95% CI | 基线 | lift | 状态 |"
)
_TABLE_RULE = "| --- | --- | --- | --- | --- | ---: | ---: | ---: | --- | ---: | ---: | --- |"
_CANDIDATE_HEADER = (
    "| # | 族 | 市场 | 周期 | 情况 | 测量窗 | 结果 | n | 概率 | 基线 | lift | "
    "lift 下限 | 广度 | 留一 lift | 分段 lift（discovery / holdout） | 未核验 |"
)
_CANDIDATE_RULE = (
    "| ---: | --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |"
)


@dataclass(frozen=True, slots=True)
class PoolBuild:
    """一次建池的结果：池 + 实际读入的源报告文件名（按字典序）。"""

    pool: BaseRatePool
    sources: tuple[str, ...]


# ---------------------------------------------------------------- JSON 取值


def _require_key(data: Mapping[str, object], key: str) -> object:
    if key not in data:
        raise BaseRateError(f"源报告缺少字段 {key}")
    return data[key]


def _as_str(data: Mapping[str, object], key: str) -> str:
    value = _require_key(data, key)
    if not isinstance(value, str):
        raise BaseRateError(f"源报告字段 {key} 必须是字符串")
    return value


def _as_int(data: Mapping[str, object], key: str) -> int:
    value = _require_key(data, key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise BaseRateError(f"源报告字段 {key} 必须是整数")
    return value


def _as_optional_float(data: Mapping[str, object], key: str) -> float | None:
    value = _require_key(data, key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BaseRateError(f"源报告字段 {key} 必须是数字或 null")
    return float(value)


def _as_optional_float_if_present(
    data: Mapping[str, object], key: str
) -> float | None:
    """可选诊断字段：旧 sidecar 缺该键时按 None 处理。"""
    if key not in data:
        return None
    return _as_optional_float(data, key)


def _as_mapping(value: object, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise BaseRateError(f"源报告字段 {name} 必须是对象")
    return cast(Mapping[str, object], value)


def _as_objects(data: Mapping[str, object], key: str) -> list[object]:
    value = _require_key(data, key)
    if not isinstance(value, list):
        raise BaseRateError(f"源报告字段 {key} 必须是数组")
    return cast(list[object], value)


def _verified_rate(
    count: int,
    n: int,
    rate: float | None,
    *,
    label: str,
) -> float | None:
    """校验「计数 / n 与 rate 一致」，防止源报告把计数与比率写岔。"""
    if n == 0:
        return rate
    if rate is None:
        raise BaseRateError(f"{label} 有样本但缺 rate")
    if abs(count / n - rate) > 1e-9:
        raise BaseRateError(f"{label} 计数与 rate 不一致：{count}/{n} != {rate}")
    return rate


def _successes_from_rate(rate: float | None, n: int, *, label: str) -> int:
    """由 hit_rate 还原整数成功数；无法整除则报错。"""
    if n < 0:
        raise BaseRateError(f"{label} 的 n 不能为负")
    if n == 0:
        if rate not in (None, 0.0):
            raise BaseRateError(f"{label} 的 n=0 但 hit_rate={rate}")
        return 0
    if rate is None:
        raise BaseRateError(f"{label} 缺少 hit_rate")
    successes = round(rate * n)
    if abs(successes / n - rate) > 1e-9:
        raise BaseRateError(f"{label} 的 hit_rate 无法还原整数成功数：{rate} × {n}")
    if not 0 <= successes <= n:
        raise BaseRateError(f"{label} 还原的成功数越界：{successes}/{n}")
    return successes


# ---------------------------------------------------------------- 源报告适配


def cells_from_structure_containment(
    payload: Mapping[str, object],
    *,
    source: str,
) -> tuple[BaseRateCell, ...]:
    """把 `STRUCTURE_CONTAINMENT_{market}_{interval}.json` 转成包含结构族的格。"""
    market = _as_str(payload, "market")
    interval = _as_str(payload, "interval")

    baselines: dict[tuple[int, int], tuple[int, float | None, float | None]] = {}
    for item in _as_objects(payload, "baselines"):
        row = _as_mapping(item, "baselines 元素")
        key = (_as_int(row, "direction"), _as_int(row, "horizon"))
        baselines[key] = (
            _as_int(row, "n"),
            _as_optional_float(row, "trend_rate"),
            _as_optional_float(row, "broad_rate"),
        )

    def _baseline_pair(
        entry: tuple[int, float | None, float | None] | None,
        rate_index: int,
    ) -> tuple[int | None, float | None]:
        if entry is None:
            return (None, None)
        rate = entry[rate_index]
        return (None, None) if rate is None else (entry[0], rate)

    cells: list[BaseRateCell] = []
    for item in _as_objects(payload, "overall"):
        row = _as_mapping(item, "overall 元素")
        direction = _as_int(row, "direction")
        horizon = _as_int(row, "horizon")
        condition = _CONTAINMENT_DIRECTION_LABELS.get(direction, f"方向={direction}")
        window = f"未来{horizon}笔"
        n = _as_int(row, "n")
        base = baselines.get((direction, horizon))
        positive_symbols = _as_optional_int_field(row, "positive_symbols")
        eligible_symbols = _as_optional_int_field(row, "eligible_symbols")
        breadth = (
            positive_symbols / eligible_symbols
            if positive_symbols is not None and eligible_symbols
            else None
        )

        trend_n, trend_rate = _baseline_pair(base, 1)
        cells.append(
            BaseRateCell(
                family=BaseRateFamily.STRUCTURE_CONTAINMENT,
                market=market,
                interval=interval,
                condition=condition,
                outcome=_OUTCOME_TREND,
                window=window,
                n=n,
                successes=_as_int(row, "trend_hit"),
                baseline_n=trend_n,
                baseline_rate=trend_rate,
                breadth=breadth,
                source=source,
            )
        )
        broad_n, broad_rate = _baseline_pair(base, 2)
        cells.append(
            BaseRateCell(
                family=BaseRateFamily.STRUCTURE_CONTAINMENT,
                market=market,
                interval=interval,
                condition=condition,
                outcome=_OUTCOME_BROAD,
                window=window,
                n=n,
                successes=_as_int(row, "broad_hit"),
                baseline_n=broad_n,
                baseline_rate=broad_rate,
                source=source,
            )
        )
        cells.append(
            BaseRateCell(
                family=BaseRateFamily.STRUCTURE_CONTAINMENT,
                market=market,
                interval=interval,
                condition=condition,
                outcome=_OUTCOME_BREAKOUT,
                window=window,
                n=n,
                successes=_as_int(row, "breakout_hit"),
                source=source,
            )
        )
    return tuple(cells)


def _as_optional_int_field(data: Mapping[str, object], key: str) -> int | None:
    """源报告里的可选整数字段：缺省或 None 返回 None。"""
    if key not in data or data[key] is None:
        return None
    return _as_int(data, key)


def _convergence_cells(
    payload: Mapping[str, object],
    *,
    family: BaseRateFamily,
    window: str,
    outcome: str,
    source: str,
) -> tuple[BaseRateCell, ...]:
    market = _as_str(payload, "market")
    method = _as_mapping(_require_key(payload, "method"), "method")
    summary = _as_mapping(_require_key(method, "summary"), "summary")

    rows: list[Mapping[str, object]] = []
    for block_item in _as_objects(summary, "intervals"):
        block = _as_mapping(block_item, "intervals 元素")
        for row_item in _as_objects(block, "rows"):
            rows.append(_as_mapping(row_item, "rows 元素"))
    for row_item in _as_objects(summary, "overall"):
        rows.append(_as_mapping(row_item, "overall 元素"))

    cells: list[BaseRateCell] = []
    for row in rows:
        interval = _as_str(row, "interval")
        group = _as_str(row, "group")
        direction = _as_str(row, "direction")
        group_label = _GROUP_LABELS.get(group, group)
        direction_label = _CONVERGENCE_DIRECTION_LABELS.get(direction, direction)
        cells.append(
            BaseRateCell(
                family=family,
                market=market,
                interval=interval,
                condition=f"收敛区间突破内部首个顶点·{group_label}·{direction_label}",
                outcome=outcome,
                window=window,
                n=_as_int(row, "n"),
                successes=_as_int(row, "success"),
                source=source,
            )
        )
    return tuple(cells)


def cells_from_convergence_follow(
    payload: Mapping[str, object],
    *,
    source: str,
) -> tuple[BaseRateCell, ...]:
    """把 `CONVERGENCE_FOLLOW_STRUCTURE_{market}.json` 转成顺势三笔族。"""
    return _convergence_cells(
        payload,
        family=BaseRateFamily.CONVERGENCE_FOLLOW,
        window=_WINDOW_FOLLOW,
        outcome=_OUTCOME_FOLLOW,
        source=source,
    )


def cells_from_convergence_reverse(
    payload: Mapping[str, object],
    *,
    source: str,
) -> tuple[BaseRateCell, ...]:
    """把 `CONVERGENCE_REVERSE_BREAK_{market}.json` 转成反向突破族。"""
    return _convergence_cells(
        payload,
        family=BaseRateFamily.CONVERGENCE_REVERSE_BREAK,
        window=_WINDOW_REVERSE,
        outcome=_OUTCOME_REVERSE,
        source=source,
    )


def cells_from_convergence_breakout(
    payload: Mapping[str, object],
    *,
    source: str,
) -> tuple[BaseRateCell, ...]:
    """把 `CONVERGENCE_BREAKOUT_{market}.json` 转成收敛边界突破族。

    每个 (周期 × 分组 × 方向 × 未来根数) 一格；hit = 方向化收益 > 0。
    基线 = 同周期全体 bar 的同方向无条件命中率：向上取 `up_rate`，向下取 `1 - up_rate`。
    """
    market = _as_str(payload, "market")
    method = _as_mapping(_require_key(payload, "method"), "method")
    summary = _as_mapping(_require_key(method, "summary"), "summary")

    cells: list[BaseRateCell] = []
    for block_item in _as_objects(summary, "intervals"):
        block = _as_mapping(block_item, "intervals 元素")
        coverage = _as_mapping(_require_key(block, "coverage"), "coverage")
        interval = _as_str(coverage, "interval")
        baseline = _as_mapping(_require_key(block, "baseline"), "baseline")
        baseline_bars_n = _as_int(baseline, "n_bars")
        raw_windows = _as_mapping(
            _require_key(baseline, "windows"), "baseline.windows"
        )
        base_up_rate: dict[int, float] = {}
        for bars_key, raw_value in raw_windows.items():
            if not isinstance(raw_value, (list, tuple)):
                raise BaseRateError(f"baseline.windows[{bars_key}] 必须是二元数组")
            pair = cast(Sequence[object], raw_value)
            if len(pair) != 2:
                raise BaseRateError(f"baseline.windows[{bars_key}] 必须是二元数组")
            up_component = pair[1]
            if isinstance(up_component, bool) or not isinstance(
                up_component, (int, float)
            ):
                raise BaseRateError(f"baseline.windows[{bars_key}] up 率必须是数字")
            base_up_rate[int(bars_key)] = float(up_component)

        for row_item in _as_objects(block, "breakouts"):
            row = _as_mapping(row_item, "breakouts 元素")
            group = _as_str(row, "group")
            direction = _as_str(row, "direction")
            group_label = _GROUP_LABELS.get(group, group)
            direction_label = _CONVERGENCE_DIRECTION_LABELS.get(direction, direction)
            condition = f"收敛边界突破·{group_label}·{direction_label}"
            for win_item in _as_objects(row, "windows"):
                window_row = _as_mapping(win_item, "windows 元素")
                bars = _as_int(window_row, "bars")
                n = _as_int(window_row, "n")
                hit_rate = _as_optional_float(window_row, "hit_rate")
                successes = _successes_from_rate(
                    hit_rate, n, label=f"{interval} {condition} {bars}根"
                )
                baseline_rate: float | None = None
                up_rate = base_up_rate.get(bars)
                if up_rate is not None and baseline_bars_n > 0:
                    if direction == "up":
                        baseline_rate = up_rate
                    elif direction == "down":
                        baseline_rate = 1.0 - up_rate
                baseline_n = (
                    baseline_bars_n if baseline_rate is not None else None
                )
                cells.append(
                    BaseRateCell(
                        family=BaseRateFamily.CONVERGENCE_BREAKOUT,
                        market=market,
                        interval=interval,
                        condition=condition,
                        outcome=_OUTCOME_CONV_BREAKOUT,
                        window=f"突破后{bars}根",
                        n=n,
                        successes=successes,
                        baseline_n=baseline_n,
                        baseline_rate=baseline_rate,
                        source=source,
                    )
                )
    return tuple(cells)


def cells_from_volume_breakout(
    payload: Mapping[str, object],
    *,
    source: str,
) -> tuple[BaseRateCell, ...]:
    """把 `VOLUME_BREAKOUT_{market}_{interval}.json` 转成放量突破族。

    放量格以同方向同 horizon 的非放量（quiet）格为基线；非放量格不带基线。
    """
    market = _as_str(payload, "market")
    interval = _as_str(payload, "interval")

    quiet: dict[tuple[int, int], Mapping[str, object]] = {}
    for item in _as_objects(payload, "quiet"):
        row = _as_mapping(item, "quiet 元素")
        key = (_as_int(row, "direction"), _as_int(row, "horizon"))
        quiet[key] = row

    cells: list[BaseRateCell] = []
    for group in ("surge", "quiet"):
        group_label = _VOLUME_GROUP_LABELS[group]
        for item in _as_objects(payload, group):
            row = _as_mapping(item, f"{group} 元素")
            direction = _as_int(row, "direction")
            horizon = _as_int(row, "horizon")
            n = _as_int(row, "n")
            positive = _as_int(row, "positive")
            _verified_rate(
                positive, n, _as_optional_float(row, "positive_rate"), label=f"{group} 同向离开"
            )
            confirm_positive = _as_int(row, "confirm_positive")
            _verified_rate(
                confirm_positive,
                n,
                _as_optional_float(row, "confirm_rate"),
                label=f"{group} 确认时离开",
            )
            direction_label = _VOLUME_DIRECTION_LABELS.get(
                direction, f"方向={direction}"
            )
            condition = f"{group_label}·{direction_label}"

            base_row = quiet.get((direction, horizon)) if group == "surge" else None
            base_n: int | None = None
            base_leave: float | None = None
            base_confirm: float | None = None
            if base_row is not None:
                base_n = _as_int(base_row, "n")
                base_leave = _as_optional_float(base_row, "positive_rate")
                base_confirm = _as_optional_float(base_row, "confirm_rate")

            cells.append(
                BaseRateCell(
                    family=BaseRateFamily.VOLUME_BREAKOUT,
                    market=market,
                    interval=interval,
                    condition=condition,
                    outcome=_OUTCOME_VOLUME_LEAVE,
                    window=f"突破后第{horizon}个同向折点",
                    n=n,
                    successes=positive,
                    baseline_n=None
                    if base_leave is None or not base_n
                    else base_n,
                    baseline_rate=base_leave if base_n else None,
                    source=source,
                )
            )
            cells.append(
                BaseRateCell(
                    family=BaseRateFamily.VOLUME_BREAKOUT,
                    market=market,
                    interval=interval,
                    condition=condition,
                    outcome=_OUTCOME_VOLUME_CONFIRM,
                    window=f"第{horizon}个同向折点确认时",
                    n=n,
                    successes=confirm_positive,
                    baseline_n=None
                    if base_confirm is None or not base_n
                    else base_n,
                    baseline_rate=base_confirm if base_n else None,
                    source=source,
                )
            )
    return tuple(cells)


def cells_from_structure_atlas(
    payload: Mapping[str, object],
    *,
    source: str,
    min_samples: int = DEFAULT_BASE_RATE_SPEC.min_samples,
) -> tuple[BaseRateCell, ...]:
    """把 `STRUCTURE_ATLAS_{market}_{interval}.json` 转成结构图谱族。

    - 只收 `n >= min_samples` 的模式格（其余只参与基线聚合，不入池）；
    - 基线 n = 同 (锚点 × 腿数 × horizon) 全部格的 n 之和；逐格校验 `baseline_rate`
      等于该组 `sum(up) / sum(n)`；
    - 广度 = breadth / symbols；
    - 带入 discovery_lift / holdout_lift（源报告缺分段时可为 None）。
    """
    market = _as_str(payload, "market")
    interval = _as_str(payload, "interval")
    records = [
        _as_mapping(item, "cells 元素") for item in _as_objects(payload, "cells")
    ]

    group_n: dict[tuple[str, int, int], int] = {}
    group_up: dict[tuple[str, int, int], int] = {}
    for row in records:
        key = (
            _as_str(row, "anchor_kind"),
            _as_int(row, "leg_count"),
            _as_int(row, "horizon"),
        )
        group_n[key] = group_n.get(key, 0) + _as_int(row, "n")
        group_up[key] = group_up.get(key, 0) + _as_int(row, "up")

    cells: list[BaseRateCell] = []
    for row in records:
        n = _as_int(row, "n")
        if n < min_samples:
            continue
        anchor_kind = _as_str(row, "anchor_kind")
        leg_count = _as_int(row, "leg_count")
        horizon = _as_int(row, "horizon")
        pattern = _as_str(row, "pattern")
        key = (anchor_kind, leg_count, horizon)
        base_n = group_n[key]
        expected_base = group_up[key] / base_n
        reported_base = _as_optional_float(row, "baseline_rate")
        if reported_base is None or abs(reported_base - expected_base) > 1e-9:
            raise BaseRateError(
                f"structure_atlas 基线不一致：{pattern} {key} "
                f"reported={reported_base} expected={expected_base}"
            )
        symbols = _as_int(row, "symbols")
        breadth_count = _as_int(row, "breadth")
        breadth = breadth_count / symbols if symbols > 0 else None
        anchor_label = _ANCHOR_LABELS.get(anchor_kind, anchor_kind)
        cells.append(
            BaseRateCell(
                family=BaseRateFamily.STRUCTURE_ATLAS,
                market=market,
                interval=interval,
                condition=f"结构图谱·{anchor_label}·{leg_count}腿·{pattern}",
                outcome=_OUTCOME_ATLAS,
                window=f"未来{horizon}笔",
                n=n,
                successes=_as_int(row, "up"),
                baseline_n=base_n,
                baseline_rate=reported_base,
                breadth=breadth,
                discovery_lift=_as_optional_float(row, "discovery_lift"),
                holdout_lift=_as_optional_float(row, "holdout_lift"),
                source=source,
            )
        )
    return tuple(cells)


def cells_from_squeeze_expansion(
    payload: Mapping[str, object],
    *,
    source: str,
    min_samples: int = DEFAULT_BASE_RATE_SPEC.min_samples,
) -> tuple[BaseRateCell, ...]:
    """把 `SQUEEZE_MOMENTUM_{market}_{interval}.json` 的挤压扩张格转成基率池格。

    - 只收 `family == "squeeze_expansion"` 且 `status == "OK"`、`n >= min_samples` 的格
      （方向类 4 族留在描述层，不入池；样本不足格只报计数，也不入池）；
    - 情况 / 结果 / 测量窗沿用源报告标签（`挤压释放`、`挤压释放·持续≥8根`、`ATR14上升`、
      `未来{k}根`），并校验 `window == 未来{window_bars}根`；
    - 基线 = 源报告的同周期无条件 ATR14 上升率（`baseline_successes / baseline_n`），
      逐格校验与 `baseline_rate` 一致；
    - 广度 = `positive_symbols / eligible_symbols`（`eligible_symbols == 0` 时为 None），
      带入 `discovery_lift / holdout_lift`。
    """
    market = _as_str(payload, "market")
    interval = _as_str(payload, "interval")
    records = [
        _as_mapping(item, "cells 元素") for item in _as_objects(payload, "cells")
    ]

    cells: list[BaseRateCell] = []
    for row in records:
        if _as_str(row, "family") != _SQUEEZE_EXPANSION_FAMILY:
            continue
        if _as_str(row, "status") != "OK":
            continue
        n = _as_int(row, "n")
        if n < min_samples:
            continue
        window_bars = _as_int(row, "window_bars")
        window = _as_str(row, "window")
        if window != f"未来{window_bars}根":
            raise BaseRateError(
                f"squeeze_expansion 测量窗与 window_bars 不一致：{window} vs {window_bars}"
            )
        successes = _as_int(row, "successes")
        _verified_rate(
            successes, n, _as_optional_float(row, "rate"), label="squeeze_expansion"
        )

        baseline_n = _as_int(row, "baseline_n")
        baseline_successes = _as_int(row, "baseline_successes")
        baseline_rate = _as_optional_float(row, "baseline_rate")
        if baseline_n <= 0 or baseline_rate is None:
            raise BaseRateError("squeeze_expansion 缺基线（baseline_n 必须 > 0）")
        if abs(baseline_successes / baseline_n - baseline_rate) > 1e-9:
            raise BaseRateError(
                "squeeze_expansion 基线计数与 baseline_rate 不一致："
                f"{baseline_successes}/{baseline_n} != {baseline_rate}"
            )

        positive_symbols = _as_int(row, "positive_symbols")
        eligible_symbols = _as_int(row, "eligible_symbols")
        breadth = _as_optional_float(row, "breadth")
        if positive_symbols < 0 or not 0 <= positive_symbols <= eligible_symbols:
            raise BaseRateError("squeeze_expansion 品种计数越界")
        if eligible_symbols == 0:
            if breadth is not None:
                raise BaseRateError(
                    "squeeze_expansion 广度不可测（eligible_symbols=0）时 breadth 必须为 null"
                )
        elif breadth is None or (
            abs(breadth - positive_symbols / eligible_symbols) > 1e-9
        ):
            raise BaseRateError("squeeze_expansion 广度与品种计数不一致")

        cells.append(
            BaseRateCell(
                family=BaseRateFamily.SQUEEZE_EXPANSION,
                market=market,
                interval=interval,
                condition=_as_str(row, "condition"),
                outcome=_as_str(row, "outcome"),
                window=window,
                n=n,
                successes=successes,
                baseline_n=baseline_n,
                baseline_rate=baseline_rate,
                breadth=breadth,
                discovery_lift=_as_optional_float(row, "discovery_lift"),
                holdout_lift=_as_optional_float(row, "holdout_lift"),
                source=source,
            )
        )
    return tuple(cells)


# ---------------------------------------------------------------- 建池


def _is_squeeze_default_report(name: str) -> bool:
    """默认口径的挤压扫描报告：`SQUEEZE_MOMENTUM_{market}_{interval}.json`。

    参数敏感性 / 自定义窗口报告会追加 `_bb2` / `_k3-5` 等后缀，不能入池：
    `cell_id` 不含口径参数，默认与变体同名格会触发重复格错误。
    """
    parts = name.removesuffix(".json").split("_")
    return (
        len(parts) == 4
        and parts[0] == "SQUEEZE"
        and parts[1] == "MOMENTUM"
        and parts[2] in _SQUEEZE_MARKETS
        and bool(parts[3])
    )


def _source_kind(path: Path) -> BaseRateFamily | None:
    name = path.name
    if name.startswith(_CONTAINMENT_PREFIX):
        return BaseRateFamily.STRUCTURE_CONTAINMENT
    if name.startswith(_ATLAS_PREFIX):
        return BaseRateFamily.STRUCTURE_ATLAS
    if name.startswith(_FOLLOW_PREFIX):
        return BaseRateFamily.CONVERGENCE_FOLLOW
    if name.startswith(_REVERSE_PREFIX):
        return BaseRateFamily.CONVERGENCE_REVERSE_BREAK
    if name.startswith(_CONV_BREAKOUT_PREFIX):
        return BaseRateFamily.CONVERGENCE_BREAKOUT
    if name.startswith(_VOLUME_PREFIX):
        return BaseRateFamily.VOLUME_BREAKOUT
    if name.startswith(_SQUEEZE_PREFIX) and _is_squeeze_default_report(name):
        return BaseRateFamily.SQUEEZE_EXPANSION
    return None


def _load_payload(path: Path) -> Mapping[str, object]:
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise BaseRateError(f"{path.name} 顶层必须是 JSON 对象")
    return cast(Mapping[str, object], raw)


def _parse_source(
    kind: BaseRateFamily,
    payload: Mapping[str, object],
    *,
    source: str,
    spec: BaseRateSpec,
) -> tuple[BaseRateCell, ...]:
    if kind is BaseRateFamily.STRUCTURE_CONTAINMENT:
        return cells_from_structure_containment(payload, source=source)
    if kind is BaseRateFamily.STRUCTURE_ATLAS:
        return cells_from_structure_atlas(
            payload, source=source, min_samples=spec.min_samples
        )
    if kind is BaseRateFamily.CONVERGENCE_FOLLOW:
        return cells_from_convergence_follow(payload, source=source)
    if kind is BaseRateFamily.CONVERGENCE_REVERSE_BREAK:
        return cells_from_convergence_reverse(payload, source=source)
    if kind is BaseRateFamily.CONVERGENCE_BREAKOUT:
        return cells_from_convergence_breakout(payload, source=source)
    if kind is BaseRateFamily.SQUEEZE_EXPANSION:
        return cells_from_squeeze_expansion(
            payload, source=source, min_samples=spec.min_samples
        )
    return cells_from_volume_breakout(payload, source=source)


@dataclass(frozen=True, slots=True)
class CheckDiagnostics:
    """sidecar 回填的诊断字段；None 表示该项仍未核验。

    `n` / `hit_rate` 是核验行自己的事件集指纹：只有与池格完全一致才回填，
    否则说明 sidecar 与报告快照漂移，按未核验处理。
    """

    n: int
    hit_rate: float | None
    breadth: float | None
    leave_one_out_lift: float | None
    discovery_lift: float | None
    holdout_lift: float | None


def _checks_key(
    interval: str, group: str, direction: str, bars: int
) -> tuple[str, str, str]:
    """sidecar 原始键 → 与池格 `(interval, condition, window)` 对齐的查表键。"""
    group_label = _GROUP_LABELS.get(group, group)
    direction_label = _CONVERGENCE_DIRECTION_LABELS.get(direction, direction)
    condition = f"收敛边界突破·{group_label}·{direction_label}"
    return interval, condition, f"突破后{bars}根"


def load_checks(
    review_dir: Path = REVIEW_DIR,
) -> dict[str, dict[tuple[str, str, str], CheckDiagnostics]]:
    """读 `BASE_RATES_CHECKS_{market}.json`，返回 market → 查表键 → 诊断值。"""
    result: dict[str, dict[tuple[str, str, str], CheckDiagnostics]] = {}
    if not review_dir.exists():
        return result
    for path in sorted(review_dir.glob(f"{_CHECKS_PREFIX}*.json")):
        payload = _load_payload(path)
        market = _as_str(payload, "market")
        table: dict[tuple[str, str, str], CheckDiagnostics] = {}
        for item in _as_objects(payload, "cells"):
            row = _as_mapping(item, "cells 元素")
            key = _checks_key(
                _as_str(row, "interval"),
                _as_str(row, "group"),
                _as_str(row, "direction"),
                _as_int(row, "bars"),
            )
            table[key] = CheckDiagnostics(
                n=_as_int(row, "n"),
                hit_rate=_as_optional_float(row, "hit_rate"),
                breadth=_as_optional_float(row, "breadth"),
                leave_one_out_lift=_as_optional_float_if_present(
                    row, "leave_one_out_lift"
                ),
                discovery_lift=_as_optional_float(row, "discovery_lift"),
                holdout_lift=_as_optional_float(row, "holdout_lift"),
            )
        result[market] = table
    return result


def _apply_checks(
    cells: Sequence[BaseRateCell],
    checks: Mapping[str, Mapping[tuple[str, str, str], CheckDiagnostics]],
) -> tuple[BaseRateCell, ...]:
    """只给 `convergence_breakout` 族按查表键回填诊断字段；没有匹配的格原样保留。"""
    if not checks:
        return tuple(cells)
    patched: list[BaseRateCell] = []
    for cell in cells:
        table = checks.get(cell.market)
        diagnostics = None
        if cell.family is BaseRateFamily.CONVERGENCE_BREAKOUT and table is not None:
            diagnostics = table.get((cell.interval, cell.condition, cell.window))
        if diagnostics is None or not _checks_match_cell(cell, diagnostics):
            patched.append(cell)
            continue
        patched.append(
            replace(
                cell,
                breadth=(
                    cell.breadth if diagnostics.breadth is None else diagnostics.breadth
                ),
                leave_one_out_lift=(
                    cell.leave_one_out_lift
                    if diagnostics.leave_one_out_lift is None
                    else diagnostics.leave_one_out_lift
                ),
                discovery_lift=(
                    cell.discovery_lift
                    if diagnostics.discovery_lift is None
                    else diagnostics.discovery_lift
                ),
                holdout_lift=(
                    cell.holdout_lift
                    if diagnostics.holdout_lift is None
                    else diagnostics.holdout_lift
                ),
            )
        )
    return tuple(patched)


def _checks_match_cell(cell: BaseRateCell, diagnostics: CheckDiagnostics) -> bool:
    """核验行的事件集必须与池格一致：n 相同且命中率相同。"""
    if cell.n != diagnostics.n:
        return False
    rate = cell.rate
    if rate is None or diagnostics.hit_rate is None:
        return rate is None and diagnostics.hit_rate is None
    return abs(rate - diagnostics.hit_rate) <= 1e-9


def build_pool(
    review_dir: Path = REVIEW_DIR,
    *,
    spec: BaseRateSpec = DEFAULT_BASE_RATE_SPEC,
) -> PoolBuild:
    """扫描 `review_dir` 下已知报告 JSON 并汇总为一池；不读行情、不触网。"""
    cells: list[BaseRateCell] = []
    sources: list[str] = []
    if review_dir.exists():
        for path in sorted(review_dir.glob("*.json")):
            kind = _source_kind(path)
            if kind is None:
                continue
            payload = _load_payload(path)
            parsed = _parse_source(kind, payload, source=path.name, spec=spec)
            cells.extend(parsed)
            sources.append(path.name)
    pooled = _apply_checks(cells, load_checks(review_dir))
    return PoolBuild(
        pool=BaseRatePool(spec=spec, cells=pooled),
        sources=tuple(sources),
    )


# ---------------------------------------------------------------- 渲染


def _fmt_pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _fmt_lift(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:+.1f}pp"


def _escape_md(text: str) -> str:
    return text.replace("|", "\\|")


def _row_line(cell: BaseRateCell, *, min_samples: int) -> str:
    baseline = (
        "—"
        if cell.baseline_rate is None
        else f"{cell.baseline_rate:.1%} (n={cell.baseline_n})"
    )
    if cell.status(min_samples) is BaseRateStatus.OK:
        interval = cell.wilson
        ci = (
            "—"
            if interval is None
            else f"[{interval[0] * 100:.1f}%, {interval[1] * 100:.1f}%]"
        )
        probability = _fmt_pct(cell.rate)
        lift = _fmt_lift(cell.lift)
        status = "ok"
    else:
        probability = "—"
        ci = "—"
        lift = "—"
        status = "样本不足"
    return (
        f"| {cell.market} | {cell.interval} | {_escape_md(cell.condition)} | "
        f"{cell.window} | {cell.outcome} | {cell.n} | {cell.successes} | "
        f"{probability} | {ci} | {baseline} | {lift} | {status} |"
    )


def _candidate_line(index: int, candidate: BaseRateCandidate) -> str:
    cell = candidate.cell
    split = (
        "—"
        if cell.discovery_lift is None and cell.holdout_lift is None
        else f"{_fmt_lift(cell.discovery_lift)} / {_fmt_lift(cell.holdout_lift)}"
    )
    unchecked = (
        "、".join(_UNCHECKED_LABELS.get(key, key) for key in candidate.unchecked)
        if candidate.unchecked
        else "—"
    )
    return (
        f"| {index} | {cell.family.value} | {cell.market} | {cell.interval} | "
        f"{_escape_md(cell.condition)} | {cell.window} | {cell.outcome} | {cell.n} | "
        f"{_fmt_pct(cell.rate)} | {_fmt_pct(cell.baseline_rate)} | "
        f"{_fmt_lift(cell.lift)} | {_fmt_lift(candidate.lift_ci_low)} | "
        f"{_fmt_pct(cell.breadth)} | {_fmt_lift(cell.leave_one_out_lift)} | "
        f"{split} | {unchecked} |"
    )


def _top_by_lift_ci(cells: Sequence[BaseRateCell], limit: int) -> list[BaseRateCell]:
    def _key(cell: BaseRateCell) -> tuple[float, int, str]:
        interval = cell.lift_ci()
        low = interval[0] if interval is not None else -math.inf
        return (-low, -cell.n, cell.cell_id)

    return sorted(cells, key=_key)[:limit]


def render_markdown(pool: BaseRatePool, *, generated_at: datetime) -> str:
    """渲染基率池 Markdown：口径 → 候选 → 按 family 分组（大家族截断）。"""
    sorted_cells = pool.sorted_cells()
    sources = sorted({cell.source for cell in sorted_cells if cell.source})
    source_text = "、".join(f"`{name}`" for name in sources) if sources else "（无）"
    ok_count = len(pool.ok_cells())
    insufficient_count = len(sorted_cells) - ok_count
    candidates = rank_candidates(pool)

    lines: list[str] = []
    lines.append(f"# 基率池（{pool.spec.version}）")
    lines.append("")
    lines.append(
        f"> 生成时间：{generated_at.strftime('%Y-%m-%d %H:%M UTC')} ｜ 来源：{source_text}"
    )
    lines.append(
        "> 契约：`research/base_rates.py`（`.memory/89-base-rate-pool.md`）；"
        "描述性统计，不构成策略证据；不写 `evidence/`、不入 `trials.jsonl`、不做 Tier 判定。"
    )
    lines.append("")
    lines.append("## 口径")
    lines.append("")
    lines.append(
        "- 一格 = 情况 × 结果 × 测量窗；概率 = successes / n，95% CI 为 Wilson 区间。"
    )
    lines.append(
        "- 基线 = 同族同口径的对照频率（包含结构：同方向 × 笔数的同端点非事件折点；"
        "收敛边界突破：同周期全体 bar 同方向无条件命中率；放量突破：同方向同 horizon 的非放量格；"
        "结构图谱：同锚点 × 腿数 × horizon 无条件 up 率；"
        "挤压动量：同周期全体结算窗口的无条件 ATR14 上升率）；lift = 概率 − 基线率，"
        "lift 95% 区间为两比例差的正态近似（描述性）。"
    )
    lines.append(
        "- 测量窗（window）只描述结果的观测范围，不是策略持有期。"
    )
    lines.append(
        f"- 池不含止损 / 目标 / 持有期 / 成本 / 仓位；n < {pool.spec.min_samples} 标"
        "「样本不足」，只报计数，不给概率 / CI / lift。"
    )
    lines.append(
        f"- 共 {len(sorted_cells)} 格：达到门槛 {ok_count} 格，样本不足 {insufficient_count} 格；"
        f"候选 {len(candidates)} 个。"
    )

    lines.append("")
    lines.append("## 候选（lift 95% 下限 > 0，按下限降序）")
    lines.append("")
    lines.append(
        f"> 判据：n ≥ {pool.spec.min_samples}；有同口径基线且 lift 的 Wald 95% 下限 > 0；"
        "广度 ≥ 50%（已知时）；广度不可测的稀疏格改用「留一品种 lift > 0」替代核验"
        "（breadth 已知时以 breadth 为准；两者都缺才记未核验）；"
        "discovery / holdout 分段 lift 同为正（已知时）。"
        "未核验 = 源报告缺该项数据（不代表通过）。候选只是「值得写预注册」的雷达项，"
        "不是信号，不构成策略证据。"
    )
    if not candidates:
        lines.append("")
        lines.append("当前无候选（0 个）。")
    else:
        lines.append("")
        lines.append(_CANDIDATE_HEADER)
        lines.append(_CANDIDATE_RULE)
        for index, candidate in enumerate(
            candidates[:_CANDIDATE_TABLE_LIMIT], start=1
        ):
            lines.append(_candidate_line(index, candidate))
        if len(candidates) > _CANDIDATE_TABLE_LIMIT:
            lines.append("")
            lines.append(
                f"（共 {len(candidates)} 个候选，仅列前 {_CANDIDATE_TABLE_LIMIT} 个；"
                "全部见 JSON `candidates`。）"
            )

    for family in BaseRateFamily:
        cells = [cell for cell in sorted_cells if cell.family is family]
        if not cells:
            continue
        lines.append("")
        lines.append(f"## {_FAMILY_TITLES[family]}（{family.value}）")
        lines.append("")
        if len(cells) > _FAMILY_FULL_LIMIT:
            shown = _top_by_lift_ci(cells, _LARGE_FAMILY_LIMIT)
            lines.append(
                f"> 本族共 {len(cells)} 格，仅列 lift 下限最高的前 {len(shown)} 格；"
                "全部格见 JSON `cells`。"
            )
            lines.append("")
        else:
            shown = cells
        lines.append(_TABLE_HEADER)
        lines.append(_TABLE_RULE)
        for cell in shown:
            lines.append(_row_line(cell, min_samples=pool.spec.min_samples))

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- CLI


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="基率池：读 trade-review 既有报告 JSON 汇总 BASE_RATES.md/.json"
    )
    parser.add_argument("--review-dir", type=Path, default=REVIEW_DIR)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="默认写到 --review-dir 同目录",
    )
    parser.add_argument("--stem", default=OUTPUT_STEM)
    args = parser.parse_args(argv)

    review_dir = Path(args.review_dir)
    output_dir = (
        Path(args.output_dir) if args.output_dir is not None else review_dir
    )
    build = build_pool(review_dir)
    if not build.pool.cells:
        print(f"未在 {review_dir} 找到可汇总的报告 JSON")
        return 1

    now = datetime.now(tz=UTC)
    document = pool_to_dict(build.pool, generated_at=now)
    candidates = rank_candidates(build.pool)
    document["candidates"] = [candidate_to_dict(item) for item in candidates]
    assert_no_strategy_fields(document)
    markdown = render_markdown(build.pool, generated_at=now)

    output_dir.mkdir(parents=True, exist_ok=True)
    stem = str(args.stem)
    md_path = output_dir / f"{stem}.md"
    json_path = output_dir / f"{stem}.json"
    _atomic_write(md_path, markdown)
    _atomic_write(
        json_path,
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    ok_count = len(build.pool.ok_cells())
    print(
        f"基率池 {len(build.pool.cells)} 格（达到门槛 {ok_count} 格，候选 {len(candidates)} 个）"
        f"：{', '.join(build.sources)}"
    )
    print(f"已写入 {md_path} 与 {json_path}")
    return 0


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    raise SystemExit(main())