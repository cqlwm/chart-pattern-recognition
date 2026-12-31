"""标的池筛选（L0.4）：可交易性 → 流动性下限 → 容量上限 → 竞争密度。

设计要点：

- **拒绝可审计**：每个被剔除的品种都带一条 `RejectReason`；池子为什么长这样
  必须能逐条解释，否则无法判断筛选规则是否在偷偷改变研究结论。
- **优先级固定**：同时违反多条时只报第一条，保证同一输入永远得到同一结果。
- **top N 是全市场排名**：名额由所有可交易 USDT 永续的 24h 成交额决定，
  不因某个品种被别的闸门拒掉而收缩——机构必争区是市场事实，不是筛选产物。
- **纯函数**：不读磁盘、不触网；历史根数需要调用方通过 `bar_counts` 注入。

口径见 `.memory/43-universe-census.md` 与 `.memory/01-system-architecture.md` 的 L0.4。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from .universe import BookTicker, ContractInfo, ContractType, Ticker24h, UnderlyingType

__all__ = [
    "DEFAULT_SCREEN_SPEC",
    "PRODUCTION_SCREEN_SPEC",
    "RejectReason",
    "ScreenResult",
    "ScreenSpec",
    "ScreenedContract",
    "market_top_n",
    "screen_universe",
    "select_by_quota",
]

#: 点差边界容差；只吸收浮点误差，不代表放宽闸门。
_SPREAD_EPSILON = 1e-9

#: 成交额分档配额（占 limit 的比例）。中段优先，头部只留少量锚点：
#: 按成交额取前 N 会把最贵、机构最密集的品种全部捡回来，等于抵消了 L0.4。
_QUOTA_SHARES: tuple[tuple[float | None, float, str], ...] = (
    (2_000_000.0, 0.10, "< $2M"),
    (10_000_000.0, 0.42, "$2–10M"),
    (50_000_000.0, 0.40, "$10–50M"),
    (None, 0.08, "≥ $50M"),
)


class RejectReason(StrEnum):
    """被剔除的原因；判定顺序即枚举声明顺序。"""

    NOT_TRADING = "not_trading"
    NOT_PERPETUAL = "not_perpetual"
    NOT_COIN = "not_coin"
    NOT_USDT = "not_usdt"
    TOO_YOUNG = "too_young"
    VOLUME_TOO_LOW = "volume_too_low"
    VOLUME_TOO_HIGH = "volume_too_high"
    IN_TOP_N = "in_top_n"
    NO_QUOTE = "no_quote"
    SPREAD_TOO_NARROW = "spread_too_narrow"
    SPREAD_TOO_WIDE = "spread_too_wide"
    HISTORY_TOO_SHORT = "history_too_short"
    TRADE_SIZE_ANOMALY = "trade_size_anomaly"


@dataclass(frozen=True, slots=True)
class ScreenSpec:
    """四层漏斗的闸门参数；改任何一个都会改变 `fingerprint()`。"""

    #: 上市天数下限；缺失 onboardDate 视同不满足。
    min_age_days: float = 90.0
    #: 24h 成交额下限；应跟随单笔仓位规模，不是固定值。
    min_quote_volume: float = 1_000_000.0
    #: 24h 成交额上限；None 表示不限，用于剔除容量过剩的品种。
    max_quote_volume: float | None = None
    #: 剔除成交额前 N 名；0 表示不排除。
    exclude_top_n: int = 0
    #: 点差带（bp）：太窄说明做市商密集，太宽说明真实流动性不足。
    min_spread_bp: float = 2.0
    max_spread_bp: float = 10.0
    #: 目标周期本地根数下限；仅当调用方提供 `bar_counts` 时生效。
    min_history_bars: int = 500
    #: 平均单笔金额上限；None 表示关闭。未验证的启发式，只用于事后排查。
    max_avg_trade_usd: float | None = None
    #: 最多返回多少个，按成交额降序截断。
    max_results: int = 100

    def __post_init__(self) -> None:
        if self.min_age_days < 0.0:
            raise ValueError("min_age_days 不能为负")
        if self.min_quote_volume < 0.0:
            raise ValueError("min_quote_volume 不能为负")
        if (
            self.max_quote_volume is not None
            and self.max_quote_volume <= self.min_quote_volume
        ):
            raise ValueError("max_quote_volume 必须大于 min_quote_volume")
        if self.exclude_top_n < 0:
            raise ValueError("exclude_top_n 不能为负")
        if self.min_spread_bp < 0.0:
            raise ValueError("min_spread_bp 不能为负")
        if self.max_spread_bp <= self.min_spread_bp:
            raise ValueError("max_spread_bp 必须大于 min_spread_bp")
        if self.min_history_bars < 0:
            raise ValueError("min_history_bars 不能为负")
        if self.max_avg_trade_usd is not None and self.max_avg_trade_usd <= 0.0:
            raise ValueError("max_avg_trade_usd 必须为正或 None")
        if self.max_results < 1:
            raise ValueError("max_results 必须 >= 1")

    def fingerprint(self) -> str:
        """规格指纹；池子规则变化时旧结论必须作废。"""
        payload = "|".join(
            (
                f"age={self.min_age_days}",
                f"vol_min={self.min_quote_volume}",
                f"vol_max={self.max_quote_volume}",
                f"top_n={self.exclude_top_n}",
                f"spread_min={self.min_spread_bp}",
                f"spread_max={self.max_spread_bp}",
                f"history={self.min_history_bars}",
                f"avg_trade={self.max_avg_trade_usd}",
                f"max_results={self.max_results}",
            )
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:16]


#: 通用默认：不排除成交额头部，由调用方按场景开启。
DEFAULT_SCREEN_SPEC = ScreenSpec()
#: 生产口径：额外排除成交额前 20 名（机构必争区）。
PRODUCTION_SCREEN_SPEC = ScreenSpec(exclude_top_n=20)


@dataclass(frozen=True, slots=True)
class ScreenedContract:
    """入选品种：身份 + 判定时点看到的流动性与点差。"""

    contract: ContractInfo
    quote_volume: float
    spread_bp: float


@dataclass(frozen=True, slots=True)
class ScreenResult:
    """筛选结果。

    `passed` 是通过全部闸门的完整集合，`selected` 只是按 `max_results` 截断后的
    展示集合。两者必须分开：统计口径要用 `passed`，否则“入选 100”会把
    真正通过的 299 个说成 100 个。
    """

    selected: tuple[ScreenedContract, ...]
    passed: tuple[ScreenedContract, ...]
    rejected: tuple[tuple[str, RejectReason], ...]

    @property
    def counts(self) -> dict[RejectReason, int]:
        """按原因汇总的拒绝数量；顺序跟随 `RejectReason` 声明。"""
        tally: dict[RejectReason, int] = {}
        for _, reason in self.rejected:
            tally[reason] = tally.get(reason, 0) + 1
        return tally


def screen_universe(
    contracts: Sequence[ContractInfo],
    tickers: Sequence[Ticker24h],
    quotes: Sequence[BookTicker],
    *,
    spec: ScreenSpec = DEFAULT_SCREEN_SPEC,
    now_ms: int,
    bar_counts: Mapping[str, int] | None = None,
) -> ScreenResult:
    """按四层漏斗筛选；`now_ms` 是判定时点，不能用“今天”回测历史。"""
    volumes = {ticker.symbol: ticker.quote_volume for ticker in tickers}
    trade_counts = {ticker.symbol: ticker.count for ticker in tickers}
    books: dict[str, BookTicker] = {}
    for quote in quotes:
        books.setdefault(quote.symbol, quote)
    top_n = market_top_n(contracts, volumes, spec.exclude_top_n)

    seen: set[str] = set()
    kept: list[ScreenedContract] = []
    rejected: list[tuple[str, RejectReason]] = []
    for contract in contracts:
        if contract.symbol in seen:
            continue
        seen.add(contract.symbol)
        book = books.get(contract.symbol)
        spread = None if book is None else book.spread_bp
        reason = _reject_reason(
            contract=contract,
            volume=volumes.get(contract.symbol, 0.0),
            trade_count=trade_counts.get(contract.symbol, 0),
            spread=spread,
            top_n=top_n,
            bar_counts=bar_counts,
            spec=spec,
            now_ms=now_ms,
        )
        if reason is not None:
            rejected.append((contract.symbol, reason))
            continue
        if spread is None:  # pragma: no cover - 与 _reject_reason 的 NO_QUOTE 同步
            raise AssertionError("无点差的品种不应通过筛选")
        kept.append(
            ScreenedContract(
                contract=contract,
                quote_volume=volumes.get(contract.symbol, 0.0),
                spread_bp=spread,
            )
        )

    kept.sort(key=lambda item: (-item.quote_volume, item.contract.symbol))
    rejected.sort(key=lambda item: item[0])
    passed = tuple(kept)
    return ScreenResult(
        selected=passed[: spec.max_results],
        passed=passed,
        rejected=tuple(rejected),
    )


def market_top_n(
    contracts: Sequence[ContractInfo],
    volumes: Mapping[str, float],
    size: int,
) -> frozenset[str]:
    """全市场可交易 USDT 永续的成交额前 N 名；`size<=0` 返回空集。

    这是“机构必争区”的定义处：排名只看市场事实，与任何筛选闸门无关。
    """
    if size <= 0:
        return frozenset()
    tradable = [
        contract
        for contract in contracts
        if contract.is_trading
        and contract.contract_type is ContractType.PERPETUAL
        and contract.quote_asset == "USDT"
    ]
    tradable.sort(key=lambda item: (-volumes.get(item.symbol, 0.0), item.symbol))
    return frozenset(item.symbol for item in tradable[:size])


def select_by_quota(
    contracts: Sequence[ScreenedContract],
    *,
    limit: int,
) -> tuple[ScreenedContract, ...]:
    """按成交额分档配额选池子；同一档内优先点差更窄的品种。

    与“按成交额取前 N”的区别：后者会把最大最贵的品种全部捡回来，池子又滑回
    机构密集区。分档配额保留“容量小但够用”的原始意图——中段（$2–50M）占八成，
    头部只留少量锚点，容量最薄的一档给最小配额。

    某档实际不足时，剩余名额顺延给其它档，仍按点差优先，不让池子留空。
    """
    if limit < 1:
        raise ValueError("limit 必须 >= 1")
    buckets = _split_buckets(contracts)
    quotas = _quota_counts(limit)
    chosen: list[ScreenedContract] = []
    leftover: list[ScreenedContract] = []
    for bucket, quota in zip(buckets, quotas, strict=True):
        ranked = _rank_by_spread(bucket)
        chosen.extend(ranked[:quota])
        leftover.extend(ranked[quota:])
    missing = limit - len(chosen)
    if missing > 0:
        chosen.extend(_rank_by_spread(leftover)[:missing])
    chosen.sort(key=lambda item: (-item.quote_volume, item.contract.symbol))
    return tuple(chosen[:limit])


def _split_buckets(
    contracts: Sequence[ScreenedContract],
) -> tuple[list[ScreenedContract], ...]:
    buckets: list[list[ScreenedContract]] = [
        [] for _ in _QUOTA_SHARES
    ]
    for item in contracts:
        for index, (upper, _, _) in enumerate(_QUOTA_SHARES):
            if upper is None or item.quote_volume < upper:
                buckets[index].append(item)
                break
    return tuple(buckets)


def _rank_by_spread(
    items: Sequence[ScreenedContract],
) -> list[ScreenedContract]:
    """点差优先、成交额次之、symbol 兜底，保证同一输入永远同一顺序。"""
    return sorted(
        items,
        key=lambda item: (
            item.spread_bp,
            -item.quote_volume,
            item.contract.symbol,
        ),
    )


def _quota_counts(limit: int) -> tuple[int, ...]:
    """把 limit 按份额拆成整数配额；余数给小数部分最大的档。"""
    raw = [limit * share for _, share, _ in _QUOTA_SHARES]
    base = [int(value) for value in raw]
    remainder = limit - sum(base)
    order = sorted(
        range(len(raw)),
        key=lambda index: (-(raw[index] - base[index]), index),
    )
    for index in order[:remainder]:
        base[index] += 1
    return tuple(base)


def _reject_reason(
    *,
    contract: ContractInfo,
    volume: float,
    trade_count: int,
    spread: float | None,
    top_n: frozenset[str],
    bar_counts: Mapping[str, int] | None,
    spec: ScreenSpec,
    now_ms: int,
) -> RejectReason | None:
    """按固定顺序返回第一条不满足的闸门；全通过返回 None。"""
    if not contract.is_trading:
        return RejectReason.NOT_TRADING
    if contract.contract_type is not ContractType.PERPETUAL:
        return RejectReason.NOT_PERPETUAL
    if contract.underlying_type is not UnderlyingType.COIN:
        return RejectReason.NOT_COIN
    if contract.quote_asset != "USDT":
        return RejectReason.NOT_USDT
    age = contract.age_days(now_ms)
    if age is None or age < spec.min_age_days:
        return RejectReason.TOO_YOUNG
    if volume < spec.min_quote_volume:
        return RejectReason.VOLUME_TOO_LOW
    if spec.max_quote_volume is not None and volume > spec.max_quote_volume:
        return RejectReason.VOLUME_TOO_HIGH
    if contract.symbol in top_n:
        return RejectReason.IN_TOP_N
    if spread is None:
        return RejectReason.NO_QUOTE
    # 点差由 bid/ask 派生，浮点误差在 1e-9 量级没有经济含义，
    # 严格比较会让“正好等于阈值”的品种随机落在一侧。
    if spread < spec.min_spread_bp - _SPREAD_EPSILON:
        return RejectReason.SPREAD_TOO_NARROW
    if spread > spec.max_spread_bp + _SPREAD_EPSILON:
        return RejectReason.SPREAD_TOO_WIDE
    if bar_counts is not None:
        bars = bar_counts.get(contract.symbol, 0)
        if bars < spec.min_history_bars:
            return RejectReason.HISTORY_TOO_SHORT
    if (
        spec.max_avg_trade_usd is not None
        and trade_count > 0
        and volume / trade_count > spec.max_avg_trade_usd
    ):
        return RejectReason.TRADE_SIZE_ANOMALY
    return None
