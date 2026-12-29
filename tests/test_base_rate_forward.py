"""基率预注册的前向采样与判据（base-rate-forward-v1）。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.structure_atlas import (
    AtlasSpec,
    build_atlas_windows,
)
from chart_pattern_recognition.evaluation.base_rate_forward import (
    FORWARD_VERSION,
    FROZEN_SYMBOLS,
    ForwardSample,
    ForwardStatus,
    FrozenPattern,
    SymbolScan,
    append_forward_evidence,
    append_samples,
    build_evidence_record,
    collect_symbol_forward,
    evaluate_forward,
    load_samples,
    main,
    parse_frozen_definition,
    render_markdown,
    report_payload,
    scan_symbol_forward,
    select_non_overlapping,
)
from chart_pattern_recognition.evidence_tier import EvidenceTier
from chart_pattern_recognition.instruments import Market
from chart_pattern_recognition.research.base_rate_gate import (
    Preregistration,
    registry_payload,
)
from chart_pattern_recognition.research.base_rates import BaseRateCell, BaseRateFamily
from chart_pattern_recognition.research.evidence import load_evidence
from chart_pattern_recognition.research.ledger import TrialLedger
from chart_pattern_recognition.zigzag import PivotKind, ZigzagPivot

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