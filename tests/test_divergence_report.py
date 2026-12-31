"""背离评估层测试：闸一（方向命中率）、屏障口径、统计聚合与台账幂等。

口径见 `.memory/30-preregistration-divergence.md`。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.barriers import BarrierKind
from chart_pattern_recognition.analysis.divergence import (
    DEFAULT_DIVERGENCE_SPEC,
    DivergenceKind,
    DivergenceSpec,
)
from chart_pattern_recognition.analysis.event import EventRole
from chart_pattern_recognition.core.evidence_tier import EvidenceTier
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.evaluation.divergence_report import (
    DivergenceRecord,
    GateOneResult,
    evaluate_frame,
    gate_one,
    lag_summary,
    main,
    record_trials,
    summarize_kind,
)
from chart_pattern_recognition.research.evidence import EvidenceFile, EvidenceRecord
from chart_pattern_recognition.research.ledger import TrialLedger


def _frame(n: int, *, seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.8, n))
    close = np.abs(close) + 1.0
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600,
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(100.0, 1000.0, n),
        }
    )


def _record(
    *,
    role: EventRole,
    r_net: float | None,
    direction: int = 1,
    symbol: str = "BTCUSDT",
    interval: str = "1h",
    trigger_index: int = 10,
    trigger_time: int = 1_700_000_000,
    exit_index: int = 20,
    lag_atr: float = -4.0,
) -> DivergenceRecord:
    return DivergenceRecord(
        symbol=symbol,
        interval=interval,
        role=role,
        kind=DivergenceKind.HIDDEN,
        direction=direction,
        trigger_index=trigger_index,
        trigger_time=trigger_time,
        exit_index=exit_index,
        entry=100.0,
        stop=99.0,
        target=102.0,
        risk_atr=1.0,
        cost_r=0.14,
        outcome=BarrierKind.TARGET,
        r_gross=None if r_net is None else r_net + 0.14,
        r_net=r_net,
        bars_held=exit_index - trigger_index,
        lag_atr=lag_atr,
        first_index=trigger_index - 30,
        second_index=trigger_index - 5,
        second_price=98.0,
    )


# ── 闸一：方向命中率（不计成本）──────────────────────────────────────


def test_gate_one_passes_when_primary_hits_more_than_control() -> None:
    records = [
        _record(role=EventRole.PRIMARY, r_net=1.0, direction=1),
        _record(role=EventRole.PRIMARY, r_net=1.0, direction=1),
        _record(role=EventRole.CONTROL, r_net=-1.0, direction=1),
        _record(role=EventRole.CONTROL, r_net=-1.0, direction=1),
    ]

    result = gate_one(records)

    assert isinstance(result, GateOneResult)
    assert result.primary_hit == 1.0
    assert result.control_hit == 0.0
    assert result.passed is True, "本体命中率高于对照 → 闸一通过"


def test_gate_one_fails_when_control_hits_at_least_as_much() -> None:
    records = [
        _record(role=EventRole.PRIMARY, r_net=-1.0, direction=1),
        _record(role=EventRole.CONTROL, r_net=1.0, direction=1),
        _record(role=EventRole.CONTROL, r_net=1.0, direction=1),
    ]

    result = gate_one(records)

    assert result.passed is False, "本体命中率不高于对照 → 闸一否决"


def test_gate_one_fails_on_tie() -> None:
    """平手必须判否：闸一是"是否加了信息"，相等等于没加。"""
    records = [
        _record(role=EventRole.PRIMARY, r_net=1.0, direction=1),
        _record(role=EventRole.CONTROL, r_net=1.0, direction=1),
    ]

    result = gate_one(records)

    assert result.passed is False, "命中率相等 → 没有增量信息，必须判否"


def test_gate_one_uses_direction_adjusted_sign() -> None:
    """方向命中看的是 r_net 符号，方向本身已体现在 r_net 里。"""
    records = [
        _record(role=EventRole.PRIMARY, r_net=0.5, direction=-1),
        _record(role=EventRole.PRIMARY, r_net=-0.5, direction=-1),
        _record(role=EventRole.CONTROL, r_net=-0.5, direction=-1),
        _record(role=EventRole.CONTROL, r_net=-0.5, direction=-1),
    ]

    result = gate_one(records)

    assert result.primary_hit == 0.5
    assert result.control_hit == 0.0
    assert result.passed is True


def test_gate_one_ignores_unresolved_records() -> None:
    records = [
        _record(role=EventRole.PRIMARY, r_net=1.0),
        _record(role=EventRole.PRIMARY, r_net=None),
        _record(role=EventRole.CONTROL, r_net=-1.0),
        _record(role=EventRole.CONTROL, r_net=None),
    ]

    result = gate_one(records)

    assert result.primary_n == 1, "未判定样本不得进入闸一"
    assert result.control_n == 1


def test_gate_one_is_insufficient_without_control() -> None:
    records = [_record(role=EventRole.PRIMARY, r_net=1.0)]

    result = gate_one(records)

    assert result.passed is False, "缺对照时不得判通过"
    assert result.control_n == 0


def test_gate_one_is_insufficient_when_primary_empty() -> None:
    records = [_record(role=EventRole.CONTROL, r_net=-1.0)]

    result = gate_one(records)

    assert result.passed is False
    assert result.primary_n == 0


def test_gate_one_reports_counts_and_rates() -> None:
    records = [
        _record(role=EventRole.PRIMARY, r_net=1.0),
        _record(role=EventRole.PRIMARY, r_net=-1.0),
        _record(role=EventRole.PRIMARY, r_net=1.0),
        _record(role=EventRole.CONTROL, r_net=-1.0),
    ]

    result = gate_one(records)

    assert result.primary_n == 3
    assert result.control_n == 1
    assert result.primary_hit == pytest.approx(2 / 3)


# ── 滞后分布 ──────────────────────────────────────────────────────────


def test_lag_summary_reports_quantiles() -> None:
    records = [
        _record(role=EventRole.PRIMARY, r_net=1.0, lag_atr=-4.0),
        _record(role=EventRole.PRIMARY, r_net=1.0, lag_atr=-2.0),
        _record(role=EventRole.PRIMARY, r_net=1.0, lag_atr=-6.0),
    ]

    summary = lag_summary(records)

    assert summary.n == 3
    assert summary.median == pytest.approx(-4.0)
    # numpy 线性插值：n=3 时 p5 = -6 + 0.1*(−4+6) = -5.8
    assert summary.p5 == pytest.approx(-5.8)
    assert summary.p95 == pytest.approx(-2.2)


def test_lag_summary_on_empty_records() -> None:
    summary = lag_summary([])

    assert summary.n == 0
    assert summary.median is None
    assert summary.p5 is None
    assert summary.p95 is None


# ── 单数据集评估 ──────────────────────────────────────────────────────


def test_evaluate_frame_produces_records_with_both_roles() -> None:
    frame = _frame(1200)

    records, exclusions = evaluate_frame(frame, symbol="BTCUSDT", interval="1h")

    roles = {item.role for item in records}
    assert roles == {EventRole.PRIMARY, EventRole.CONTROL}, (
        f"本体与对照都必须产出，实际角色 {roles}"
    )
    assert exclusions.candidates > 0, "候选对必须非零"


def test_evaluate_frame_records_carry_lag_and_geometry() -> None:
    frame = _frame(1200)

    records, _ = evaluate_frame(frame, symbol="BTCUSDT", interval="1h")

    assert records, "样本必须非空"
    for item in records:
        assert item.trigger_index >= 0
        assert item.second_index < item.trigger_index, (
            "第二折点极值必须在入场之前"
        )
        assert np.isfinite(item.lag_atr), "滞后必须是有限值"
        assert item.risk_atr == pytest.approx(1.0), "固定 1×ATR 止损 → risk_atr 恒为 1"


def test_evaluate_frame_entry_is_confirm_close() -> None:
    frame = _frame(1200)

    records, _ = evaluate_frame(frame, symbol="BTCUSDT", interval="1h")

    close = frame["close"].to_numpy(dtype=np.float64)
    for item in records:
        assert item.entry == pytest.approx(float(close[item.trigger_index])), (
            "入场价必须是确认根收盘价"
        )


def test_evaluate_frame_barrier_matches_spec() -> None:
    frame = _frame(1200)

    records, _ = evaluate_frame(frame, symbol="BTCUSDT", interval="1h")

    atr = _atr_of(frame)
    for item in records:
        a = float(atr[item.trigger_index])
        assert item.stop == pytest.approx(
            item.entry - item.direction * DEFAULT_DIVERGENCE_SPEC.stop_atr * a
        ), "止损必须是入场价 ∓ 1×ATR"
        assert item.target == pytest.approx(
            item.entry + item.direction * DEFAULT_DIVERGENCE_SPEC.target_atr * a
        ), "目标必须是入场价 ± 2×ATR"


def _atr_of(frame: pd.DataFrame) -> np.ndarray:
    from chart_pattern_recognition.core.atr import atr_series

    return atr_series(
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
        frame["close"].to_numpy(dtype=np.float64),
        period=8,
    )


def test_evaluate_frame_respects_kinds_filter() -> None:
    frame = _frame(1200)

    hidden, _ = evaluate_frame(
        frame, symbol="BTCUSDT", interval="1h", kinds=(DivergenceKind.HIDDEN,)
    )

    assert hidden, "隐藏背离样本必须非空"
    assert all(item.kind is DivergenceKind.HIDDEN for item in hidden), (
        "只请求 HIDDEN 时不得混入 REGULAR"
    )


def test_evaluate_frame_on_short_frame_returns_empty() -> None:
    records, exclusions = evaluate_frame(_frame(30), symbol="BTCUSDT", interval="1h")

    assert not records
    assert exclusions.candidates == 0


def test_evaluate_frame_raises_on_missing_columns() -> None:
    frame = _frame(200).drop(columns=["volume"])

    with pytest.raises(ValueError, match="缺少字段"):
        evaluate_frame(frame, symbol="BTCUSDT", interval="1h")


# ── 统计聚合 ──────────────────────────────────────────────────────────


def test_summarize_kind_separates_primary_and_control() -> None:
    records = [
        _record(role=EventRole.PRIMARY, r_net=1.0, symbol="BTCUSDT"),
        _record(role=EventRole.PRIMARY, r_net=1.0, symbol="ETHUSDT"),
        _record(role=EventRole.CONTROL, r_net=-1.0, symbol="BTCUSDT"),
        _record(role=EventRole.CONTROL, r_net=-1.0, symbol="ETHUSDT"),
    ]

    stats = summarize_kind(records, intervals=("1h",), train_share=0.7)

    assert stats.distribution.n == 2, "本体样本数"
    assert stats.baseline is not None
    assert stats.baseline.n == 2, "对照样本数"
    assert stats.lift is not None
    assert stats.lift == pytest.approx(2.0), "lift = 本体均值 − 对照均值"


def test_summarize_kind_ignores_unresolved_records() -> None:
    records = [
        _record(role=EventRole.PRIMARY, r_net=1.0),
        _record(role=EventRole.PRIMARY, r_net=None),
        _record(role=EventRole.CONTROL, r_net=-1.0),
    ]

    stats = summarize_kind(records, intervals=("1h",), train_share=0.7)

    assert stats.distribution.n == 1, "未判定样本不进入统计"


# ── 台账幂等 ──────────────────────────────────────────────────────────


def _evidence(spec_hash: str) -> EvidenceFile:
    return EvidenceFile(
        generated_at="2026-12-04T00:00:00+00:00",
        data_start="2019-12-01T00:00:00+00:00",
        data_end="2026-12-01T00:00:00+00:00",
        config={"m": 1},
        records=(
            EvidenceRecord(
                hypothesis_id="H-DIVERGENCE-001",
                version="divergence-v1",
                family="divergence",
                market=Market.SPOT,
                tier=EvidenceTier.INSUFFICIENT,
                reason="测试",
                spec_hash=spec_hash,
                data_start="2019-12-01T00:00:00+00:00",
                data_end="2026-12-01T00:00:00+00:00",
                n=10,
                mean=0.1,
                median=0.1,
                win_rate=0.5,
                ci_low=-0.1,
                ci_high=0.3,
            ),
        ),
    )


def test_record_trials_is_idempotent_for_same_spec(tmp_path: Path) -> None:
    ledger_path = tmp_path / "trials.jsonl"
    evidence = _evidence("hash-a")

    first = record_trials(evidence, ledger_path)
    second = record_trials(evidence, ledger_path)

    assert first == 1, "首次应写入 1 行"
    assert second == 0, "同一 spec 重跑不得重复写入"
    assert TrialLedger(ledger_path).attempts("divergence") == 1


def test_record_trials_counts_distinct_specs(tmp_path: Path) -> None:
    ledger_path = tmp_path / "trials.jsonl"

    record_trials(_evidence("hash-a"), ledger_path)
    record_trials(_evidence("hash-b"), ledger_path)

    assert TrialLedger(ledger_path).attempts("divergence") == 2, (
        "不同 spec 各计一次尝试"
    )


# ── 入口 ──────────────────────────────────────────────────────────────


def test_main_reports_missing_cache_without_crashing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = main(
        argv=["--data-dir", str(tmp_path), "--output-dir", str(tmp_path / "out")]
    )

    assert exit_code == 0, "缺缓存不得崩溃"
    assert "跳过" in capsys.readouterr().out


def test_spec_rejects_non_positive_barrier_parameters() -> None:
    """屏障倍数必须为正；预注册未要求 target > stop，因此不测该约束。"""
    with pytest.raises(ValueError, match="必须为正"):
        DivergenceSpec(stop_atr=0.0)


def test_spec_allows_target_not_greater_than_stop() -> None:
    """1×ATR / 2×ATR 是冻结值；spec 层不额外校验两者大小关系。"""
    spec = DivergenceSpec(stop_atr=2.0, target_atr=1.0)

    assert spec.stop_atr == 2.0
    assert spec.target_atr == 1.0
