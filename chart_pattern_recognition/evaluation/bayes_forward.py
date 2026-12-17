"""低频策略的贝叶斯前向验证。

**要解决的问题**：4h 对称三角形这类策略每品种年只有 0.4–0.7 笔事件，
`n≥200` 的频率派前向门槛在可接受时间内不可达（8 个品种要上百年）。
继续用“等下够 200 笔再判定”，等于永远不判定。

**做法**：把每笔交易的净 R 当作观测，对“真实期望 μ”做正态共轭更新，
输出 `P(μ > 0 | data)`。每笔新交易都会改变后验，不需要等固定样本量。

模型：

- 先验 `μ ~ N(prior.mean, prior.sd²)`
- 观测 `x_i ~ N(μ, σ²)`，`σ` 由历史单笔 R 的标准差给出（已知）
- 后验精度 `1/τ_n² = 1/τ² + n/σ²`，均值按精度加权

**先验怎么定**（关键，容易搞错）：

不要把回测均值直接当先验中心。回测样本本身经过假设筛选，带有选择偏差；
若先验中心取 +0.486R，前向数据几乎无法推翻它，框架就退化成“确认偏误机器”。

默认用**怀疑先验** `NormalPrior(0.0, 0.5)`：中心在 0，标准差 0.5R，
含义是“我预期这类策略的真实 edge 在 ±1R 以内，且不知道正负”。回测结论
只作为参考点单独报告，不进入先验。

判定阈值在预注册时冻结；本模块只提供计算，不替研究决定用哪一档。

口径见 `.memory/43-universe-census.md` 与 `.memory/04-evaluation.md`。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "DEFAULT_RULE",
    "MAX_SAMPLES",
    "DecisionRule",
    "NormalPrior",
    "Posterior",
    "Verdict",
    "posterior",
    "samples_to_confirm",
]

#: 搜索“还需多少笔”时的上限；超过它视为当前均值下不可达。
MAX_SAMPLES = 1_000_000


@dataclass(frozen=True, slots=True)
class NormalPrior:
    """对真实期望 μ 的先验；`sd` 表达“我有多不确定”。"""

    mean: float
    sd: float

    def __post_init__(self) -> None:
        if self.sd <= 0.0:
            raise ValueError("先验 sd 必须为正")


@dataclass(frozen=True, slots=True)
class Posterior:
    """更新后的后验；`prob_positive` 即 `P(μ > 0 | data)`。"""

    mean: float
    sd: float
    n: int
    prob_positive: float


class Verdict(StrEnum):
    """三态判定；`OBSERVE` 是默认状态，不是失败。"""

    CONFIRM = "confirm"
    OBSERVE = "observe"
    REJECT = "reject"


@dataclass(frozen=True, slots=True)
class DecisionRule:
    """判定阈值；两个值都必须在 (0, 1] 且前者大于后者。"""

    confirm_at: float = 0.90
    reject_below: float = 0.25

    def __post_init__(self) -> None:
        if not 0.0 < self.reject_below < self.confirm_at <= 1.0:
            raise ValueError(
                "阈值必须满足 0 < reject_below < confirm_at <= 1"
            )

    def verdict(self, result: Posterior) -> Verdict:
        if result.prob_positive >= self.confirm_at:
            return Verdict.CONFIRM
        if result.prob_positive <= self.reject_below:
            return Verdict.REJECT
        return Verdict.OBSERVE


DEFAULT_RULE = DecisionRule()


def posterior(
    prior: NormalPrior,
    samples: Sequence[float],
    *,
    sigma: float,
) -> Posterior:
    """正态共轭更新；空样本时后验等于先验。"""
    if sigma <= 0.0:
        raise ValueError("sigma 必须为正")
    values = [float(value) for value in samples]
    n = len(values)
    prior_precision = 1.0 / (prior.sd**2)
    if n == 0:
        return Posterior(
            mean=prior.mean,
            sd=prior.sd,
            n=0,
            prob_positive=_normal_cdf(prior.mean / prior.sd),
        )
    data_precision = n / (sigma**2)
    total = prior_precision + data_precision
    mean = (prior.mean * prior_precision + math.fsum(values) / sigma**2) / total
    sd = math.sqrt(1.0 / total)
    return Posterior(
        mean=mean,
        sd=sd,
        n=n,
        prob_positive=_normal_cdf(mean / sd),
    )


def samples_to_confirm(
    current: Posterior,
    rule: DecisionRule,
    *,
    sigma: float,
    mean: float,
) -> int | None:
    """若后续每笔都按 `mean` 结算，还需多少笔才能达到 `confirm_at`。

    返回 `0` 表示当前已确认，`None` 表示在 `MAX_SAMPLES` 内不可达
    （`mean <= 0` 时永远达不到）。
    """
    if sigma <= 0.0:
        raise ValueError("sigma 必须为正")
    if rule.verdict(current) is Verdict.CONFIRM:
        return 0
    if mean <= 0.0:
        return None
    low, high = 0, 1
    while _prob_after(current, high, mean, sigma) < rule.confirm_at:
        low = high
        high *= 2
        if high > MAX_SAMPLES:
            return None
    while low + 1 < high:
        middle = (low + high) // 2
        if _prob_after(current, middle, mean, sigma) >= rule.confirm_at:
            high = middle
        else:
            low = middle
    return high


def _prob_after(
    current: Posterior, extra: int, mean: float, sigma: float
) -> float:
    """在现有后验上再接 `extra` 笔均值为 `mean` 的观测后的 P(μ>0)。"""
    prior_precision = 1.0 / (current.sd**2)
    data_precision = extra / (sigma**2)
    total = prior_precision + data_precision
    post_mean = (
        current.mean * prior_precision + mean * data_precision
    ) / total
    post_sd = math.sqrt(1.0 / total)
    return _normal_cdf(post_mean / post_sd)


def _normal_cdf(value: float) -> float:
    return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))
