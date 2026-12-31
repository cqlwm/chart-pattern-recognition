"""缠论结构的领域对象。

Phase 1–4 定义笔/线段/中枢/走势/背驰/三类买卖点。
口径见 `.memory/55-chanlun-indicator-spec.md`。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "Bi",
    "BiDirection",
    "ChanlunResult",
    "ChanlunSignal",
    "Divergence",
    "DivergenceKind",
    "Segment",
    "SignalKind",
    "TrendKind",
    "TrendSpan",
    "Zhongshu",
    "ZhongshuRelation",
]


class BiDirection(StrEnum):
    """笔的方向，取值与折点类型一致。"""

    UP = "up"
    DOWN = "down"


class ZhongshuRelation(StrEnum):
    """当前中枢相对前一个中枢的关系，按 `[ZD, ZG]` 区间判定。"""

    NONE = "none"
    UP_TREND = "up_trend"
    DOWN_TREND = "down_trend"
    EXPANSION = "expansion"


class TrendKind(StrEnum):
    """走势段类型。"""

    UP = "up"
    DOWN = "down"
    CONSOLIDATION = "consolidation"


class DivergenceKind(StrEnum):
    """背驰类型。"""

    TREND = "trend"
    CONSOLIDATION = "consolidation"


class SignalKind(StrEnum):
    """三类买卖点。"""

    BUY1 = "buy1"
    SELL1 = "sell1"
    BUY2 = "buy2"
    SELL2 = "sell2"
    BUY3 = "buy3"
    SELL3 = "sell3"


@dataclass(frozen=True, slots=True)
class Bi:
    """相邻两个 AlphaTrend 折点构成的一笔。

    Attributes
    ----------
    start_index, end_index : int
        起点/终点折点所在的 K 线位置（0-based，相对输入序列）。
    start_price, end_price : float
        起点/终点折点价格（段内 low/high 极值，不取 close）。
    direction : BiDirection
        LOW → HIGH 为 UP，HIGH → LOW 为 DOWN。
    confirmed : bool
        终点折点是否已确认。
    known_index : int | None
        该笔可知的 K 线位置，即终点折点的 `confirm_index`；未确认时为 None。
    """

    start_index: int
    end_index: int
    start_price: float
    end_price: float
    direction: BiDirection
    confirmed: bool
    known_index: int | None


@dataclass(frozen=True, slots=True)
class Segment:
    """由至少三笔构成、方向唯一的一段。

    Attributes
    ----------
    start_index, end_index : int
        首笔起点折点 / 末笔终点折点所在的 K 线位置。
    start_price, end_price : float
        首笔起点价 / 末笔终点价。
    direction : BiDirection
        线段方向，等于首笔方向。
    bi_start, bi_end : int
        包含的笔在笔序列中的起止下标（闭区间）。
    bi_count : int
        包含笔数，必须为奇数且 >= 3。
    confirmed : bool
        线段是否已确认。`build_segments` 只输出已确认线段。
    known_index : int | None
        线段可知的 K 线位置，即确认分型第三元素所在笔的 `known_index`。
    """

    start_index: int
    end_index: int
    start_price: float
    end_price: float
    direction: BiDirection
    bi_start: int
    bi_end: int
    bi_count: int
    confirmed: bool
    known_index: int | None


@dataclass(frozen=True, slots=True)
class Zhongshu:
    """至少三条连续已确认线段重叠形成的中枢。

    Attributes
    ----------
    start_index, end_index : int
        首条成员线段起点 / 末条成员线段终点的 K 线位置。
    zg, zd : float
        中枢区间上/下沿，由前三条成员线段确定，形成后不变。
    gg, dd : float
        中枢内最高/最低，随延伸更新。
    segment_start, segment_end : int
        成员线段在线段序列中的起止下标（闭区间）。
    segment_count : int
        成员线段数，>= 3。
    relation : ZhongshuRelation
        相对前一个中枢的关系，按 `[ZD, ZG]` 区间判定：
        `none` / `up_trend` / `down_trend` / `expansion`。
    confirmed : bool
        中枢是否已确认。`build_zhongshus` 只输出已确认中枢。
    known_index : int | None
        中枢首次可知的 K 线位置，即第 3 条成员线段的 `known_index`；
        中枢延伸后不更新，因此允许小于 `end_index`。
    """

    start_index: int
    end_index: int
    zg: float
    zd: float
    gg: float
    dd: float
    segment_start: int
    segment_end: int
    segment_count: int
    relation: ZhongshuRelation
    confirmed: bool
    known_index: int | None


@dataclass(frozen=True, slots=True)
class TrendSpan:
    """同级别的一段走势：上涨、下跌或盘整。

    Attributes
    ----------
    kind : TrendKind
        `up` / `down` / `consolidation`。
    start_index, end_index : int
        走势起止 K 线位置。
    zhongshu_start, zhongshu_end : int
        包含的中枢在中枢序列中的起止下标（闭区间）。
    zhongshu_count : int
        包含的中枢数量，>= 1。
    confirmed : bool
        走势段是否已确认。
    known_index : int | None
        走势段可知的 K 线位置，即最后一个中枢的 `known_index`。
    """

    kind: TrendKind
    start_index: int
    end_index: int
    zhongshu_start: int
    zhongshu_end: int
    zhongshu_count: int
    confirmed: bool
    known_index: int | None


@dataclass(frozen=True, slots=True)
class Divergence:
    """MACD 柱面积比较得到的背驰点。

    Attributes
    ----------
    index, price : int / float
        背驰点（C 段终点）的 K 线位置与价格。
    kind : DivergenceKind
        `trend`（趋势背驰）/ `consolidation`（盘整背驰，辅助标注）。
    direction : BiDirection
        背驰段方向；`up` 为顶背驰，`down` 为底背驰。
    area_a, area_c : float
        A/C 段的 MACD 柱面积。
    ratio : float
        `area_c / area_a`。
    known_index : int | None
        C 段可知的 K 线位置。
    """

    index: int
    price: float
    kind: DivergenceKind
    direction: BiDirection
    area_a: float
    area_c: float
    ratio: float
    known_index: int | None


@dataclass(frozen=True, slots=True)
class ChanlunSignal:
    """一类买点、二类买点或三类买卖点。

    Attributes
    ----------
    index, price : int / float
        信号 K 线位置与价格。
    kind : SignalKind
        `buy1/sell1/buy2/sell2/buy3/sell3`。
    source : str
        触发来源：`divergence` / `bi` / `zhongshu`。
    confirmed : bool
        是否已确认；当前只输出已确认信号。
    known_index : int | None
        触发对象确认的 K 线位置。
    """

    index: int
    price: float
    kind: SignalKind
    source: str
    confirmed: bool
    known_index: int | None


@dataclass(frozen=True, slots=True)
class ChanlunResult:
    """一次缠论分析的完整输出；不持有 DataFrame，不落库。"""

    bis: tuple[Bi, ...]
    segments: tuple[Segment, ...]
    zhongshus: tuple[Zhongshu, ...]
    trends: tuple[TrendSpan, ...]
    divergences: tuple[Divergence, ...]
    signals: tuple[ChanlunSignal, ...]
    version: str
