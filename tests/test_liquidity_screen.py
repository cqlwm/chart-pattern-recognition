"""标的池筛选（`derivatives/liquidity_screen.py`）的单元测试。

覆盖四层漏斗的每一道闸门、拒绝原因的固定优先级、以及“全市场排名”语义：
top N 名额由所有可交易 USDT 永续决定，与某个品种是否通过其它闸门无关。
"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.derivatives.liquidity_screen import (
    DEFAULT_SCREEN_SPEC,
    RejectReason,
    ScreenedContract,
    ScreenResult,
    ScreenSpec,
    screen_universe,
    select_by_quota,
)
from chart_pattern_recognition.derivatives.universe import (
    BookTicker,
    ContractInfo,
    ContractStatus,
    ContractType,
    Ticker24h,
    UnderlyingType,
)

NOW_MS = 1_766_000_000_000
DAY_MS = 86_400_000


def _contract(
    symbol: str,
    *,
    status: ContractStatus = ContractStatus.TRADING,
    contract_type: ContractType = ContractType.PERPETUAL,
    underlying: UnderlyingType = UnderlyingType.COIN,
    quote: str = "USDT",
    age_days: float = 365.0,
) -> ContractInfo:
    return ContractInfo(
        symbol=symbol,
        base_asset=symbol.removesuffix("USDT"),
        quote_asset=quote,
        margin_asset=quote,
        underlying_type=underlying,
        underlying_sub_type="",
        contract_type=contract_type,
        status=status,
        onboard_ms=NOW_MS - int(age_days * DAY_MS),
        delivery_ms=None,
        tick_size=0.01,
        step_size=0.001,
        min_notional=5.0,
    )


def _ticker(symbol: str, volume: float, count: int = 20_000) -> Ticker24h:
    return Ticker24h(
        symbol=symbol,
        last_price=1.0,
        change_pct=0.0,
        quote_volume=volume,
        count=count,
        high=1.05,
        low=0.95,
    )


def _quote(symbol: str, spread: float = 5.0, mid: float = 1.0) -> BookTicker:
    half = mid * spread / 2.0 / 10_000.0
    return BookTicker(symbol=symbol, bid=mid - half, ask=mid + half, time=NOW_MS)


def _screen(
    contracts: list[ContractInfo],
    tickers: list[Ticker24h],
    quotes: list[BookTicker],
    *,
    spec: ScreenSpec = DEFAULT_SCREEN_SPEC,
    bar_counts: dict[str, int] | None = None,
) -> ScreenResult:
    return screen_universe(
        contracts,
        tickers,
        quotes,
        spec=spec,
        now_ms=NOW_MS,
        bar_counts=bar_counts,
    )


# ---------- 正常路径 ----------


def test_selects_contract_passing_every_gate() -> None:
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT", 5.0)],
    )
    assert [item.contract.symbol for item in result.selected] == ["AAAUSDT"]
    assert result.rejected == ()


def test_selected_sorted_by_volume_desc() -> None:
    result = _screen(
        [_contract("AAAUSDT"), _contract("BBBUSDT"), _contract("CCCUSDT")],
        [
            _ticker("AAAUSDT", 2_000_000.0),
            _ticker("BBBUSDT", 9_000_000.0),
            _ticker("CCCUSDT", 5_000_000.0),
        ],
        [_quote("AAAUSDT"), _quote("BBBUSDT"), _quote("CCCUSDT")],
    )
    assert [item.contract.symbol for item in result.selected] == [
        "BBBUSDT",
        "CCCUSDT",
        "AAAUSDT",
    ]


# ---------- 边界条件 ----------


def test_volume_exactly_at_floor_is_kept() -> None:
    spec = ScreenSpec(min_quote_volume=1_000_000.0)
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 1_000_000.0)],
        [_quote("AAAUSDT")],
        spec=spec,
    )
    assert [item.contract.symbol for item in result.selected] == ["AAAUSDT"]


def test_volume_exactly_at_cap_is_kept() -> None:
    spec = ScreenSpec(max_quote_volume=50_000_000.0)
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 50_000_000.0)],
        [_quote("AAAUSDT")],
        spec=spec,
    )
    assert [item.contract.symbol for item in result.selected] == ["AAAUSDT"]


def test_age_exactly_at_floor_is_kept() -> None:
    spec = ScreenSpec(min_age_days=90.0)
    result = _screen(
        [_contract("AAAUSDT", age_days=90.0)],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
        spec=spec,
    )
    assert [item.contract.symbol for item in result.selected] == ["AAAUSDT"]


@pytest.mark.parametrize("spread", [2.0, 10.0])
def test_spread_exactly_at_band_edges_is_kept(spread: float) -> None:
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT", spread)],
    )
    assert [item.contract.symbol for item in result.selected] == ["AAAUSDT"]


@pytest.mark.parametrize(
    ("spread", "reason"),
    [
        (1.99, RejectReason.SPREAD_TOO_NARROW),
        (10.01, RejectReason.SPREAD_TOO_WIDE),
    ],
)
def test_spread_outside_band_is_rejected(
    spread: float, reason: RejectReason
) -> None:
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT", spread)],
    )
    assert result.selected == ()
    assert result.rejected == (("AAAUSDT", reason),)


# ---------- 四层漏斗 ----------


def test_rejects_non_trading_contract() -> None:
    result = _screen(
        [_contract("AAAUSDT", status=ContractStatus.SETTLING)],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
    )
    assert result.rejected == (("AAAUSDT", RejectReason.NOT_TRADING),)


def test_rejects_quarterly_contract() -> None:
    result = _screen(
        [_contract("AAAUSDT", contract_type=ContractType.CURRENT_QUARTER)],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
    )
    assert result.rejected == (("AAAUSDT", RejectReason.NOT_PERPETUAL),)


def test_rejects_non_coin_underlying() -> None:
    result = _screen(
        [_contract("AAAUSDT", underlying=UnderlyingType.EQUITY)],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
    )
    assert result.rejected == (("AAAUSDT", RejectReason.NOT_COIN),)


def test_rejects_non_usdt_quote() -> None:
    result = _screen(
        [_contract("AAAUSDC", quote="USDC")],
        [_ticker("AAAUSDC", 5_000_000.0)],
        [_quote("AAAUSDC")],
    )
    assert result.rejected == (("AAAUSDC", RejectReason.NOT_USDT),)


def test_rejects_volume_below_floor() -> None:
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 999_999.0)],
        [_quote("AAAUSDT")],
    )
    assert result.rejected == (("AAAUSDT", RejectReason.VOLUME_TOO_LOW),)


def test_rejects_volume_above_cap() -> None:
    spec = ScreenSpec(max_quote_volume=50_000_000.0)
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 50_000_001.0)],
        [_quote("AAAUSDT")],
        spec=spec,
    )
    assert result.rejected == (("AAAUSDT", RejectReason.VOLUME_TOO_HIGH),)


def test_rejects_contract_younger_than_min_age() -> None:
    result = _screen(
        [_contract("AAAUSDT", age_days=89.0)],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
    )
    assert result.rejected == (("AAAUSDT", RejectReason.TOO_YOUNG),)


def test_rejects_contract_without_onboard_date() -> None:
    contract = _contract("AAAUSDT")
    undated = ContractInfo(
        symbol=contract.symbol,
        base_asset=contract.base_asset,
        quote_asset=contract.quote_asset,
        margin_asset=contract.margin_asset,
        underlying_type=contract.underlying_type,
        underlying_sub_type=contract.underlying_sub_type,
        contract_type=contract.contract_type,
        status=contract.status,
        onboard_ms=None,
        delivery_ms=None,
        tick_size=contract.tick_size,
        step_size=contract.step_size,
        min_notional=contract.min_notional,
    )
    result = _screen(
        [undated],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
    )
    assert result.rejected == (("AAAUSDT", RejectReason.TOO_YOUNG),)


def test_rejects_top_n_by_volume() -> None:
    spec = ScreenSpec(exclude_top_n=2)
    symbols = [f"S{index}USDT" for index in range(4)]
    result = _screen(
        [_contract(symbol) for symbol in symbols],
        [
            _ticker(symbol, 10_000_000.0 - index * 1_000_000.0)
            for index, symbol in enumerate(symbols)
        ],
        [_quote(symbol) for symbol in symbols],
        spec=spec,
    )
    assert [item.contract.symbol for item in result.selected] == [
        "S2USDT",
        "S3USDT",
    ]
    assert result.counts[RejectReason.IN_TOP_N] == 2


def test_top_n_ranking_is_market_wide() -> None:
    """被其它闸门拒掉的品种仍占用 top 名额，排名不因筛选结果收缩。"""
    spec = ScreenSpec(exclude_top_n=1)
    result = _screen(
        [
            _contract("AAAUSDT", age_days=10.0),
            _contract("BBBUSDT"),
        ],
        [
            _ticker("AAAUSDT", 99_000_000.0),
            _ticker("BBBUSDT", 5_000_000.0),
        ],
        [_quote("AAAUSDT"), _quote("BBBUSDT")],
        spec=spec,
    )
    assert [item.contract.symbol for item in result.selected] == ["BBBUSDT"]
    assert result.rejected == (("AAAUSDT", RejectReason.TOO_YOUNG),)


def test_exclude_top_n_zero_keeps_every_rank() -> None:
    spec = ScreenSpec(exclude_top_n=0)
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
        spec=spec,
    )
    assert [item.contract.symbol for item in result.selected] == ["AAAUSDT"]


def test_rejects_missing_quote() -> None:
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [],
    )
    assert result.rejected == (("AAAUSDT", RejectReason.NO_QUOTE),)


def test_rejects_missing_ticker() -> None:
    result = _screen([_contract("AAAUSDT")], [], [_quote("AAAUSDT")])
    assert result.rejected == (("AAAUSDT", RejectReason.VOLUME_TOO_LOW),)


# ---------- 优先级 ----------


def test_reject_reason_follows_fixed_priority() -> None:
    """同时违反多条时只报第一条：可交易性先于流动性。"""
    result = _screen(
        [_contract("AAAUSDT", status=ContractStatus.SETTLING)],
        [_ticker("AAAUSDT", 1.0)],
        [],
    )
    assert result.rejected == (("AAAUSDT", RejectReason.NOT_TRADING),)


def test_top_n_precedes_spread_check() -> None:
    """成交额排名先于点差判定，避免一句话两个原因。"""
    spec = ScreenSpec(exclude_top_n=1)
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT", 50.0)],
        spec=spec,
    )
    assert result.rejected == (("AAAUSDT", RejectReason.IN_TOP_N),)


# ---------- 幂等与隔离 ----------


def test_repeated_calls_return_identical_result() -> None:
    contracts = [_contract("AAAUSDT"), _contract("BBBUSDT")]
    tickers = [_ticker("AAAUSDT", 5_000_000.0), _ticker("BBBUSDT", 700_000.0)]
    quotes = [_quote("AAAUSDT"), _quote("BBBUSDT")]
    first = _screen(contracts, tickers, quotes)
    second = _screen(contracts, tickers, quotes)
    assert first == second


def test_one_rejected_symbol_does_not_affect_others() -> None:
    result = _screen(
        [_contract("AAAUSDT"), _contract("BBBUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0), _ticker("BBBUSDT", 10_000.0)],
        [_quote("AAAUSDT"), _quote("BBBUSDT")],
    )
    assert [item.contract.symbol for item in result.selected] == ["AAAUSDT"]
    assert result.rejected == (("BBBUSDT", RejectReason.VOLUME_TOO_LOW),)


# ---------- 空值 ----------


def test_empty_inputs_return_empty_result() -> None:
    result = _screen([], [], [])
    assert result.selected == ()
    assert result.rejected == ()
    assert result.counts == {}


def test_max_results_truncates_after_sorting() -> None:
    spec = ScreenSpec(max_results=1)
    result = _screen(
        [_contract("AAAUSDT"), _contract("BBBUSDT")],
        [_ticker("AAAUSDT", 2_000_000.0), _ticker("BBBUSDT", 9_000_000.0)],
        [_quote("AAAUSDT"), _quote("BBBUSDT")],
        spec=spec,
    )
    assert [item.contract.symbol for item in result.selected] == ["BBBUSDT"]
    assert [item.contract.symbol for item in result.passed] == [
        "BBBUSDT",
        "AAAUSDT",
    ], "passed 必须保留全部通过者，截断只作用于 selected"


# ---------- 可选闸门 ----------


def test_history_gate_is_skipped_without_bar_counts() -> None:
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
    )
    assert [item.contract.symbol for item in result.selected] == ["AAAUSDT"]


def test_rejects_short_history_when_bar_counts_given() -> None:
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
        bar_counts={"AAAUSDT": 499},
    )
    assert result.rejected == (("AAAUSDT", RejectReason.HISTORY_TOO_SHORT),)


def test_history_exactly_at_floor_is_kept() -> None:
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0)],
        [_quote("AAAUSDT")],
        bar_counts={"AAAUSDT": 500},
    )
    assert [item.contract.symbol for item in result.selected] == ["AAAUSDT"]


def test_avg_trade_gate_is_off_by_default() -> None:
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 100_000_000.0, count=10)],
        [_quote("AAAUSDT")],
    )
    assert [item.contract.symbol for item in result.selected] == ["AAAUSDT"]


def test_avg_trade_gate_rejects_when_enabled() -> None:
    spec = ScreenSpec(max_avg_trade_usd=50_000.0)
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 100_000_000.0, count=10)],
        [_quote("AAAUSDT")],
        spec=spec,
    )
    assert result.rejected == (("AAAUSDT", RejectReason.TRADE_SIZE_ANOMALY),)


def test_avg_trade_gate_skips_zero_count() -> None:
    spec = ScreenSpec(max_avg_trade_usd=50_000.0)
    result = _screen(
        [_contract("AAAUSDT")],
        [_ticker("AAAUSDT", 5_000_000.0, count=0)],
        [_quote("AAAUSDT")],
        spec=spec,
    )
    assert [item.contract.symbol for item in result.selected] == ["AAAUSDT"]


# ---------- 规格校验与指纹 ----------


def test_spec_rejects_inverted_spread_band() -> None:
    with pytest.raises(ValueError):
        ScreenSpec(min_spread_bp=10.0, max_spread_bp=2.0)


def test_spec_rejects_negative_exclude_top_n() -> None:
    with pytest.raises(ValueError):
        ScreenSpec(exclude_top_n=-1)


def test_spec_rejects_cap_below_floor() -> None:
    with pytest.raises(ValueError):
        ScreenSpec(min_quote_volume=10_000_000.0, max_quote_volume=1_000_000.0)


def test_fingerprint_is_stable_for_same_spec() -> None:
    assert ScreenSpec().fingerprint() == ScreenSpec().fingerprint()


def test_fingerprint_changes_when_spec_changes() -> None:
    assert ScreenSpec().fingerprint() != ScreenSpec(
        min_spread_bp=3.0
    ).fingerprint()


def test_fingerprint_is_short_and_hex() -> None:
    value = ScreenSpec().fingerprint()
    assert len(value) == 16
    int(value, 16)


# ---------- 分档配额选择 ----------


def _screened(
    symbol: str, volume: float, spread: float = 5.0
) -> ScreenedContract:
    return ScreenedContract(
        contract=_contract(symbol),
        quote_volume=volume,
        spread_bp=spread,
    )


def _bucket_of(volume: float) -> str:
    if volume < 2_000_000.0:
        return "low"
    if volume < 10_000_000.0:
        return "mid"
    if volume < 50_000_000.0:
        return "high"
    return "top"


def _bucket_counts(items: list[ScreenedContract]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        key = _bucket_of(item.quote_volume)
        counts[key] = counts.get(key, 0) + 1
    return counts


def _pool() -> list[ScreenedContract]:
    """四档都远超配额，用于验证配额本身。"""
    items: list[ScreenedContract] = []
    for index in range(20):
        items.append(_screened(f"LOW{index}USDT", 1_500_000.0 - index * 1_000))
    for index in range(60):
        items.append(_screened(f"MID{index}USDT", 5_000_000.0 + index * 1_000))
    for index in range(50):
        items.append(_screened(f"HIGH{index}USDT", 20_000_000.0 + index * 1_000))
    for index in range(15):
        items.append(_screened(f"TOP{index}USDT", 60_000_000.0 + index * 1_000))
    return items


def test_quota_splits_100_into_expected_buckets() -> None:
    chosen = select_by_quota(_pool(), limit=100)

    assert len(chosen) == 100
    assert _bucket_counts(list(chosen)) == {
        "low": 10,
        "mid": 42,
        "high": 40,
        "top": 8,
    }


def test_quota_prefers_narrower_spread_within_bucket() -> None:
    """mid 档内点差更窄的品种先占满配额。"""
    items = [
        _screened(f"MID{index}USDT", 5_000_000.0, spread=9.0)
        for index in range(50)
    ]
    items += [
        _screened(f"TIGHT{index}USDT", 5_000_000.0, spread=2.5)
        for index in range(42)
    ]
    # 其余三档刚好填满各自配额，避免触发跨档补位、干扰本测试
    items += [
        _screened(f"LOW{index}USDT", 1_500_000.0, spread=3.0)
        for index in range(10)
    ]
    items += [
        _screened(f"HIGH{index}USDT", 20_000_000.0, spread=3.0)
        for index in range(40)
    ]
    items += [
        _screened(f"TOP{index}USDT", 60_000_000.0, spread=3.0)
        for index in range(8)
    ]

    chosen = select_by_quota(items, limit=100)
    picked = {item.contract.symbol for item in chosen}

    assert all(
        f"TIGHT{index}USDT" in picked for index in range(42)
    ), "同一档内必须先取点差更窄的品种"
    assert not any(
        f"MID{index}USDT" in picked for index in range(50)
    ), "mid 档配额已被点差更窄的品种占满"


def test_quota_backfills_when_bucket_is_short() -> None:
    items = [
        _screened(f"MID{index}USDT", 5_000_000.0) for index in range(5)
    ]

    chosen = select_by_quota(items, limit=100)

    assert len(chosen) == 5, "某档不足时应从其他档补齐，而不是留空"


def test_quota_backfill_also_prefers_narrow_spread() -> None:
    """补位时同样按点差优先，不是按成交额大小。"""
    items = [
        _screened("WIDEUSDT", 5_000_000.0, spread=9.5),
        _screened("TIGHTUSDT", 6_000_000.0, spread=2.2),
    ]

    chosen = select_by_quota(items, limit=1)

    assert chosen[0].contract.symbol == "TIGHTUSDT"


def test_quota_never_exceeds_limit() -> None:
    for limit in (1, 3, 7, 50, 100, 143):
        chosen = select_by_quota(_pool(), limit=limit)
        assert len(chosen) <= limit, f"limit={limit} 时返回了 {len(chosen)} 个"


def test_quota_handles_small_limit_without_negative_counts() -> None:
    chosen = select_by_quota(_pool(), limit=1)

    assert len(chosen) == 1


def test_quota_result_is_sorted_by_volume_desc() -> None:
    chosen = select_by_quota(_pool(), limit=100)
    volumes = [item.quote_volume for item in chosen]

    assert volumes == sorted(volumes, reverse=True)


def test_quota_is_deterministic() -> None:
    assert select_by_quota(_pool(), limit=100) == select_by_quota(
        _pool(), limit=100
    )


def test_quota_handles_empty_input() -> None:
    assert select_by_quota([], limit=100) == ()


def test_quota_rejects_non_positive_limit() -> None:
    with pytest.raises(ValueError):
        select_by_quota(_pool(), limit=0)
