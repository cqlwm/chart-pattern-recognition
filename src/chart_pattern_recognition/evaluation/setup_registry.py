"""L4.5c Tier 判定与 BH-FDR。

证据结构在 `evidence.py`，台账在 `ledger.py`；本模块只做“给定统计量 → Tier”的判定，
不读行情、不做 IO。
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping

from ..research.evidence import EvidenceTier

_MIN_SAMPLES = 30


def classify_tier(
    *,
    n: int,
    baseline_n: int | None,
    mean: float,
    lift: float | None,
    p_adjusted: float | None,
    train_mean: float | None,
    holdout_mean: float | None,
    positive_symbols: int | None,
    total_symbols: int | None,
    timeframe_consistent: bool | None,
    min_samples: int = _MIN_SAMPLES,
) -> tuple[EvidenceTier, str]:
    """按 `.memory/04-evaluation.md` 的 Tier 规则判定。

    `baseline_n is None` 表示没有可识别基线，此时 lift 与显著性都不可判定，
    只能是 `INSUFFICIENT`。
    """
    if n < min_samples:
        return EvidenceTier.INSUFFICIENT, f"setup n={n} < {min_samples}"
    if baseline_n is None or baseline_n < min_samples:
        base = "缺失" if baseline_n is None else str(baseline_n)
        return EvidenceTier.INSUFFICIENT, f"baseline n={base} < {min_samples}"
    if mean <= 0.0:
        return EvidenceTier.REJECTED, f"mean={mean:+.3f} <= 0"
    if lift is None:
        return EvidenceTier.INSUFFICIENT, "lift 不可识别"
    if lift <= 0.0:
        return EvidenceTier.REJECTED, f"lift={lift:+.3f} <= 0"
    if (
        train_mean is None
        or holdout_mean is None
        or train_mean <= 0.0
        or holdout_mean <= 0.0
    ):
        return EvidenceTier.C, "train/holdout 不同时为正"
    if p_adjusted is None or p_adjusted >= 0.10:
        value = "缺失" if p_adjusted is None else f"{p_adjusted:.3f}"
        return EvidenceTier.C, f"p_adj={value} >= 0.10"

    breadth_ok = (
        positive_symbols is not None
        and total_symbols is not None
        and total_symbols > 0
        and positive_symbols / total_symbols >= 0.5
    )
    if p_adjusted < 0.05 and breadth_ok and timeframe_consistent is True:
        return EvidenceTier.A, "通过 A 级门槛"
    return EvidenceTier.B, "显著但广度/周期一致性不足"


def bh_adjust[K: Hashable](
    pvalues: Mapping[K, float],
    *,
    m: int | None = None,
) -> dict[K, float]:
    """Benjamini-Hochberg FDR 校正；空输入返回空字典。

    `m` 是**累计尝试次数**（跨批次、按台账 distinct spec 计）。默认只用当前批次数；
    传入更大的 `m` 时校正更保守。`m` 小于当前条数时按当前条数处理，绝不低估。
    """
    ordered = sorted(pvalues.items(), key=lambda item: item[1])
    count = len(ordered)
    if count == 0:
        return {}
    total = count if m is None else max(count, m)
    adjusted: list[tuple[K, float]] = []
    for rank, (key, p_value) in enumerate(ordered, start=1):
        adjusted.append((key, min(1.0, p_value * total / rank)))
    for index in range(count - 2, -1, -1):
        key, value = adjusted[index]
        next_value = adjusted[index + 1][1]
        if value > next_value:
            adjusted[index] = (key, next_value)
    return dict(adjusted)
