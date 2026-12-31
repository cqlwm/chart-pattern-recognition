"""基率预注册的前向采样与判据（base-rate-forward-v1）。"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.structure_atlas import (
    AtlasSpec,
    build_atlas_windows,
)
from chart_pattern_recognition.core.evidence_tier import EvidenceTier
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.core.squeeze_momentum import SqueezeState
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.base_rate_forward import (
    FORWARD_VERSION,
    FROZEN_SYMBOLS,
    ForwardSample,
    ForwardStatus,
    ForwardUpdate,
    FrozenPattern,
    FrozenSqueeze,
    SqueezeForwardSample,
    SymbolScan,
    append_forward_evidence,
    append_samples,
    append_squeeze_samples,
    build_evidence_record,
    collect_squeeze_forward,
    collect_symbol_forward,
    evaluate_forward,
    load_samples,
    load_squeeze_samples,
    main,
    parse_frozen_definition,
    render_markdown,
    report_payload,
    scan_squeeze_forward,
    scan_symbol_forward,
    select_non_overlapping,
    update_active,
    update_prereg,
)
from chart_pattern_recognition.evaluation.squeeze_momentum_report import (
    SymbolFacts,
)
from chart_pattern_recognition.research.base_rate_gate import (
    Preregistration,
    registry_payload,
)
from chart_pattern_recognition.research.base_rates import BaseRateCell, BaseRateFamily
from chart_pattern_recognition.research.evidence import load_evidence
from chart_pattern_recognition.research.ledger import TrialLedger

_PATTERN = "LH:4-8|LL:>=8|LH:4-8|LL:>=8|LH:4-8"
_CONDITION = f"结构图谱·高锚点·5腿·{_PATTERN}"
_TARGET = FrozenPattern(anchor_kind="high", leg_count=5, pattern=_PATTERN, horizon=3)


def _pivot(index: int, price: float, kind: PivotKind, confirm: int) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=True,
        confirm_index=confirm,
    )


def _pattern_pivots() -> list[ZigzagPivot]:
    """5 腿高锚点模式 `LH:4-8|LL:>=8|LH:4-8|LL:>=8|LH:4-8`，锚点 HIGH=80（折点 index 6）。

    ATR 恒 10：H200→L100(10)→H160(6, LH)→L60(10, LL)→H120(6, LH)→L20(10, LL)→H80(6, LH)
    →L50→H100→L60 给出锚点后第 3 笔已确认折点（index 9, confirm 29, price 60）。
    """
    return [
        _pivot(0, 200.0, PivotKind.HIGH, 2),
        _pivot(1, 100.0, PivotKind.LOW, 5),
        _pivot(2, 160.0, PivotKind.HIGH, 8),
        _pivot(3, 60.0, PivotKind.LOW, 11),
        _pivot(4, 120.0, PivotKind.HIGH, 14),
        _pivot(5, 20.0, PivotKind.LOW, 17),
        _pivot(6, 80.0, PivotKind.HIGH, 20),
        _pivot(7, 50.0, PivotKind.LOW, 23),
        _pivot(8, 100.0, PivotKind.HIGH, 26),
        _pivot(9, 60.0, PivotKind.LOW, 29),
        _pivot(10, 90.0, PivotKind.HIGH, 32),
        _pivot(11, 40.0, PivotKind.LOW, 35),
    ]


def _times(n: int = 60) -> np.ndarray:
    return (1_700_000_000 + np.arange(n, dtype=np.int64) * 300).astype(np.int64)


def _close(n: int = 60) -> np.ndarray:
    values = np.full(n, 80.0, dtype=np.float64)
    values[26] = 30.0  # 锚点 index 8 的入场收窄 → 该同组窗口 up
    return values


def _scan(frozen_at: int) -> SymbolScan:
    atr = np.full(60, 10.0, dtype=np.float64)
    span = build_atlas_windows(
        "TESTUSDT",
        "5m",
        _pattern_pivots(),
        atr,
        settled_index=59,
        spec=AtlasSpec(leg_counts=(5,), horizons=(3,)),
    )
    return collect_symbol_forward(
        "TESTUSDT",
        span,
        _close(),
        atr,
        _times(),
        target=_TARGET,
        frozen_at=frozen_at,
    )


def _cell(*, n: int = 99, successes: int = 40) -> BaseRateCell:
    return BaseRateCell(
        family=BaseRateFamily.STRUCTURE_ATLAS,
        market="usdm",
        interval="5m",
        condition=_CONDITION,
        outcome="净位移向上（>0 ATR）",
        window="未来3笔",
        n=n,
        successes=successes,
        baseline_n=21268,
        baseline_rate=0.2507052849351138,
    )


def _prereg() -> Preregistration:
    return Preregistration(
        hypothesis_id="R-BASE-ATLAS-5M-001",
        cell=_cell(),
        frozen_at="2026-12-30",
        min_forward_n=50,
        min_breadth=0.5,
        min_lift_ci_low=0.0,
    )


def _sample(
    symbol: str,
    confirm_time: int,
    up: bool,
    *,
    confirm_index: int = 10,
    end_time: int = 20,
) -> ForwardSample:
    return ForwardSample(
        symbol=symbol,
        confirm_time=confirm_time,
        anchor_index=1,
        confirm_index=confirm_index,
        entry_close=100.0,
        atr=10.0,
        end_time=end_time,
        end_price=110.0 if up else 90.0,
        net_atr=1.0 if up else -1.0,
        up=up,
    )


def _passed_samples() -> list[ForwardSample]:
    """50 条 / 4 品种 / up 35（70%），每品种前向基线 5/20 = 25%。"""
    samples: list[ForwardSample] = []
    for offset, (symbol, n, up) in enumerate(
        (("AAA", 13, 9), ("BBB", 13, 9), ("CCC", 13, 9), ("DDD", 11, 8))
    ):
        base = 1000 * (offset + 1)
        samples.extend(
            _sample(symbol, base + i, up=(i < up)) for i in range(n)
        )
    return samples


def _flat_stats() -> dict[str, tuple[int, int]]:
    return {"AAA": (20, 5), "BBB": (20, 5), "CCC": (20, 5), "DDD": (20, 5)}


# ---------------------------------------------------------------- 定义解析


def test_parse_frozen_definition_matches_preregistration_text() -> None:
    assert (
        parse_frozen_definition(_CONDITION, "未来3笔") == _TARGET
    )


@pytest.mark.parametrize(
    ("condition", "window"),
    [
        ("收敛边界突破·6点", "未来3笔"),
        ("结构图谱·中锚点·5腿·LH:4-8", "未来3笔"),
        ("结构图谱·高锚点·五腿·LH:4-8", "未来3笔"),
        (_CONDITION, "突破后20根"),
    ],
)
def test_parse_frozen_definition_rejects_unknown_text(
    condition: str, window: str
) -> None:
    with pytest.raises(ValueError):
        parse_frozen_definition(condition, window)


# ---------------------------------------------------------------- 扫描与样本


def test_collect_symbol_forward_emits_target_window_after_frozen_at() -> None:
    times = _times()
    result = _scan(int(times[20]))

    assert len(result.samples) == 1
    sample = result.samples[0]
    assert isinstance(sample, ForwardSample)
    assert sample.symbol == "TESTUSDT"
    assert sample.confirm_time == int(times[20])
    assert sample.anchor_index == 6
    assert sample.confirm_index == 20
    assert sample.entry_close == pytest.approx(80.0)
    assert sample.atr == pytest.approx(10.0)
    assert sample.end_time == int(times[29])
    assert sample.end_price == pytest.approx(60.0)
    assert sample.net_atr == pytest.approx(-2.0)
    assert sample.up is False
    assert result.skipped_overlap == 0
    # 同组（高锚点 × 5 腿 × 未来3笔）全部 patterns 的前向已结算窗口作为对照基线
    assert result.group_observed > 1
    assert 0 < result.group_up < result.group_observed


def test_collect_symbol_forward_excludes_windows_before_frozen_at() -> None:
    times = _times()
    result = _scan(int(times[20]) + 1)

    assert result.samples == ()


def test_select_non_overlapping_skips_signals_overlapping_last_result_window() -> None:
    first = _sample("AAA", 100, True, confirm_index=10)
    overlap = _sample("AAA", 101, True, confirm_index=12)
    later = _sample("AAA", 102, True, confirm_index=21)

    accepted, skipped = select_non_overlapping([(overlap, 20), (first, 15), (later, 30)])

    assert [item.confirm_index for item in accepted] == [10, 21]
    assert skipped == 1


def test_scan_symbol_forward_rejects_bad_frames() -> None:
    with pytest.raises(ValueError, match="缺少字段"):
        scan_symbol_forward(
            "AAA",
            "5m",
            pd.DataFrame({"time": [0], "high": [1.0], "low": [1.0]}),
            target=_TARGET,
            frozen_at=0,
        )
    with pytest.raises(ValueError, match="行情为空"):
        scan_symbol_forward(
            "AAA",
            "5m",
            pd.DataFrame(
                {
                    "time": pd.Series(dtype="int64"),
                    "high": pd.Series(dtype="float64"),
                    "low": pd.Series(dtype="float64"),
                    "close": pd.Series(dtype="float64"),
                }
            ),
            target=_TARGET,
            frozen_at=0,
        )


def test_frozen_symbols_are_the_eight_usdm_symbols() -> None:
    assert FROZEN_SYMBOLS == (
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
        "BNBUSDT",
        "XRPUSDT",
        "DOGEUSDT",
        "ADAUSDT",
        "LINKUSDT",
    )


# ---------------------------------------------------------------- JSONL 样本


def test_append_samples_dedupes_by_symbol_and_confirm_time(tmp_path: Path) -> None:
    path = tmp_path / "samples.jsonl"
    first = _sample("AAA", 100, True)
    second = _sample("AAA", 200, False)

    assert append_samples(path, [first]) == 1
    assert append_samples(path, [first, second]) == 1
    loaded = load_samples(path)

    assert loaded == (first, second)
    line = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert line["up"] is True
    assert set(line) == {
        "symbol",
        "confirm_time",
        "anchor_index",
        "confirm_index",
        "entry_close",
        "atr",
        "end_time",
        "end_price",
        "net_atr",
        "up",
    }


def test_load_samples_missing_file_is_empty(tmp_path: Path) -> None:
    assert load_samples(tmp_path / "missing.jsonl") == ()


# ---------------------------------------------------------------- 判据


def test_evaluate_forward_pending_below_min_forward_n() -> None:
    samples = [_sample("AAA", 100 + i, up=(i % 2 == 0)) for i in range(49)]

    verdict = evaluate_forward(
        _prereg(), samples, symbol_group_stats={"AAA": (100, 25)}
    )

    assert verdict.status is ForwardStatus.PENDING
    assert verdict.n == 49
    assert verdict.lift_ci_low is not None
    assert verdict.baseline_rate_forward == pytest.approx(0.25)


def test_evaluate_forward_passed_when_lift_and_breadth_clear() -> None:
    verdict = evaluate_forward(
        _prereg(), _passed_samples(), symbol_group_stats=_flat_stats()
    )

    assert verdict.status is ForwardStatus.PASSED
    assert verdict.n == 50
    assert verdict.up == 35
    assert verdict.up_rate == pytest.approx(0.7)
    assert verdict.lift == pytest.approx(0.7 - 0.2507052849351138)
    assert verdict.lift_ci_low is not None and verdict.lift_ci_low > 0.0
    assert verdict.breadth == pytest.approx(1.0)
    assert verdict.positive_symbols == 4
    assert verdict.eligible_symbols == 4
    assert verdict.baseline_n_forward == 80
    assert verdict.baseline_rate_forward == pytest.approx(0.25)


def test_evaluate_forward_killed_when_lift_ci_low_not_above_threshold() -> None:
    samples = [_sample("AAA", 100 + i, up=(i < 13)) for i in range(50)]

    verdict = evaluate_forward(
        _prereg(), samples, symbol_group_stats={"AAA": (20, 5)}
    )

    assert verdict.status is ForwardStatus.KILLED
    assert verdict.n == 50
    assert verdict.lift_ci_low is not None and verdict.lift_ci_low <= 0.0


def test_evaluate_forward_killed_when_breadth_below_threshold() -> None:
    samples = (
        [_sample("AAA", 100 + i, up=(i < 13)) for i in range(13)]
        + [_sample("BBB", 200 + i, up=(i < 3)) for i in range(13)]
        + [_sample("CCC", 300 + i, up=(i < 3)) for i in range(12)]
        + [_sample("DDD", 400 + i, up=(i < 3)) for i in range(12)]
    )

    verdict = evaluate_forward(_prereg(), samples, symbol_group_stats=_flat_stats())

    assert verdict.status is ForwardStatus.KILLED
    assert verdict.lift_ci_low is not None and verdict.lift_ci_low > 0.0
    assert verdict.breadth == pytest.approx(0.25)
    assert verdict.positive_symbols == 1
    assert verdict.eligible_symbols == 4
    rows = {row.symbol: row for row in verdict.symbol_rows}
    assert rows["AAA"].positive is True
    assert rows["BBB"].positive is False


# ---------------------------------------------------------------- 报告 / 证据


def test_report_payload_and_markdown_render_pending_state(tmp_path: Path) -> None:
    prereg = _prereg()
    verdict = evaluate_forward(prereg, [], symbol_group_stats={"AAA": (0, 0)})
    payload = report_payload(
        prereg,
        verdict,
        generated_at="2026-12-29T00:00:00+00:00",
        samples_path=tmp_path / "samples.jsonl",
        data_end="2026-12-25T17:20:00+00:00",
    )

    assert payload["version"] == FORWARD_VERSION
    assert payload["status"] == "pending"
    assert payload["n"] == 0
    criteria = payload["criteria"]
    assert isinstance(criteria, dict)
    assert criteria["n_ok"] is False
    assert criteria["lift_ok"] is False

    markdown = render_markdown(
        prereg,
        verdict,
        generated_at="2026-12-29T00:00:00+00:00",
        samples_path=tmp_path / "samples.jsonl",
        data_end="2026-12-25T17:20:00+00:00",
    )
    assert "pending" in markdown
    assert "| AAA | 0 | 0 | — | — | 否 |" in markdown
    assert "2026-12-25T17:20:00+00:00" in markdown


def test_build_evidence_record_passed_is_tier_c_and_killed_is_rejected() -> None:
    prereg = _prereg()
    passed = evaluate_forward(
        prereg, _passed_samples(), symbol_group_stats=_flat_stats()
    )
    record = build_evidence_record(
        prereg,
        passed,
        data_start="2026-12-30T00:00:00+00:00",
        data_end="2027-01-05T00:00:00+00:00",
    )

    assert record.tier is EvidenceTier.C
    assert record.version == FORWARD_VERSION
    assert record.hypothesis_id == prereg.hypothesis_id
    assert record.spec_hash == prereg.spec_hash
    assert record.family == "structure_atlas"
    assert record.market is Market.USDM
    assert record.n == 50
    assert record.win_rate == pytest.approx(0.7)
    assert record.ci_low == pytest.approx(passed.lift_ci_low or 0.0)
    assert record.baseline_n == 21268
    assert record.baseline_mean == pytest.approx(0.2507052849351138)
    assert record.lift == pytest.approx(passed.lift or 0.0)
    assert record.extras["protocol"] == FORWARD_VERSION
    assert record.extras["ci_kind"] == "lift_wald_95"

    killed_samples = [_sample("AAA", 100 + i, up=(i < 13)) for i in range(50)]
    killed = evaluate_forward(
        prereg, killed_samples, symbol_group_stats={"AAA": (20, 5)}
    )
    killed_record = build_evidence_record(
        prereg,
        killed,
        data_start="2026-12-30T00:00:00+00:00",
        data_end="2027-01-05T00:00:00+00:00",
    )
    assert killed_record.tier is EvidenceTier.REJECTED


def test_build_evidence_record_rejects_pending() -> None:
    prereg = _prereg()
    pending = evaluate_forward(prereg, [], symbol_group_stats={})

    with pytest.raises(ValueError, match="pending"):
        build_evidence_record(
            prereg,
            pending,
            data_start="2026-12-30T00:00:00+00:00",
            data_end="2027-01-05T00:00:00+00:00",
        )


def test_build_evidence_record_rejects_void_preregistration() -> None:
    prereg = replace(
        _prereg(),
        invalidated_at="2026-12-30T12:00:00+00:00",
        invalidation_reason="旧口径作废",
    )
    passed = evaluate_forward(
        prereg, _passed_samples(), symbol_group_stats=_flat_stats()
    )

    with pytest.raises(ValueError, match="作废"):
        build_evidence_record(
            prereg,
            passed,
            data_start="2026-12-30T00:00:00+00:00",
            data_end="2027-01-05T00:00:00+00:00",
        )


def test_append_forward_evidence_writes_once_then_skips(tmp_path: Path) -> None:
    prereg = _prereg()
    verdict = evaluate_forward(
        prereg, _passed_samples(), symbol_group_stats=_flat_stats()
    )
    evidence_path = tmp_path / "evidence" / f"base_rate_forward_{prereg.hypothesis_id}.json"
    ledger_path = tmp_path / "trials.jsonl"
    assert append_forward_evidence(
        prereg,
        verdict,
        evidence_path=evidence_path,
        ledger_path=ledger_path,
        generated_at="2027-01-05T00:00:00+00:00",
        data_start="2026-12-30T00:00:00+00:00",
        data_end="2027-01-05T00:00:00+00:00",
    ) == 1
    loaded = load_evidence(evidence_path)
    assert len(loaded.records) == 1
    assert loaded.config["protocol"] == FORWARD_VERSION
    ledger = TrialLedger(ledger_path)
    assert ledger.has_spec(prereg.spec_hash)
    assert ledger.attempts("structure_atlas") == 1

    assert append_forward_evidence(
        prereg,
        verdict,
        evidence_path=evidence_path,
        ledger_path=ledger_path,
        generated_at="2027-01-05T00:00:00+00:00",
        data_start="2026-12-30T00:00:00+00:00",
        data_end="2027-01-05T00:00:00+00:00",
    ) == 0
    assert TrialLedger(ledger_path).attempts("structure_atlas") == 1


# ---------------------------------------------------------------- 挤压释放前向

_SQUEEZE_CONDITION = "挤压释放·持续≥8根"
_SQUEEZE_TARGET = FrozenSqueeze(long_min_bars=8, window_bars=5)


def _squeeze_cell(*, n: int = 1784, successes: int = 927) -> BaseRateCell:
    return BaseRateCell(
        family=BaseRateFamily.SQUEEZE_EXPANSION,
        market="usdm",
        interval="4h",
        condition=_SQUEEZE_CONDITION,
        outcome="ATR14上升",
        window="未来5根",
        n=n,
        successes=successes,
        baseline_n=118711,
        baseline_rate=0.4202390679886447,
    )


def _squeeze_prereg() -> Preregistration:
    return Preregistration(
        hypothesis_id="R-BASE-SQUEEZE-4H-LONG-001",
        cell=_squeeze_cell(),
        frozen_at="2026-12-30",
        min_forward_n=100,
        min_breadth=0.5,
        min_lift_ci_low=0.0,
    )


def _squeeze_facts(n: int = 40) -> SymbolFacts:
    """合成事实数组：释放根 20（持续 8 根，ATR 10→12 上升）与 23/28（持续 2 根，重叠/不重叠）。"""
    times = (1000 + np.arange(n, dtype=np.int64) * 100).astype(np.int64)
    close = np.full(n, 100.0, dtype=np.float64)
    atr = np.full(n, 10.0, dtype=np.float64)
    atr[25] = 12.0
    momentum = np.full(n, np.nan, dtype=np.float64)
    momentum[10:] = 1.0
    state = np.full(n, int(SqueezeState.OFF), dtype=np.int8)
    state[12:20] = int(SqueezeState.ON)
    state[21:23] = int(SqueezeState.ON)
    state[26:28] = int(SqueezeState.ON)
    return SymbolFacts(
        symbol="TESTUSDT",
        time=times,
        close=close,
        atr=atr,
        momentum=momentum,
        state=state,
        quadrant=np.zeros(n, dtype=np.int8),
    )


def _squeeze_sample(
    symbol: str,
    confirm_time: int,
    up: bool,
    *,
    confirm_index: int = 20,
    end_time: int = 3200,
) -> SqueezeForwardSample:
    return SqueezeForwardSample(
        symbol=symbol,
        confirm_time=confirm_time,
        squeeze_start_index=12,
        confirm_index=confirm_index,
        entry_close=100.0,
        atr=10.0,
        end_time=end_time,
        end_atr=12.0 if up else 9.0,
        atr_change=2.0 if up else -1.0,
        up=up,
    )


def test_parse_frozen_definition_squeeze_long_and_any() -> None:
    assert (
        parse_frozen_definition(_SQUEEZE_CONDITION, "未来5根", outcome="ATR14上升")
        == _SQUEEZE_TARGET
    )
    assert parse_frozen_definition("挤压释放", "未来5根") == FrozenSqueeze(
        long_min_bars=None, window_bars=5
    )


@pytest.mark.parametrize(
    ("condition", "window", "outcome"),
    [
        ("挤压释放·持续≥8根", "未来5笔", "ATR14上升"),
        ("挤压释放·持续≥8根", "未来5根", "上涨"),
        ("挤压释放·持续≥0根", "未来5根", "ATR14上升"),
        ("挤压释放·持续≥八根", "未来5根", "ATR14上升"),
    ],
)
def test_parse_frozen_definition_rejects_bad_squeeze_text(
    condition: str, window: str, outcome: str
) -> None:
    with pytest.raises(ValueError):
        parse_frozen_definition(condition, window, outcome=outcome)


def test_collect_squeeze_forward_long_filters_duration_and_counts_baseline() -> None:
    facts = _squeeze_facts()
    result = collect_squeeze_forward(
        "TESTUSDT",
        facts,
        interval="4h",
        target=_SQUEEZE_TARGET,
        frozen_at=int(facts.time[20]),
    )

    assert len(result.samples) == 1
    sample = result.samples[0]
    assert isinstance(sample, SqueezeForwardSample)
    assert sample.symbol == "TESTUSDT"
    assert sample.confirm_time == int(facts.time[20]) + 4 * 3600, (
        "confirm_time 必须是释放根的收盘时刻，不是开盘时刻"
    )
    assert sample.squeeze_start_index == 12
    assert sample.confirm_index == 20
    assert sample.entry_close == pytest.approx(100.0)
    assert sample.atr == pytest.approx(10.0)
    assert sample.end_time == int(facts.time[25]) + 4 * 3600, (
        "end_time 必须是结果根的收盘时刻"
    )
    assert sample.end_atr == pytest.approx(12.0)
    assert sample.atr_change == pytest.approx(2.0)
    assert sample.up is True
    assert result.skipped_overlap == 0
    # 前向对照基线：剔除未收盘末根后，index 10..33 共 24 根有效 bar，仅 index 20 未来值更高
    assert result.group_observed == 24
    assert result.group_up == 1


def test_collect_squeeze_forward_any_duration_skips_overlapping_release() -> None:
    facts = _squeeze_facts()
    result = collect_squeeze_forward(
        "TESTUSDT",
        facts,
        interval="4h",
        target=FrozenSqueeze(long_min_bars=None, window_bars=5),
        frozen_at=int(facts.time[20]),
    )

    assert [item.confirm_index for item in result.samples] == [20, 28]
    assert result.skipped_overlap == 1
    later = result.samples[1]
    assert isinstance(later, SqueezeForwardSample)
    assert later.squeeze_start_index == 26
    assert later.up is False
    assert later.atr_change == pytest.approx(0.0)


def test_collect_squeeze_forward_excludes_releases_before_frozen_at() -> None:
    facts = _squeeze_facts()
    confirm_close = int(facts.time[20]) + 4 * 3600
    result = collect_squeeze_forward(
        "TESTUSDT",
        facts,
        interval="4h",
        target=_SQUEEZE_TARGET,
        frozen_at=confirm_close,
    )

    assert result.samples == (), "收盘时刻恰好等于 frozen_at 的事件仍属于冻结前，不得计入"
    assert result.group_observed == 13


def test_collect_squeeze_forward_ignores_unclosed_last_bar() -> None:
    facts = _squeeze_facts()
    last = facts.close.size - 1
    mutated = replace(
        facts,
        atr=np.where(np.arange(facts.atr.size) == last, 999.0, facts.atr),
    )

    base = collect_squeeze_forward(
        "TESTUSDT",
        facts,
        interval="4h",
        target=_SQUEEZE_TARGET,
        frozen_at=int(facts.time[20]),
    )
    changed = collect_squeeze_forward(
        "TESTUSDT",
        mutated,
        interval="4h",
        target=_SQUEEZE_TARGET,
        frozen_at=int(facts.time[20]),
    )

    assert changed.samples == base.samples, "最后一根未收盘 K 线不得影响事件样本"
    assert changed.group_observed == base.group_observed
    assert changed.group_up == base.group_up


def test_collect_squeeze_forward_excludes_event_whose_window_touches_last_bar() -> None:
    n = 40
    times = (1000 + np.arange(n, dtype=np.int64) * 100).astype(np.int64)
    close = np.full(n, 100.0, dtype=np.float64)
    atr = np.full(n, 10.0, dtype=np.float64)
    atr[39] = 20.0
    momentum = np.full(n, np.nan, dtype=np.float64)
    momentum[10:] = 1.0
    state = np.full(n, int(SqueezeState.OFF), dtype=np.int8)
    state[26:34] = int(SqueezeState.ON)
    state[34] = int(SqueezeState.OFF)
    facts = SymbolFacts(
        symbol="TESTUSDT",
        time=times,
        close=close,
        atr=atr,
        momentum=momentum,
        state=state,
        quadrant=np.zeros(n, dtype=np.int8),
    )

    result = collect_squeeze_forward(
        "TESTUSDT",
        facts,
        interval="4h",
        target=FrozenSqueeze(long_min_bars=8, window_bars=5),
        frozen_at=int(times[10]),
    )

    assert result.samples == (), "结果窗终点落在最后一根未收盘 K 线的释放事件不得进入前向样本"


def test_scan_squeeze_forward_rejects_bad_frames() -> None:
    with pytest.raises(ValueError, match="缺少字段"):
        scan_squeeze_forward(
            "AAA",
            pd.DataFrame({"time": [0], "high": [1.0], "low": [1.0]}),
            interval="4h",
            target=_SQUEEZE_TARGET,
            frozen_at=0,
        )
    with pytest.raises(ValueError, match="行情为空"):
        scan_squeeze_forward(
            "AAA",
            pd.DataFrame(
                {
                    "time": pd.Series(dtype="int64"),
                    "high": pd.Series(dtype="float64"),
                    "low": pd.Series(dtype="float64"),
                    "close": pd.Series(dtype="float64"),
                }
            ),
            interval="4h",
            target=_SQUEEZE_TARGET,
            frozen_at=0,
        )


def test_append_squeeze_samples_dedupes_and_roundtrips(tmp_path: Path) -> None:
    path = tmp_path / "squeeze.jsonl"
    first = _squeeze_sample("AAA", 100, True)
    second = _squeeze_sample("AAA", 200, False)

    assert append_squeeze_samples(path, [first]) == 1
    assert append_squeeze_samples(path, [first, second]) == 1
    assert load_squeeze_samples(path) == (first, second)
    line = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert set(line) == {
        "symbol",
        "confirm_time",
        "squeeze_start_index",
        "confirm_index",
        "entry_close",
        "atr",
        "end_time",
        "end_atr",
        "atr_change",
        "up",
    }
    assert load_squeeze_samples(tmp_path / "missing.jsonl") == ()


def test_evaluate_forward_supports_squeeze_samples_and_report_label() -> None:
    prereg = _squeeze_prereg()
    samples: list[SqueezeForwardSample] = []
    for offset, symbol in enumerate(("AAA", "BBB", "CCC", "DDD")):
        base = 1000 * (offset + 1)
        samples.extend(
            _squeeze_sample(symbol, base + i, up=(i < 18)) for i in range(25)
        )
    stats = {"AAA": (100, 42), "BBB": (100, 42), "CCC": (100, 42), "DDD": (100, 42)}
    verdict = evaluate_forward(prereg, samples, symbol_group_stats=stats)

    assert verdict.status is ForwardStatus.PASSED
    assert verdict.n == 100
    assert verdict.up == 72
    assert verdict.breadth == pytest.approx(1.0)
    record = build_evidence_record(
        prereg,
        verdict,
        data_start="2026-12-30T00:00:00+00:00",
        data_end="2027-02-01T00:00:00+00:00",
    )
    assert record.family == "squeeze_expansion"
    markdown = render_markdown(
        prereg,
        verdict,
        generated_at="2027-02-01T00:00:00+00:00",
        samples_path=Path("samples.jsonl"),
        data_end="2027-02-01T00:00:00+00:00",
    )
    assert "同品种前向无条件 ATR14 上升率" in markdown
    assert "passed" in markdown


# ---------------------------------------------------------------- CLI


def test_main_writes_pending_report_without_evidence(tmp_path: Path) -> None:
    prereg = _prereg()
    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps(
            registry_payload([prereg], generated_at="2026-12-29T00:00:00+00:00"),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    kline_dir = tmp_path / "klines"
    kline_dir.mkdir()
    times = np.arange(80, dtype=np.int64) * 300 + 1_700_000_000
    bars = pd.DataFrame(
        {
            "time": times,
            "open": np.full(80, 100.0),
            "high": np.full(80, 100.5),
            "low": np.full(80, 99.5),
            "close": np.full(80, 100.0),
            "volume": np.full(80, 1.0),
        }
    )
    for symbol in FROZEN_SYMBOLS:
        bars.to_parquet(kline_dir / f"{symbol}_5m.parquet", index=False)

    code = main(
        [
            "--hypothesis-id",
            prereg.hypothesis_id,
            "--registry",
            str(registry),
            "--kline-dir",
            str(kline_dir),
            "--samples",
            str(tmp_path / "samples.jsonl"),
            "--output-dir",
            str(tmp_path / "review"),
            "--ledger",
            str(tmp_path / "trials.jsonl"),
            "--evidence-dir",
            str(tmp_path / "evidence"),
        ]
    )

    assert code == 0
    payload = json.loads(
        (
            tmp_path / "review" / f"BASE_RATE_FORWARD_{prereg.hypothesis_id}.json"
        ).read_text(encoding="utf-8")
    )
    assert payload["status"] == "pending"
    assert payload["n"] == 0
    assert payload["frozen_at"] == "2026-12-30"
    assert payload["data_end"] is not None
    assert payload["spec_hash"] == prereg.spec_hash
    markdown = (
        tmp_path / "review" / f"BASE_RATE_FORWARD_{prereg.hypothesis_id}.md"
    ).read_text(encoding="utf-8")
    assert "pending" in markdown
    assert not (
        tmp_path / "evidence" / f"base_rate_forward_{prereg.hypothesis_id}.json"
    ).exists()
    assert not (tmp_path / "trials.jsonl").exists()
    assert not (tmp_path / "samples.jsonl").exists()


def test_main_rejects_void_hypothesis_without_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    prereg = replace(
        _prereg(),
        invalidated_at="2026-12-30T12:00:00+00:00",
        invalidation_reason="旧口径作废",
        superseded_by="R-BASE-ATLAS-5M-002",
    )
    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps(
            registry_payload([prereg], generated_at="2026-12-29T00:00:00+00:00"),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    code = main(
        [
            "--hypothesis-id",
            prereg.hypothesis_id,
            "--registry",
            str(registry),
            "--kline-dir",
            str(tmp_path / "klines"),
            "--samples",
            str(tmp_path / "samples.jsonl"),
            "--output-dir",
            str(tmp_path / "review"),
            "--ledger",
            str(tmp_path / "trials.jsonl"),
            "--evidence-dir",
            str(tmp_path / "evidence"),
        ]
    )

    assert code == 1
    output = capsys.readouterr().out
    assert "作废" in output
    assert "旧口径作废" in output
    assert "R-BASE-ATLAS-5M-002" in output
    assert not (tmp_path / "samples.jsonl").exists()
    assert not (tmp_path / "review").exists()
    assert not (tmp_path / "trials.jsonl").exists()
    assert not (tmp_path / "evidence").exists()


def test_main_rejects_unknown_hypothesis(tmp_path: Path) -> None:
    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps(
            registry_payload([], generated_at="2026-12-29T00:00:00+00:00"),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    assert (
        main(
            [
                "--hypothesis-id",
                "R-NOPE",
                "--registry",
                str(registry),
                "--kline-dir",
                str(tmp_path),
            ]
        )
        == 1
    )


def test_main_squeeze_pending_report_uses_forward_baseline(tmp_path: Path) -> None:
    prereg = _squeeze_prereg()
    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps(
            registry_payload([prereg], generated_at="2026-12-29T00:00:00+00:00"),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    kline_dir = tmp_path / "klines"
    kline_dir.mkdir()
    start = int(datetime(2027, 1, 1, tzinfo=UTC).timestamp())
    times = start + np.arange(80, dtype=np.int64) * 4 * 3600
    bars = pd.DataFrame(
        {
            "time": times,
            "open": np.full(80, 100.0),
            "high": np.full(80, 100.5),
            "low": np.full(80, 99.5),
            "close": np.full(80, 100.0),
            "volume": np.full(80, 1.0),
        }
    )
    for symbol in FROZEN_SYMBOLS:
        bars.to_parquet(kline_dir / f"{symbol}_4h.parquet", index=False)

    code = main(
        [
            "--hypothesis-id",
            prereg.hypothesis_id,
            "--registry",
            str(registry),
            "--kline-dir",
            str(kline_dir),
            "--samples",
            str(tmp_path / "samples.jsonl"),
            "--output-dir",
            str(tmp_path / "review"),
            "--ledger",
            str(tmp_path / "trials.jsonl"),
            "--evidence-dir",
            str(tmp_path / "evidence"),
        ]
    )

    assert code == 0
    payload = json.loads(
        (
            tmp_path / "review" / f"BASE_RATE_FORWARD_{prereg.hypothesis_id}.json"
        ).read_text(encoding="utf-8")
    )
    assert payload["status"] == "pending"
    assert payload["n"] == 0
    assert payload["baseline_n_forward"] > 0
    assert payload["spec_hash"] == prereg.spec_hash
    assert not (tmp_path / "samples.jsonl").exists()
    assert not (
        tmp_path / "evidence" / f"base_rate_forward_{prereg.hypothesis_id}.json"
    ).exists()
    assert not (tmp_path / "trials.jsonl").exists()

# ---------------------------------------------------------------- 可复用更新与 jobs 接入


def _write_flat_4h_klines(kline_dir: Path, *, n: int = 80) -> None:
    kline_dir.mkdir(parents=True, exist_ok=True)
    start = int(datetime(2027, 1, 1, tzinfo=UTC).timestamp())
    times = start + np.arange(n, dtype=np.int64) * 4 * 3600
    bars = pd.DataFrame(
        {
            "time": times,
            "open": np.full(n, 100.0),
            "high": np.full(n, 100.5),
            "low": np.full(n, 99.5),
            "close": np.full(n, 100.0),
            "volume": np.full(n, 1.0),
        }
    )
    for symbol in FROZEN_SYMBOLS:
        bars.to_parquet(kline_dir / f"{symbol}_4h.parquet", index=False)


def _write_registry(path: Path, preregs: list[Preregistration]) -> None:
    path.write_text(
        json.dumps(
            registry_payload(preregs, generated_at="2026-12-29T00:00:00+00:00"),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_update_active_processes_4h_and_skips_5m(tmp_path: Path) -> None:
    squeeze = replace(
        _squeeze_prereg(),
        hypothesis_id="R-BASE-SQUEEZE-4H-LONG-002",
        frozen_at="2026-12-31",
    )
    atlas = _prereg()
    registry = tmp_path / "registry.json"
    _write_registry(registry, [atlas, squeeze])
    kline_dir = tmp_path / "klines"
    _write_flat_4h_klines(kline_dir)
    now = int(datetime(2027, 1, 20, tzinfo=UTC).timestamp())

    updates = update_active(
        now=now,
        registry=registry,
        kline_dir=kline_dir,
        forward_dir=tmp_path / "forward",
        review_dir=tmp_path / "review",
        evidence_dir=tmp_path / "evidence",
        ledger_path=tmp_path / "trials.jsonl",
    )

    by_id = {item.hypothesis_id: item for item in updates}
    assert by_id[atlas.hypothesis_id].status == "skipped"
    assert "interval=5m" in (by_id[atlas.hypothesis_id].note or "")
    result = by_id[squeeze.hypothesis_id]
    assert result.interval == "4h"
    assert result.status == "pending"
    assert result.n == 0
    assert result.added == 0
    assert result.total == 0
    assert result.data_end is not None
    assert result.ledger_rows == 0
    payload = json.loads(
        (
            tmp_path
            / "review"
            / f"BASE_RATE_FORWARD_{squeeze.hypothesis_id}.json"
        ).read_text(encoding="utf-8")
    )
    assert payload["status"] == "pending"
    assert payload["generated_at"] == "2027-01-20T00:00:00+00:00"
    assert payload["data_end"] == result.data_end
    assert not (tmp_path / "forward" / f"base_rate_{squeeze.hypothesis_id}.jsonl").exists()
    assert not (
        tmp_path / "evidence" / f"base_rate_forward_{squeeze.hypothesis_id}.json"
    ).exists()
    assert not (tmp_path / "trials.jsonl").exists()


def test_update_active_repeated_run_keeps_samples_append_only(tmp_path: Path) -> None:
    squeeze = replace(
        _squeeze_prereg(),
        hypothesis_id="R-BASE-SQUEEZE-4H-LONG-002",
        frozen_at="2026-12-31",
    )
    registry = tmp_path / "registry.json"
    _write_registry(registry, [squeeze])
    kline_dir = tmp_path / "klines"
    _write_flat_4h_klines(kline_dir)
    forward_dir = tmp_path / "forward"
    forward_dir.mkdir()
    samples_path = forward_dir / f"base_rate_{squeeze.hypothesis_id}.jsonl"
    seeded = _squeeze_sample(
        FROZEN_SYMBOLS[0],
        int(datetime(2027, 1, 2, tzinfo=UTC).timestamp()),
        True,
    )
    append_squeeze_samples(samples_path, [seeded])
    before = samples_path.read_text(encoding="utf-8")
    now = int(datetime(2027, 1, 20, tzinfo=UTC).timestamp())

    def run() -> ForwardUpdate:
        return update_active(
            now=now,
            registry=registry,
            kline_dir=kline_dir,
            forward_dir=forward_dir,
            review_dir=tmp_path / "review",
            evidence_dir=tmp_path / "evidence",
            ledger_path=tmp_path / "trials.jsonl",
        )[0]

    first = run()
    second = run()

    assert first.total == 1
    assert first.added == 0
    assert second.total == 1
    assert second.added == 0
    assert samples_path.read_text(encoding="utf-8") == before
    assert not (tmp_path / "trials.jsonl").exists()


def test_update_active_skips_void_preregistration(tmp_path: Path) -> None:
    void = replace(
        _squeeze_prereg(),
        invalidated_at="2026-12-30T12:00:00+00:00",
        invalidation_reason="旧口径作废",
        superseded_by="R-BASE-SQUEEZE-4H-LONG-002",
    )
    registry = tmp_path / "registry.json"
    _write_registry(registry, [void])

    updates = update_active(
        now=int(datetime(2027, 1, 20, tzinfo=UTC).timestamp()),
        registry=registry,
        kline_dir=tmp_path / "missing-klines",
        forward_dir=tmp_path / "forward",
        review_dir=tmp_path / "review",
        evidence_dir=tmp_path / "evidence",
        ledger_path=tmp_path / "trials.jsonl",
    )

    assert len(updates) == 1
    assert updates[0].status == "skipped"
    note = updates[0].note or ""
    assert "已作废" in note
    assert "旧口径作废" in note
    assert "R-BASE-SQUEEZE-4H-LONG-002" in note
    assert not (tmp_path / "review").exists()
    assert not (tmp_path / "evidence").exists()
    assert not (tmp_path / "trials.jsonl").exists()


def test_update_active_isolates_single_preregistration_failure(tmp_path: Path) -> None:
    squeeze = replace(
        _squeeze_prereg(),
        hypothesis_id="R-BASE-SQUEEZE-4H-LONG-002",
        frozen_at="2026-12-31",
    )
    atlas = _prereg()
    registry = tmp_path / "registry.json"
    _write_registry(registry, [squeeze, atlas])

    updates = update_active(
        now=int(datetime(2027, 1, 20, tzinfo=UTC).timestamp()),
        registry=registry,
        kline_dir=tmp_path / "missing-klines",
        forward_dir=tmp_path / "forward",
        review_dir=tmp_path / "review",
        evidence_dir=tmp_path / "evidence",
        ledger_path=tmp_path / "trials.jsonl",
    )

    by_id = {item.hypothesis_id: item for item in updates}
    assert by_id[squeeze.hypothesis_id].status == "error"
    assert "没有可扫描的 4h K 线" in (by_id[squeeze.hypothesis_id].note or "")
    assert by_id[atlas.hypothesis_id].status == "skipped"


def test_update_prereg_rejects_void_without_writing(tmp_path: Path) -> None:
    void = replace(
        _squeeze_prereg(),
        invalidated_at="2026-12-30T12:00:00+00:00",
        invalidation_reason="旧口径作废",
    )
    with pytest.raises(ValueError, match="作废"):
        update_prereg(
            void,
            kline_dir=tmp_path / "klines",
            forward_dir=tmp_path / "forward",
            review_dir=tmp_path / "review",
            evidence_dir=tmp_path / "evidence",
            ledger_path=tmp_path / "trials.jsonl",
        )
    assert not (tmp_path / "review").exists()
    assert not (tmp_path / "trials.jsonl").exists()

def test_update_active_writes_terminal_evidence_once(tmp_path: Path) -> None:
    squeeze = replace(
        _squeeze_prereg(),
        hypothesis_id="R-BASE-SQUEEZE-4H-LONG-002",
        frozen_at="2026-12-31",
    )
    registry = tmp_path / "registry.json"
    _write_registry(registry, [squeeze])
    kline_dir = tmp_path / "klines"
    _write_flat_4h_klines(kline_dir)
    forward_dir = tmp_path / "forward"
    forward_dir.mkdir()
    samples_path = forward_dir / f"base_rate_{squeeze.hypothesis_id}.jsonl"
    base = int(datetime(2027, 1, 2, tzinfo=UTC).timestamp())
    seeded: list[SqueezeForwardSample] = []
    for offset, symbol in enumerate(FROZEN_SYMBOLS[:4]):
        for i in range(25):
            seeded.append(
                _squeeze_sample(
                    symbol,
                    base + offset * 100_000 + i * 3600,
                    up=(i < 18),
                )
            )
    append_squeeze_samples(samples_path, seeded)
    now = int(datetime(2027, 1, 20, tzinfo=UTC).timestamp())

    def run() -> ForwardUpdate:
        return update_active(
            now=now,
            registry=registry,
            kline_dir=kline_dir,
            forward_dir=forward_dir,
            review_dir=tmp_path / "review",
            evidence_dir=tmp_path / "evidence",
            ledger_path=tmp_path / "trials.jsonl",
        )[0]

    first = run()
    second = run()

    assert first.status == "passed"
    assert first.n == 100
    assert first.ledger_rows == 1
    assert second.status == "passed"
    assert second.ledger_rows == 0
    evidence_path = (
        tmp_path / "evidence" / f"base_rate_forward_{squeeze.hypothesis_id}.json"
    )
    assert len(load_evidence(evidence_path).records) == 1
    ledger = TrialLedger(tmp_path / "trials.jsonl")
    assert ledger.has_spec(squeeze.spec_hash)
    assert len((tmp_path / "trials.jsonl").read_text(encoding="utf-8").splitlines()) == 1
