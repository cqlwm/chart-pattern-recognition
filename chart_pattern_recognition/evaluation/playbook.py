"""假设说明书：把规则翻译成“怎么进场、怎么出场”。

只做文本组织，不参与判定。参数取自注册常量（`setup-v1` / `zone-entry-v1`）或证据行
`extras.params`（生成的 spec），保证界面展示的规则与实际执行的规则同源。

放在 evaluation/ 是因为它需要读 `EpisodeConfig`；analysis/ 不得依赖 evaluation/。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from ..analysis.hypotheses import H1_MTF_REVERSAL, H3_ZONE_ENTRY
from ..analysis.range import DEFAULT_RANGE_SPEC
from ..analysis.setups import DEFAULT_SETUP_SPEC, SetupId
from ..analysis.zone_entry import DEFAULT_ZONE_ENTRY_SPEC, ZoneEntrySpec
from .episodes import DEFAULT_EPISODE_CONFIG


@dataclass(frozen=True, slots=True)
class HypothesisDoc:
    """一个假设的可读说明。"""

    title: str
    summary: str
    entry: tuple[str, ...]
    exit: tuple[str, ...]
    invalidation: tuple[str, ...]
    params: Mapping[str, object]
    source: str


def doc_to_dict(doc: HypothesisDoc) -> dict[str, object]:
    """转成 API/前端可直接消费的形状。"""
    return {
        "title": doc.title,
        "summary": doc.summary,
        "entry": list(doc.entry),
        "exit": list(doc.exit),
        "invalidation": list(doc.invalidation),
        "params": dict(doc.params),
        "source": doc.source,
    }


def describe(
    hypothesis_id: str,
    family: str,
    extras: Mapping[str, object] | None = None,
) -> HypothesisDoc:
    """按 ID / family 返回说明书；未注册的假设给显式回退。"""
    extras = extras or {}
    if hypothesis_id in _SETUP_DOCS:
        return _SETUP_DOCS[hypothesis_id]
    if hypothesis_id == H3_ZONE_ENTRY.id.value:
        return _zone_doc(extras)
    if family.startswith("generated"):
        return _generated_doc(hypothesis_id, extras)
    if hypothesis_id == H1_MTF_REVERSAL.id.value:
        return _h1_doc()
    return HypothesisDoc(
        title=hypothesis_id,
        summary="该假设还没有注册说明书，只能看证据数字。",
        entry=("—",),
        exit=("—",),
        invalidation=("—",),
        params={},
        source="未注册",
    )


def _setup_docs() -> dict[str, HypothesisDoc]:
    barrier = _barrier_params()
    s1 = HypothesisDoc(
        title="趋势回撤（顺趋势）",
        summary=(
            "趋势结构中的最近一个折点是回撤点，且价格站在 EMA200 同侧；"
            "在该折点确认后的第一根收盘价顺趋势入场。"
        ),
        entry=(
            "结构判为上升：最近两个已确认高点抬升、两个低点抬升（做空镜像）。",
            "最近一个已确认折点是低点（做多）/ 高点（做空）。",
            "收盘价在 EMA200 上方（做多）/ 下方（做空）。",
            "在该折点确认后的第一根收盘价入场，不用折点价。",
        ),
        exit=(
            "止损：入场价 − 1 ATR（做空为 + 1 ATR）。",
            "目标：入场价 + 2 ATR（做空镜像）。",
            "时间出场：到下一个折点确认仍未触发，按段末收盘价出场。",
            "同一根同时触及止损与目标，按止损成交（保守假设）。",
        ),
        invalidation=(
            "结构转为区间或反向，趋势前提消失。",
            "做多时价格跌破最近确认低点（做空镜像）。",
        ),
        params={
            **barrier,
            "epsilon_atr": DEFAULT_SETUP_SPEC.epsilon_atr,
            "ema_period": 200,
        },
        source="analysis/setups.py · setup-v1",
    )
    s2 = HypothesisDoc(
        title="区间反转（向区间内）",
        summary=(
            "区间内最近一个折点贴近边界；赌价格回到区间内部，而不是突破。"
            "本质是均值回归，与 S3 互斥。"
        ),
        entry=(
            f"结构为区间，宽度 ≥ {DEFAULT_RANGE_SPEC.min_width_atr:g} ATR。",
            (
                "最近确认低点距区间下沿 ≤ "
                f"{DEFAULT_RANGE_SPEC.boundary_tolerance_atr:g} ATR → 做多；"
                "高点距上沿同理做空。"
            ),
            "在该折点确认后的第一根收盘价入场。",
        ),
        exit=(
            "止损：入场价 − 1 ATR；目标：入场价 + 2 ATR。",
            "时间出场与同根双触发规则同 S1（按止损）。",
        ),
        invalidation=(
            "收盘突破区间边界：场景转为 S3，而不是继续持有反手单。",
            "区间宽度跌破最小宽度，结构不再可判。",
        ),
        params={
            **barrier,
            "range_lookback": DEFAULT_RANGE_SPEC.lookback,
            "boundary_tolerance_atr": (
                DEFAULT_RANGE_SPEC.boundary_tolerance_atr
            ),
            "min_width_atr": DEFAULT_RANGE_SPEC.min_width_atr,
        },
        source="analysis/setups.py · setup-v1",
    )
    s3 = HypothesisDoc(
        title="区间突破（顺突破）",
        summary=(
            "价格收盘越过区间边界，顺突破方向入场。"
            "它与 S2 是同一张区间的两种相反解读，不能同时持有。"
        ),
        entry=(
            f"结构为区间，宽度 ≥ {DEFAULT_RANGE_SPEC.min_width_atr:g} ATR。",
            (
                "收盘突破上沿 / 下沿并超过 "
                f"{DEFAULT_RANGE_SPEC.breakout_buffer_atr:g} ATR 缓冲。"
            ),
            "在突破根收盘价入场，不等回抽。",
        ),
        exit=(
            "止损：入场价 − 1 ATR；目标：入场价 + 2 ATR。",
            "时间出场与同根双触发规则同 S1（按止损）。",
        ),
        invalidation=(
            "收盘回到区间内部：突破失败。",
            "区间边界由未确认折点构成时，场景不可判，不触发。",
        ),
        params={
            **barrier,
            "range_lookback": DEFAULT_RANGE_SPEC.lookback,
            "breakout_buffer_atr": DEFAULT_RANGE_SPEC.breakout_buffer_atr,
            "min_width_atr": DEFAULT_RANGE_SPEC.min_width_atr,
        },
        source="analysis/setups.py · setup-v1",
    )
    return {
        SetupId.TREND_PULLBACK.value: s1,
        SetupId.RANGE_REVERSAL.value: s2,
        SetupId.RANGE_BREAKOUT.value: s3,
    }


def _zone_doc(extras: Mapping[str, object]) -> HypothesisDoc:
    params = _params_from_extras(extras) or _zone_params(DEFAULT_ZONE_ENTRY_SPEC)
    return _zone_like_doc(
        title="趋势回调：区间入场",
        summary=(
            "4h 多头前提下，1h 回撤到腿长的 38.2%–61.8% 区间买入；"
            "不等 1h 突破确认，换取更低的入场价。"
        ),
        params=params,
        source="analysis/zone_entry.py · zone-entry-v1",
        extra_note=None,
    )


def _generated_doc(
    hypothesis_id: str, extras: Mapping[str, object]
) -> HypothesisDoc:
    params = _params_from_extras(extras) or _zone_params(
        DEFAULT_ZONE_ENTRY_SPEC
    )
    return _zone_like_doc(
        title="生成候选（H3 规则族的参数变体）",
        summary=(
            "规则与 H3 相同，只是参数由生成器枚举得到。"
            "目前只在 discovery 窗口排序，未进入 holdout，不能当作证据。"
        ),
        params=params,
        source=f"evaluation/generated_report.py · {hypothesis_id}",
        extra_note="生成的 spec 必须作为新版本完整重跑一次证据流程，才可能升级 Tier。",
    )


def _zone_like_doc(
    *,
    title: str,
    summary: str,
    params: Mapping[str, float],
    source: str,
    extra_note: str | None,
) -> HypothesisDoc:
    depth_min = params["depth_min"]
    depth_max = params["depth_max"]
    leg_min = params["leg_min_atr"]
    leg_max = params["leg_max_atr"]
    stop_atr = params["stop_atr"]
    target_mult = params["target_leg_mult"]
    entry = (
        "4h 收盘价在 EMA200 上方，且 EMA200 相对 6 根前上行（只用已收盘 4h）。",
        "1h 结构为上升：高点抬高、低点抬高。",
        f"腿长 {leg_min:g}–{leg_max:g} ATR。",
        (
            f"回撤深度落在 {depth_min:.1%}–{depth_max:.1%}，且收盘未跌破腿低。"
        ),
        "命中区间的第一根 1h 收盘价入场，不用限价单。",
    )
    exit_rules = (
        f"止损：入场价 − {stop_atr:g} ATR。",
        (
            f"目标：腿高 + {target_mult:g} × 腿长"
            "（腿长 = 腿高 − 腿低），止损与目标同时在场，先到者为准。"
        ),
        "同一根同时触及止损与目标，按止损成交。",
    )
    invalidation = (
        "收盘跌破腿低：回调演变为趋势破坏，本场景作废。",
        "4h 收盘跌回 EMA200 下方：多头前提消失。",
    )
    if extra_note:
        invalidation = (*invalidation, extra_note)
    return HypothesisDoc(
        title=title,
        summary=summary,
        entry=entry,
        exit=exit_rules,
        invalidation=invalidation,
        params=params,
        source=source,
    )


def _h1_doc() -> HypothesisDoc:
    hypothesis = H1_MTF_REVERSAL
    return HypothesisDoc(
        title=hypothesis.name,
        summary=(
            "多周期反转：1d 结构未破、4h 出现看涨反转形态、1h 低点抬高后等待触发。"
            "目前只有 ETH 2026-10-27 的案例，不是统计样本。"
        ),
        entry=(hypothesis.trigger,),
        exit=(f"目标：{hypothesis.target}",),
        invalidation=(hypothesis.invalidation,),
        params={"case": "eth-2026-10-27"},
        source="analysis/hypotheses.py · mtf-reversal-v1（case_study）",
    )


def _barrier_params() -> dict[str, object]:
    config = DEFAULT_EPISODE_CONFIG
    return {
        "tp_atr": config.tp_atr,
        "sl_atr": config.sl_atr,
        "fee": config.fee,
        "slippage": config.slippage,
    }


def _zone_params(spec: ZoneEntrySpec) -> dict[str, float]:
    return {
        "depth_min": spec.depth_min,
        "depth_max": spec.depth_max,
        "leg_min_atr": spec.leg_min_atr,
        "leg_max_atr": spec.leg_max_atr,
        "swing_min_atr": spec.swing_min_atr,
        "stop_atr": spec.stop_atr,
        "target_leg_mult": spec.target_leg_mult,
    }


def _params_from_extras(
    extras: Mapping[str, object],
) -> dict[str, float] | None:
    raw = extras.get("params")
    if not isinstance(raw, dict):
        return None
    typed = cast(dict[object, object], raw)
    values: dict[str, float] = {}
    for key, value in typed.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        values[str(key)] = float(value)
    return values or None


_SETUP_DOCS = _setup_docs()
