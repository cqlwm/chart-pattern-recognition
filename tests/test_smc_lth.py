"""SMC LTH 尺度检验：价格 ZigZag 注入、同几何对照与固定 2R 证据。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.barriers import BarrierKind
from chart_pattern_recognition.analysis.event import EventRole
from chart_pattern_recognition.analysis.liquidity_sweep import (
    DEFAULT_LIQUIDITY_SWEEP_SPEC,
    ExclusionCounts,
    SweepEvent,
    detect_sweep_events,
)
from chart_pattern_recognition.analysis.pools import TargetRule
from chart_pattern_recognition.analysis.price_zigzag import (
    PriceZigzagSpec,
    detect_price_zigzag,
)
from chart_pattern_recognition.evaluation.evidence import EvidenceTier
from chart_pattern_recognition.evaluation.smc_lth_report import (
    DEFAULT_SMC_LTH_SPEC,
    SmcLthRecord,
    SmcLthSpec,
    build_evidence,
    evaluate_frame,
    spec_hash,
)
from chart_pattern_recognition.evaluation.stats import DEFAULT_STATS_CONFIG

_LTH_SPEC = DEFAULT_SMC_LTH_SPEC.sweep

_HIGHS: list[float] = [
    101,
    103,
    105,
    107,
    109,
    111,
    109,
    107,
    105,
    103,
    101,
    103,
    105,
    107,
    101.5,
    101.2,
    101,
    103,
    105,
    107,
    109,
    111,
]
_LOWS: list[float] = [
    99,
    101,
    103,
    105,
    107,
    109,
    107,
    105,
    103,
    101,
    99,
    101,
    103,
    105,
    99.2,
    99.1,
    96,
    101,
    103,
    105,
    107,
    109,
]
_CLOSES: list[float] = [
    100,
    102,
    104,
    106,
    108,
    110,
    108,
    106,
    104,
    102,
    100,
    102,
    104,
    106,
    100.5,
    100.2,
    100,
    102,
    104,
    106,
    108,
    110,
]


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": np.arange(len(_HIGHS), dtype=np.int64) * 3600,
            "open": _CLOSES,
            "high": _HIGHS,
            "low": _LOWS,
            "close": _CLOSES,
            "volume": np.ones(len(_HIGHS), dtype=np.float64),
        }
    )


def _atr() -> np.ndarray:
    return np.ones(len(_HIGHS), dtype=np.float64)


def _events() -> tuple[tuple[SweepEvent, ...], ExclusionCounts]:
    frame = _frame()
    atr = _atr()
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    swings = detect_price_zigzag(high, low, close, atr)
    return detect_sweep_events(
        frame,
        atr,
        symbol="BTCUSDT",
        interval="1h",
        spec=_LTH_SPEC,
        swings=swings,
    )


def _record(
    *,
    role: EventRole = EventRole.PRIMARY,
    trigger_time: int,
    r_net: float = 0.5,
    symbol: str = "BTCUSDT",
    interval: str = "1h",
    risk_atr: float = 2.0,
) -> SmcLthRecord:
    start = trigger_time // 3600
    return SmcLthRecord(
        symbol=symbol,
        interval=interval,
        role=role,
        direction=1,
        trigger_index=start,
        trigger_time=trigger_time,
        pair_id=f"{symbol}:{interval}:{start}",
        entry=100.0,
        stop=98.0,
        target=104.0,
        risk_atr=risk_atr,
        cost_r=0.05,
        outcome=BarrierKind.TARGET,
        exit_index=start + 5,
        r_gross=r_net + 0.05,
        r_net=r_net,
        bars_held=5,
    )


def _records(
    n: int,
    *,
    role: EventRole = EventRole.PRIMARY,
    r_net: float = 0.5,
    start_hour: int = 0,
) -> list[SmcLthRecord]:
    return [
        _record(role=role, trigger_time=(start_hour + index) * 3600, r_net=r_net)
        for index in range(n)
    ]


def test_smc_lth_stop_and_target_match_smc1_geometry() -> None:
    events, _ = _events()
    matches = [
        event
        for event in events
        if event.sweep.pair_id == "BTCUSDT:1h:10"
    ]

    assert len(matches) == 1, "应有一笔扫掉 LTH 低点的多头事件"
    sweep = matches[0].sweep
    assert sweep.direction == 1
    assert sweep.role is EventRole.PRIMARY
    assert sweep.entry_price == pytest.approx(100.0)
    assert sweep.sweep_extreme == pytest.approx(96.0)
    assert sweep.stop_price == pytest.approx(95.75), "止损在扫针外侧 0.25 ATR"
    assert sweep.risk == pytest.approx(4.25)
    assert sweep.risk_atr == pytest.approx(4.25)
    assert sweep.target_price == pytest.approx(108.5), "fixed_2r 目标"
    assert sweep.rr == pytest.approx(2.0)


def test_smc_lth_control_is_first_retest_not_break() -> None:
    events, counts = _events()
    sweep = next(
        event.sweep for event in events if event.sweep.pair_id == "BTCUSDT:1h:10"
    )
    event = next(
        item for item in events if item.sweep.pair_id == sweep.pair_id
    )

    assert event.control is not None
    control = event.control
    assert control.role is EventRole.CONTROL
    assert control.pair_id == sweep.pair_id
    assert control.trigger_index == 14, "对照取首次回踩未破，而不是更晚的破位根"
    assert control.entry_price == pytest.approx(100.5)
    assert control.stop_price == pytest.approx(98.95)
    assert counts.no_control == 0


def test_evaluate_frame_uses_price_zigzag_and_fixed_2r() -> None:
    records, counts = evaluate_frame(
        _frame(), _atr(), symbol="BTCUSDT", interval="1h"
    )

    matches = [
        item
        for item in records
        if item.role is EventRole.PRIMARY and item.pair_id == "BTCUSDT:1h:10"
    ]
    assert len(matches) == 1
    record = matches[0]
    assert (record.entry, record.stop, record.target) == (100.0, 95.75, 108.5)
    assert record.risk_atr == pytest.approx(4.25)
    assert counts.candidates > 0


def test_build_evidence_produces_single_fixed_2r_record() -> None:
    records = _records(250, r_net=0.5) + _records(
        250, role=EventRole.CONTROL, r_net=-0.5, start_hour=1000
    )

    evidence = build_evidence(
        records,
        ExclusionCounts(candidates=250),
        generated_at="2026-11-13T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-11-01T00:00:00+00:00",
        m=6,
    )

    assert len(evidence.records) == 1
    record = evidence.records[0]
    assert record.hypothesis_id == "SMC1_LTH_SWEEP_2R"
    assert record.family == "smc"
    assert record.n == 250
    assert record.baseline_n == 250
    assert record.extras["target_rule"] == "fixed_2r"
    assert evidence.config["m"] == 6


def test_spec_hash_changes_with_k() -> None:
    base = spec_hash(DEFAULT_SMC_LTH_SPEC, DEFAULT_STATS_CONFIG)
    wider = spec_hash(
        replace(DEFAULT_SMC_LTH_SPEC, zigzag=PriceZigzagSpec(k=4.0)),
        DEFAULT_STATS_CONFIG,
    )

    assert base != wider, "k 是规则的一部分，必须进入 spec_hash"


def test_smc_lth_rejects_non_fixed_2r_sweep() -> None:
    with pytest.raises(ValueError, match="fixed_2r"):
        SmcLthSpec(
            sweep=replace(DEFAULT_LIQUIDITY_SWEEP_SPEC, target_rule=TargetRule.POOL)
        )


def test_a_tier_requires_five_positive_symbols() -> None:
    symbols = (
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
        "BNBUSDT",
        "XRPUSDT",
        "DOGEUSDT",
        "ADAUSDT",
        "LINKUSDT",
    )
    records: list[SmcLthRecord] = []
    for offset, symbol in enumerate(symbols):
        primary_r = 1.5 if offset < 4 else -0.1
        records.extend(
            _record(
                trigger_time=(offset * 2 + hour * 16) * 3600,
                r_net=primary_r,
                symbol=symbol,
                interval="1h" if hour % 2 == 0 else "4h",
            )
            for hour in range(30)
        )
        records.extend(
            _record(
                role=EventRole.CONTROL,
                trigger_time=(offset * 2 + hour * 16 + 1) * 3600,
                r_net=-0.5,
                symbol=symbol,
                interval="1h" if hour % 2 == 0 else "4h",
            )
            for hour in range(30)
        )

    evidence = build_evidence(
        records,
        ExclusionCounts(candidates=240),
        generated_at="2026-11-13T00:00:00+00:00",
        data_start="2018-01-01T00:00:00+00:00",
        data_end="2026-11-01T00:00:00+00:00",
        m=6,
    )

    record = evidence.records[0]
    assert record.positive_symbols == 4, "4 个品种为正"
    assert record.tier is EvidenceTier.B, "共享判定器允许 4/8，但本实验收紧到 5/8"
    assert "正品种 4" in record.reason
