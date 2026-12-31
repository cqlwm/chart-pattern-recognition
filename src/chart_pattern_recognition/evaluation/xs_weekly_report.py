"""横截面周频动量竖切（xs-weekly-momentum-v1）。

预注册见 `.memory/87-preregistration-xs-weekly-momentum.md`；
横截面研究域契约见 `.memory/86-cross-section-domain.md`。

只做一件事：在 `coin-panel-v1` 的 100 COIN 4h 宽面板上，每 42 根（7d）
不重叠调仓，按过去 7d 收益做多 top 10%（赢家）、做空 bottom 10%（输家），
等权美元中性，每腿 14bp 往返；按入场时间分 train（<2024-01-01）/ holdout，
holdout 净价差用时间块 bootstrap CI 与三态判据决定 SURVIVES / KILLED / INSUFFICIENT。

只读 `.data/panels/` 与 `.data/funding/`；写 `.data/trade-review/XS_WEEKLY_MOMENTUM.md/.json`、
`evidence/xs_weekly_momentum.json`，追加 `evidence/trials.jsonl`（幂等）。
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..core.evidence_tier import EvidenceTier
from ..core.instruments import Market
from ..research.evidence import (
    EvidenceFile,
    EvidenceRecord,
    save_evidence,
    spec_hash_of,
)
from ..research.ledger import DEFAULT_FAMILY_BUDGET, TrialLedger, TrialRecord
from ..research.stats import block_bootstrap_ci, block_bootstrap_p
from .coin_panel_report import Panel, eligibility
from .coin_xs_report import load_panel, rebalance_indices
from .setup_registry import bh_adjust

__all__ = [
    "FAMILY",
    "FUNDING_DIR",
    "HYPOTHESIS_ID",
    "OUTPUT_DIR",
    "SCHEMA",
    "SPEC_VERSION",
    "FundingDiagnostic",
    "FundingRates",
    "PeriodResult",
    "SegmentStats",
    "Verdict",
    "VerdictState",
    "WeeklyXsReport",
    "WeeklyXsSpec",
    "YearResult",
    "append_trial",
    "build_evidence",
    "decide",
    "fingerprint",
    "funding_diagnostic",
    "load_funding_cache",
    "main",
    "render_markdown",
    "spec_payload",
    "tier_for_state",
    "trial_params",
    "weekly_cross_section",
    "write_report",
]

SCHEMA = "xs-weekly-momentum-v1"
SPEC_VERSION = "xs-weekly-momentum-v1"
FAMILY = "xs-weekly-momentum"
HYPOTHESIS_ID = "R-XS-WEEKLY-MOMENTUM-001"
FAMILY_BUDGET = DEFAULT_FAMILY_BUDGET
MIN_SEGMENT_PERIODS = 100
HOLDOUT_MIN_POSITIVE_YEARS = 2

PANEL_DIR = Path(".data/panels")
FUNDING_DIR = Path(".data/funding")
OUTPUT_DIR = Path(".data/trade-review")
EVIDENCE_DIR = Path("evidence")
TRIALS_PATH = EVIDENCE_DIR / "trials.jsonl"
OUTPUT_STEM = "XS_WEEKLY_MOMENTUM"
EVIDENCE_STEM = "xs_weekly_momentum"

_FUNDING_SLACK_S = 8 * 3600


class VerdictState(StrEnum):
    """三态判定；与 47 号总纲的 SURVIVES / KILLED / INSUFFICIENT 对应。"""

    SURVIVES = "SURVIVES"
    KILLED = "KILLED"
    INSUFFICIENT = "INSUFFICIENT"


@dataclass(frozen=True, slots=True)
class WeeklyXsSpec:
    """冻结的周频横截面动量规则；改动任一参数即新版本。"""

    every_bars: int = 42
    lookback: int = 42
    hold: int = 42
    min_per_side: int = 5
    quantile: float = 0.10
    cost_per_leg: float = 0.0014
    block_days: int = 30
    split_ts: int = 1_704_067_200  # 2024-01-01T00:00:00Z
    n_boot: int = 2000
    seed: int = 7
    control_draws: int = 20

    def __post_init__(self) -> None:
        for name in (
            "every_bars",
            "lookback",
            "hold",
            "min_per_side",
            "block_days",
            "n_boot",
            "control_draws",
        ):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} 必须 >= 1")
        if not 0.0 < self.quantile < 0.5:
            raise ValueError(f"quantile 必须在 (0,0.5)，实际 {self.quantile}")
        if self.cost_per_leg < 0.0:
            raise ValueError(f"cost_per_leg 不能为负，实际 {self.cost_per_leg}")
        if self.hold > self.every_bars:
            raise ValueError("持有期不得大于调仓间隔（必须不重叠）")
        if self.split_ts <= 0:
            raise ValueError("split_ts 必须为正")


@dataclass(frozen=True, slots=True)
class PeriodResult:
    """一个 7d 调仓期的多空结果。"""

    time: int
    segment: str
    n_eligible: int
    long_n: int
    short_n: int
    long_return: float
    short_return: float
    gross: float
    net: float
    control_net: float
    excess: float


@dataclass(frozen=True, slots=True)
class YearResult:
    """按 UTC 日历年的汇总；只用于稳定性描述。"""

    year: int
    periods: int
    mean_gross: float
    mean_net: float
    mean_excess: float
    mean_long: float
    mean_short: float


@dataclass(frozen=True, slots=True)
class SegmentStats:
    """一段（全样本 / train / holdout）的期级统计。"""

    n: int
    mean_gross: float
    mean_net: float
    ci_low: float
    ci_high: float
    mean_control: float
    mean_excess: float
    t_stat: float
    win_rate: float
    mean_long: float
    mean_short: float
    avg_eligible: float
    p_value: float


@dataclass(frozen=True, slots=True)
class Verdict:
    """三态结论与理由。"""

    state: VerdictState
    reason: str


@dataclass(frozen=True, slots=True)
class FundingRates:
    """单品种资金费结算序列（秒级时间戳；正数 = 多头付费）。"""

    symbol: str
    times: NDArray[np.int64]
    rates: NDArray[np.float64]

    def window_sum(self, entry_time: int, exit_time: int) -> float:
        """(entry_time, exit_time] 内的资金费之和；正数 = 持有者支出。"""
        if exit_time <= entry_time or self.times.size == 0:
            return 0.0
        mask = (self.times > entry_time) & (self.times <= exit_time)
        return float(self.rates[mask].sum())

    def covers(
        self,
        entry_time: int,
        exit_time: int,
        *,
        slack_s: int = _FUNDING_SLACK_S,
    ) -> bool:
        """序列首尾是否覆盖持有窗口（允许 8h 结算间隔的松弛）。"""
        if self.times.size == 0:
            return False
        return (
            int(self.times[0]) <= entry_time + slack_s
            and int(self.times[-1]) >= exit_time - slack_s
        )


@dataclass(frozen=True, slots=True)
class FundingDiagnostic:
    """资金费覆盖子集上的描述性敏感度；不参与判定。"""

    n_symbols: int
    n_periods: int
    mean_gross: float
    mean_funding: float
    mean_net_cost: float
    mean_net_funding: float
    ci_low: float
    ci_high: float


@dataclass(frozen=True, slots=True)
class WeeklyXsReport:
    """周频横截面动量竖切的完整产物。"""

    spec: WeeklyXsSpec
    data_start: str
    data_end: str
    n_periods: int
    all: SegmentStats
    train: SegmentStats
    holdout: SegmentStats
    yearly: tuple[YearResult, ...]
    periods: tuple[PeriodResult, ...]
    verdict: Verdict
    funding: FundingDiagnostic | None
    generated_at: str


def spec_payload(spec: WeeklyXsSpec) -> dict[str, object]:
    """规范化载荷；与 `.memory/87-...` 冻结的指纹一一对应。"""
    return {
        "version": SPEC_VERSION,
        "family": FAMILY,
        "market": "usdm",
        "panel": "coin-4h-100",
        "every_bars": spec.every_bars,
        "lookback": spec.lookback,
        "hold": spec.hold,
        "min_per_side": spec.min_per_side,
        "quantile": spec.quantile,
        "direction": "momentum",
        "weighting": "equal",
        "dollar_neutral": True,
        "cost_per_leg": spec.cost_per_leg,
        "split_ts": spec.split_ts,
        "block_days": spec.block_days,
        "n_boot": spec.n_boot,
        "seed": spec.seed,
        "control_draws": spec.control_draws,
        "min_segment_periods": MIN_SEGMENT_PERIODS,
        "holdout_min_positive_years": HOLDOUT_MIN_POSITIVE_YEARS,
    }


def fingerprint(spec: WeeklyXsSpec | None = None) -> str:
    """规则指纹：`spec_hash_of` 的 16 位哈希。"""
    return spec_hash_of(spec_payload(spec or WeeklyXsSpec()))


def tier_for_state(state: VerdictState) -> EvidenceTier:
    """三态 → 证据 Tier；SURVIVES 只是线索 C，绝不是 A/B。"""
    if state is VerdictState.SURVIVES:
        return EvidenceTier.C
    if state is VerdictState.KILLED:
        return EvidenceTier.REJECTED
    return EvidenceTier.INSUFFICIENT


def weekly_cross_section(
    panel: Panel,
    mask: NDArray[np.bool_],
    *,
    spec: WeeklyXsSpec | None = None,
    funding: Mapping[str, FundingRates] | None = None,
) -> WeeklyXsReport:
    """做多过去 7d 赢家、做空输家；每 42 根不重叠调仓。"""
    rule = spec or WeeklyXsSpec()
    if mask.shape != panel.close.shape:
        raise ValueError(f"mask 形状 {mask.shape} 与 close {panel.close.shape} 不一致")
    periods: list[PeriodResult] = []
    for index in rebalance_indices(
        panel.times,
        every_bars=rule.every_bars,
        lookback=rule.lookback,
        hold=rule.hold,
    ):
        past = panel.close[index - rule.lookback]
        now = panel.close[index]
        future = panel.close[index + rule.hold]
        valid = (
            mask[index]
            & np.isfinite(past)
            & np.isfinite(now)
            & np.isfinite(future)
            & (past > 0.0)
            & (now > 0.0)
        )
        picked = np.flatnonzero(valid)
        if picked.size < 2 * rule.min_per_side:
            continue
        # quantile < 0.5 且 picked >= 2*min_per_side ⇒ 两边永不重叠。
        side = max(
            rule.min_per_side,
            int(np.floor(picked.size * rule.quantile)),
        )
        trailing = now[picked] / past[picked] - 1.0
        forward = future[picked] / now[picked] - 1.0
        order = np.argsort(trailing, kind="stable")
        long_return = float(forward[order[-side:]].mean())
        short_return = float(forward[order[:side]].mean())
        gross = long_return - short_return
        net = gross - 2.0 * rule.cost_per_leg
        control_net = _control_net(forward, side, rule, index)
        time = int(panel.times[index])
        periods.append(
            PeriodResult(
                time=time,
                segment="train" if time < rule.split_ts else "holdout",
                n_eligible=int(picked.size),
                long_n=int(side),
                short_n=int(side),
                long_return=long_return,
                short_return=short_return,
                gross=gross,
                net=net,
                control_net=control_net,
                excess=net - control_net,
            )
        )
    tuple_periods = tuple(periods)
    yearly = _yearly(tuple_periods)
    train = _segment_stats(
        [item for item in tuple_periods if item.segment == "train"], rule
    )
    holdout = _segment_stats(
        [item for item in tuple_periods if item.segment == "holdout"], rule
    )
    overall = _segment_stats(tuple_periods, rule)
    split_year = datetime.fromtimestamp(rule.split_ts, UTC).year
    holdout_years = [row for row in yearly if row.year >= split_year]
    verdict = decide(
        train_n=train.n,
        train_mean_net=train.mean_net,
        holdout_n=holdout.n,
        holdout_mean_net=holdout.mean_net,
        holdout_ci_low=holdout.ci_low,
        holdout_positive_years=sum(1 for row in holdout_years if row.mean_net > 0.0),
        holdout_years=len(holdout_years),
    )
    diag = (
        funding_diagnostic(panel, mask, funding, spec=rule)
        if funding is not None
        else None
    )
    return WeeklyXsReport(
        spec=rule,
        data_start=_iso(int(panel.times[0])),
        data_end=_iso(int(panel.times[-1])),
        n_periods=len(tuple_periods),
        all=overall,
        train=train,
        holdout=holdout,
        yearly=yearly,
        periods=tuple_periods,
        verdict=verdict,
        funding=diag,
        generated_at=datetime.now(UTC).isoformat(),
    )


def decide(
    *,
    train_n: int,
    train_mean_net: float,
    holdout_n: int,
    holdout_mean_net: float,
    holdout_ci_low: float,
    holdout_positive_years: int,
    holdout_years: int,
) -> Verdict:
    """预注册第四节的三态判定；只看 holdout。"""
    if train_n < MIN_SEGMENT_PERIODS or holdout_n < MIN_SEGMENT_PERIODS:
        return Verdict(
            VerdictState.INSUFFICIENT,
            f"样本门槛未满足：train n={train_n}，holdout n={holdout_n}"
            f"（各需 >= {MIN_SEGMENT_PERIODS}）",
        )
    if holdout_mean_net <= 0.0:
        return Verdict(
            VerdictState.KILLED,
            f"holdout 净均值 {holdout_mean_net:+.4%} <= 0",
        )
    if holdout_ci_low <= 0.0:
        return Verdict(
            VerdictState.KILLED,
            f"holdout 95% CI 下界 {holdout_ci_low:+.4%} <= 0",
        )
    if train_mean_net <= 0.0:
        return Verdict(
            VerdictState.KILLED,
            f"train 净均值 {train_mean_net:+.4%} <= 0（方向不一致）",
        )
    if holdout_years <= 0 or holdout_positive_years < HOLDOUT_MIN_POSITIVE_YEARS:
        return Verdict(
            VerdictState.KILLED,
            f"holdout 正年份 {holdout_positive_years}/{holdout_years}"
            f" < {HOLDOUT_MIN_POSITIVE_YEARS}",
        )
    return Verdict(
        VerdictState.SURVIVES,
        f"holdout 净均值 {holdout_mean_net:+.4%}，CI 下界 "
        f"{holdout_ci_low:+.4%} > 0，train 同号，"
        f"正年份 {holdout_positive_years}/{holdout_years}（线索，非候选）",
    )


def load_funding_cache(
    directory: Path = FUNDING_DIR,
    *,
    symbols: Sequence[str] | None = None,
) -> dict[str, FundingRates]:
    """读 `.data/funding/{symbol}.parquet`；缺目录返回空字典。"""
    if not directory.exists():
        return {}
    wanted = set(symbols) if symbols is not None else None
    loaded: dict[str, FundingRates] = {}
    for path in sorted(directory.glob("*.parquet")):
        symbol = path.stem
        if wanted is not None and symbol not in wanted:
            continue
        frame = pd.read_parquet(path)
        if "time" not in frame.columns or "rate" not in frame.columns:
            continue
        loaded[symbol] = FundingRates(
            symbol=symbol,
            times=frame["time"].to_numpy(dtype=np.int64),
            rates=frame["rate"].to_numpy(dtype=np.float64),
        )
    return loaded


def funding_diagnostic(
    panel: Panel,
    mask: NDArray[np.bool_],
    funding: Mapping[str, FundingRates],
    *,
    spec: WeeklyXsSpec | None = None,
) -> FundingDiagnostic | None:
    """资金费覆盖子集上的同规则重跑；扣资金费净价差只做描述。"""
    rule = spec or WeeklyXsSpec()
    if mask.shape != panel.close.shape:
        raise ValueError(f"mask 形状 {mask.shape} 与 close {panel.close.shape} 不一致")
    symbol_index = {symbol: idx for idx, symbol in enumerate(panel.symbols)}
    series_by_index: dict[int, FundingRates] = {
        symbol_index[symbol]: series
        for symbol, series in funding.items()
        if symbol in symbol_index and series.times.size > 0
    }
    if len(series_by_index) < 2 * rule.min_per_side:
        return None
    rows: list[tuple[int, float, float, float, float]] = []
    for index in rebalance_indices(
        panel.times,
        every_bars=rule.every_bars,
        lookback=rule.lookback,
        hold=rule.hold,
    ):
        entry_time = int(panel.times[index])
        exit_time = int(panel.times[index + rule.hold])
        past = panel.close[index - rule.lookback]
        now = panel.close[index]
        future = panel.close[index + rule.hold]
        valid = (
            mask[index]
            & np.isfinite(past)
            & np.isfinite(now)
            & np.isfinite(future)
            & (past > 0.0)
            & (now > 0.0)
        )
        picked = [
            int(raw)
            for raw in np.flatnonzero(valid)
            if int(raw) in series_by_index
            and series_by_index[int(raw)].covers(entry_time, exit_time)
        ]
        if len(picked) < 2 * rule.min_per_side:
            continue
        side = max(
            rule.min_per_side,
            int(np.floor(len(picked) * rule.quantile)),
        )
        picked_arr = np.asarray(picked, dtype=np.int64)
        trailing = now[picked_arr] / past[picked_arr] - 1.0
        forward = future[picked_arr] / now[picked_arr] - 1.0
        order = np.argsort(trailing, kind="stable")
        long_idx = picked_arr[order[-side:]]
        short_idx = picked_arr[order[:side]]
        gross = float(forward[order[-side:]].mean() - forward[order[:side]].mean())
        long_funding = float(
            np.mean(
                [
                    series_by_index[int(item)].window_sum(entry_time, exit_time)
                    for item in long_idx
                ]
            )
        )
        short_funding = float(
            np.mean(
                [
                    series_by_index[int(item)].window_sum(entry_time, exit_time)
                    for item in short_idx
                ]
            )
        )
        funding_cost = long_funding - short_funding
        net_cost = gross - 2.0 * rule.cost_per_leg
        rows.append(
            (
                int(panel.times[index]),
                gross,
                funding_cost,
                net_cost,
                net_cost - funding_cost,
            )
        )
    if not rows:
        return None
    low, high = block_bootstrap_ci(
        [(row[0], row[4]) for row in rows],
        block_seconds=rule.block_days * 86_400,
        n_boot=rule.n_boot,
        seed=rule.seed,
    )
    return FundingDiagnostic(
        n_symbols=len(series_by_index),
        n_periods=len(rows),
        mean_gross=float(np.mean([row[1] for row in rows])),
        mean_funding=float(np.mean([row[2] for row in rows])),
        mean_net_cost=float(np.mean([row[3] for row in rows])),
        mean_net_funding=float(np.mean([row[4] for row in rows])),
        ci_low=low,
        ci_high=high,
    )


def trial_params(spec: WeeklyXsSpec) -> dict[str, float]:
    """台账 `params` 只放可比较的数值参数。"""
    return {
        "every_bars": float(spec.every_bars),
        "lookback": float(spec.lookback),
        "hold": float(spec.hold),
        "min_per_side": float(spec.min_per_side),
        "quantile": spec.quantile,
        "cost_per_leg": spec.cost_per_leg,
        "block_days": float(spec.block_days),
        "split_ts": float(spec.split_ts),
        "n_boot": float(spec.n_boot),
        "seed": float(spec.seed),
        "control_draws": float(spec.control_draws),
    }


def build_evidence(
    report: WeeklyXsReport,
    *,
    m: int = 1,
) -> EvidenceFile:
    """把报告转成证据文件；BH 的 M 默认为 1（本族首个 spec）。"""
    holdout = report.holdout
    holdout_nets = [item.net for item in report.periods if item.segment == "holdout"]
    median_net = float(np.median(holdout_nets)) if holdout_nets else 0.0
    adjusted_map = bh_adjust({"xs-weekly-momentum": holdout.p_value}, m=m)
    p_adjusted = adjusted_map["xs-weekly-momentum"]
    funding = None
    if report.funding is not None:
        funding = {
            "n_symbols": report.funding.n_symbols,
            "n_periods": report.funding.n_periods,
            "mean_gross": report.funding.mean_gross,
            "mean_funding": report.funding.mean_funding,
            "mean_net_cost": report.funding.mean_net_cost,
            "mean_net_funding": report.funding.mean_net_funding,
            "ci_low": report.funding.ci_low,
            "ci_high": report.funding.ci_high,
        }
    record = EvidenceRecord(
        hypothesis_id=HYPOTHESIS_ID,
        version=SPEC_VERSION,
        family=FAMILY,
        market=Market.USDM,
        tier=tier_for_state(report.verdict.state),
        reason=report.verdict.reason,
        spec_hash=fingerprint(report.spec),
        data_start=report.data_start,
        data_end=report.data_end,
        n=holdout.n,
        mean=holdout.mean_net,
        median=median_net,
        win_rate=holdout.win_rate,
        ci_low=holdout.ci_low,
        ci_high=holdout.ci_high,
        baseline_n=holdout.n,
        baseline_mean=holdout.mean_control,
        lift=holdout.mean_excess,
        p_value=holdout.p_value,
        p_adjusted=p_adjusted,
        train_mean=report.train.mean_net,
        holdout_mean=holdout.mean_net,
        extras={
            "verdict": report.verdict.state.value,
            "n_periods": report.n_periods,
            "train_n": report.train.n,
            "holdout_n": holdout.n,
            "all_mean_net": report.all.mean_net,
            "holdout_mean_gross": holdout.mean_gross,
            "holdout_mean_control": holdout.mean_control,
            "holdout_mean_excess": holdout.mean_excess,
            "holdout_p": holdout.p_value,
            "funding": funding,
            "yearly": [
                {
                    "year": row.year,
                    "periods": row.periods,
                    "mean_net": row.mean_net,
                }
                for row in report.yearly
            ],
        },
    )
    return EvidenceFile(
        generated_at=report.generated_at,
        data_start=report.data_start,
        data_end=report.data_end,
        config={
            "spec": spec_payload(report.spec),
            "spec_hash": fingerprint(report.spec),
            "verdict": report.verdict.state.value,
            "verdict_reason": report.verdict.reason,
            "m": m,
        },
        records=(record,),
    )


def append_trial(
    evidence: EvidenceFile,
    ledger_path: Path = TRIALS_PATH,
    *,
    params: Mapping[str, float] | None = None,
    budget: int = FAMILY_BUDGET,
) -> int:
    """把证据写入台账；同一 spec 重跑不追加。"""
    ledger = TrialLedger(ledger_path)
    fresh: list[EvidenceRecord] = []
    for record in evidence.records:
        if ledger.has_spec(record.spec_hash):
            continue
        ledger.guard_new_attempt(record.spec_hash, record.family, budget=budget)
        fresh.append(record)
    if not fresh:
        return 0
    return ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=evidence.generated_at,
                params=params,
                note=f"{HYPOTHESIS_ID} preregistered; {SPEC_VERSION}",
            )
            for record in fresh
        ]
    )


def render_markdown(report: WeeklyXsReport) -> str:
    """渲染预注册竖切报告：先写定位与偏差，再给数字与判定。"""
    rule = report.spec
    lines = [
        "# 横截面周频动量（xs-weekly-momentum-v1，预注册）",
        "",
        (
            f"- 口径：`.memory/86-cross-section-domain.md`、"
            f"`.memory/87-preregistration-xs-weekly-momentum.md`（`{SCHEMA}`）"
        ),
        f"- 规则指纹：`{fingerprint(rule)}`；生成于 {report.generated_at}",
        (
            "- **预注册竖切，不是候选。** `SURVIVES` 只是 `EvidenceTier.C` 线索；"
            "升级候选只能靠独立窗口或前向 paper。"
        ),
        (
            "- **survivor-conditional**：面板来自 2026-12-07 的当前 top-100 快照；"
            "退市/被移出品种不在样本里。"
        ),
        (
            "- **主判据不含资金费**：`.data/funding/` 只覆盖部分品种，"
            "资金费敏感度仅为描述，不得翻转判定。"
        ),
        "",
        "## 规则（冻结）",
        "",
        (
            f"- 调仓：每 {rule.every_bars} 根 4h（7d），回看 {rule.lookback} 根；"
            f"持有 {rule.hold} 根，不重叠；"
        ),
        (
            f"- 排序：过去 7d 收益，做多 top {rule.quantile:.0%}（赢家）、"
            f"做空 bottom {rule.quantile:.0%}（输家），每边至少 {rule.min_per_side} 个；"
        ),
        "- 组合：等权、美元中性；",
        (
            f"- 成本：每腿 {rule.cost_per_leg:.2%} 往返"
            f"（两腿 {2 * rule.cost_per_leg:.2%}）；"
        ),
        "- 切分：入场时间 < 2024-01-01 为 train，其余 holdout；",
        (
            f"- CI：时间块 bootstrap，块长 {rule.block_days} 天，"
            f"n_boot={rule.n_boot}，seed={rule.seed}；"
        ),
        (
            f"- 对照：同期同池随机抽取同数量多空组合，每期 {rule.control_draws} 组"
            "取均值（同成本）；只描述。"
        ),
        "",
        "## 结果",
        "",
        "| 段 | 期数 | 毛均值 | 净均值 | 净 95% CI | t | 净胜率 | 多头腿 | 空头腿 | 对照净 | 超额 |",
        "| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, stats in (
        ("全样本", report.all),
        ("train", report.train),
        ("holdout", report.holdout),
    ):
        lines.append(
            f"| {label} | {stats.n} | {stats.mean_gross:+.3%} | "
            f"{stats.mean_net:+.3%} | "
            f"[{stats.ci_low:+.3%}, {stats.ci_high:+.3%}] | "
            f"{stats.t_stat:+.2f} | {stats.win_rate:.1%} | "
            f"{stats.mean_long:+.3%} | {stats.mean_short:+.3%} | "
            f"{stats.mean_control:+.3%} | {stats.mean_excess:+.3%} |"
        )
    lines += [
        "",
        "## 判定",
        "",
        f"- **{report.verdict.state.value}**：{report.verdict.reason}",
        (
            "- 判据：holdout 净均值 > 0、95% CI 下界 > 0、train 同号、"
            "holdout 正年份 >= 2/3；样本门槛 train/holdout 各 >= 100 期。"
        ),
        "",
        "## 分年",
        "",
        "| 年份 | 期数 | 毛均值 | 净均值 | 超额均值 | 多头腿 | 空头腿 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in report.yearly:
        lines.append(
            f"| {row.year} | {row.periods} | {row.mean_gross:+.3%} | "
            f"{row.mean_net:+.3%} | {row.mean_excess:+.3%} | "
            f"{row.mean_long:+.3%} | {row.mean_short:+.3%} |"
        )
    lines += ["", "## 资金费敏感度（描述，不参与判定）", ""]
    if report.funding is None:
        lines.append("- 无覆盖足够的资金费缓存，未做敏感度。")
    else:
        diag = report.funding
        lines += [
            (
                f"- 覆盖品种：{diag.n_symbols} 个（仅 funding 缓存子集）；"
                f"期数：{diag.n_periods}。"
            ),
            "",
            "| 项 | 数值 |",
            "| --- | ---: |",
            f"| 毛均值 | {diag.mean_gross:+.3%} |",
            f"| 资金费拖累（正=成本） | {diag.mean_funding:+.3%} |",
            f"| 仅成本净均值 | {diag.mean_net_cost:+.3%} |",
            f"| 扣资金费净均值 | **{diag.mean_net_funding:+.3%}** |",
            (f"| 扣资金费 95% CI | [{diag.ci_low:+.3%}, {diag.ci_high:+.3%}] |"),
        ]
    lines += [
        "",
        "## 判读边界",
        "",
        "- 这是 survivor-conditional 面板上的预注册竖切；不是全市场可交易结论。",
        "- 主判据未计永续资金费；资金费敏感度只覆盖缓存子集，方向与幅度仅供参考。",
        (
            "- 时间块 bootstrap 只校正时间自相关，不校正币间横截面相关；"
            "7d 非重叠持有只消除期重叠。"
        ),
        "- 统一成本 14bp 往返，无品种点差与冲击差异。",
        (
            "- 禁止：看到结果后改 lookback/hold/quantile/split/成本；"
            "用 train 或全样本正号翻转 holdout 判定；把 SURVIVES 写成候选。"
        ),
    ]
    return "\n".join(lines) + "\n"


def write_report(
    report: WeeklyXsReport,
    directory: Path = OUTPUT_DIR,
) -> Path:
    """写 Markdown 与 JSON，返回 Markdown 路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{OUTPUT_STEM}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            _report_dict(report),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="横截面周频动量竖切 xs-weekly-momentum-v1"
    )
    parser.add_argument("--panel-dir", type=Path, default=PANEL_DIR)
    parser.add_argument("--funding-dir", type=Path, default=FUNDING_DIR)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--evidence-dir", type=Path, default=EVIDENCE_DIR)
    parser.add_argument("--trials-path", type=Path, default=TRIALS_PATH)
    parser.add_argument("--no-ledger", action="store_true")
    args = parser.parse_args(argv)

    panel = load_panel(args.panel_dir)
    mask = eligibility(panel)
    funding = load_funding_cache(args.funding_dir, symbols=panel.symbols)
    report = weekly_cross_section(panel, mask, funding=funding)

    ledger = TrialLedger(args.trials_path)
    spec_hash = fingerprint(report.spec)
    fresh = 0 if ledger.has_spec(spec_hash) else 1
    m = max(1, ledger.attempts(FAMILY) + fresh)
    evidence = build_evidence(report, m=m)

    path = write_report(report, args.output_dir)
    save_evidence(args.evidence_dir / f"{EVIDENCE_STEM}.json", evidence)
    written = (
        0
        if args.no_ledger
        else append_trial(
            evidence,
            args.trials_path,
            params=trial_params(report.spec),
        )
    )
    print(f"written: {path}")
    print(
        f"{report.verdict.state.value} heldout_n={report.holdout.n} "
        f"gross {report.holdout.mean_gross:+.3%} "
        f"net {report.holdout.mean_net:+.3%} "
        f"CI [{report.holdout.ci_low:+.3%},{report.holdout.ci_high:+.3%}] "
        f"t {report.holdout.t_stat:+.2f} p {report.holdout.p_value:.4f}"
    )
    print(f"trials +{written}")
    return 0


def _control_net(
    forward: NDArray[np.float64],
    side: int,
    rule: WeeklyXsSpec,
    index: int,
) -> float:
    """同池随机多空组合的净价差均值（与真信号同成本）。"""
    rng = np.random.default_rng(rule.seed + index)
    draws = np.empty(rule.control_draws, dtype=np.float64)
    for draw in range(rule.control_draws):
        perm = rng.permutation(forward.size)
        long_mean = float(forward[perm[:side]].mean())
        short_mean = float(forward[perm[side : 2 * side]].mean())
        draws[draw] = long_mean - short_mean - 2.0 * rule.cost_per_leg
    return float(draws.mean())


def _segment_stats(
    periods: Sequence[PeriodResult],
    rule: WeeklyXsSpec,
) -> SegmentStats:
    if not periods:
        return SegmentStats(
            n=0,
            mean_gross=0.0,
            mean_net=0.0,
            ci_low=0.0,
            ci_high=0.0,
            mean_control=0.0,
            mean_excess=0.0,
            t_stat=0.0,
            win_rate=0.0,
            mean_long=0.0,
            mean_short=0.0,
            avg_eligible=0.0,
            p_value=1.0,
        )
    gross = np.asarray([item.gross for item in periods], dtype=np.float64)
    net = np.asarray([item.net for item in periods], dtype=np.float64)
    excess = np.asarray([item.excess for item in periods], dtype=np.float64)
    mean_net = float(net.mean())
    if net.size > 1:
        se = float(net.std(ddof=1) / math.sqrt(net.size))
        t_stat = mean_net / se if se > 0.0 else 0.0
    else:
        t_stat = 0.0
    stamped = [(item.time, item.net) for item in periods]
    low, high = block_bootstrap_ci(
        stamped,
        block_seconds=rule.block_days * 86_400,
        n_boot=rule.n_boot,
        seed=rule.seed,
    )
    p_value = block_bootstrap_p(
        stamped,
        block_seconds=rule.block_days * 86_400,
        n_boot=rule.n_boot,
        seed=rule.seed,
    )
    return SegmentStats(
        n=len(periods),
        mean_gross=float(gross.mean()),
        mean_net=mean_net,
        ci_low=low,
        ci_high=high,
        mean_control=float(np.mean([item.control_net for item in periods])),
        mean_excess=float(excess.mean()),
        t_stat=t_stat,
        win_rate=float((net > 0.0).mean()),
        mean_long=float(np.mean([item.long_return for item in periods])),
        mean_short=float(np.mean([item.short_return for item in periods])),
        avg_eligible=float(np.mean([item.n_eligible for item in periods])),
        p_value=p_value,
    )


def _yearly(periods: Sequence[PeriodResult]) -> tuple[YearResult, ...]:
    grouped: dict[int, list[PeriodResult]] = {}
    for item in periods:
        year = datetime.fromtimestamp(item.time, UTC).year
        grouped.setdefault(year, []).append(item)
    return tuple(
        YearResult(
            year=year,
            periods=len(rows),
            mean_gross=float(np.mean([row.gross for row in rows])),
            mean_net=float(np.mean([row.net for row in rows])),
            mean_excess=float(np.mean([row.excess for row in rows])),
            mean_long=float(np.mean([row.long_return for row in rows])),
            mean_short=float(np.mean([row.short_return for row in rows])),
        )
        for year, rows in sorted(grouped.items())
    )


def _stats_dict(stats: SegmentStats) -> dict[str, object]:
    return {
        "n": stats.n,
        "mean_gross": stats.mean_gross,
        "mean_net": stats.mean_net,
        "ci_low": stats.ci_low,
        "ci_high": stats.ci_high,
        "mean_control": stats.mean_control,
        "mean_excess": stats.mean_excess,
        "t_stat": stats.t_stat,
        "win_rate": stats.win_rate,
        "mean_long": stats.mean_long,
        "mean_short": stats.mean_short,
        "avg_eligible": stats.avg_eligible,
        "p_value": stats.p_value,
    }


def _report_dict(report: WeeklyXsReport) -> dict[str, object]:
    funding: dict[str, object] | None = None
    if report.funding is not None:
        funding = {
            "n_symbols": report.funding.n_symbols,
            "n_periods": report.funding.n_periods,
            "mean_gross": report.funding.mean_gross,
            "mean_funding": report.funding.mean_funding,
            "mean_net_cost": report.funding.mean_net_cost,
            "mean_net_funding": report.funding.mean_net_funding,
            "ci_low": report.funding.ci_low,
            "ci_high": report.funding.ci_high,
        }
    return {
        "schema": SCHEMA,
        "version": SPEC_VERSION,
        "spec_hash": fingerprint(report.spec),
        "generated_at": report.generated_at,
        "data_start": report.data_start,
        "data_end": report.data_end,
        "n_periods": report.n_periods,
        "spec": spec_payload(report.spec),
        "verdict": {
            "state": report.verdict.state.value,
            "reason": report.verdict.reason,
        },
        "all": _stats_dict(report.all),
        "train": _stats_dict(report.train),
        "holdout": _stats_dict(report.holdout),
        "yearly": [
            {
                "year": row.year,
                "periods": row.periods,
                "mean_gross": row.mean_gross,
                "mean_net": row.mean_net,
                "mean_excess": row.mean_excess,
                "mean_long": row.mean_long,
                "mean_short": row.mean_short,
            }
            for row in report.yearly
        ],
        "funding": funding,
        "periods": [
            {
                "time": item.time,
                "segment": item.segment,
                "n_eligible": item.n_eligible,
                "long_n": item.long_n,
                "short_n": item.short_n,
                "long_return": item.long_return,
                "short_return": item.short_return,
                "gross": item.gross,
                "net": item.net,
                "control_net": item.control_net,
                "excess": item.excess,
            }
            for item in report.periods
        ],
    }


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat()


if __name__ == "__main__":
    raise SystemExit(main())
