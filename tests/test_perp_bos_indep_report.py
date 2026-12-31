"""perp-bos-indep-symbols-v1 独立品种复核的单元测试。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.evidence_tier import EvidenceTier
from chart_pattern_recognition.evaluation.msf_break_report import Criterion
from chart_pattern_recognition.evaluation.perp_bos_funding_report import Sample
from chart_pattern_recognition.evaluation.perp_bos_indep_report import (
    FAMILY,
    HYPOTHESIS_ID,
    SCHEMA,
    SPEC_VERSION,
    START_TS,
    SYMBOLS,
    IndepReport,
    IndepSpec,
    IndepState,
    SampleSet,
    append_trial,
    build_evidence,
    build_report,
    evaluate,
    fingerprint,
    load_samples,
    main,
    render_markdown,
    side_criteria,
    side_stats,
    side_verdict,
    spec_payload,
    tier_for_state,
    trial_params,
    write_report,
)
from chart_pattern_recognition.research.ledger import TrialLedger

_ORIGINAL_EIGHT = frozenset(
    {
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
        "BNBUSDT",
        "XRPUSDT",
        "DOGEUSDT",
        "ADAUSDT",
        "LINKUSDT",
    }
)
_TINY_END = 8_640_000  # 600 根 4h
_TINY_SPLIT = 4_000_000


def _tiny_spec(
    *,
    symbols: tuple[str, ...] = ("TESTUSDT",),
    n_boot: int = 50,
) -> IndepSpec:
    return IndepSpec(
        symbols=symbols,
        start=0,
        end=_TINY_END,
        split_ts=_TINY_SPLIT,
        n_boot=n_boot,
        seed=1,
    )


def _pass_spec() -> IndepSpec:
    return replace(
        IndepSpec(),
        symbols=SYMBOLS[:5],
        min_n=20,
        min_symbol_n=2,
        breadth=3,
        drop_top=2,
        n_boot=50,
        seed=1,
    )


def _sample(
    symbol: str,
    *,
    r_net: float,
    time: int,
    direction: int = -1,
) -> Sample:
    return Sample(
        symbol=symbol,
        year=2025,
        direction=direction,
        time=time,
        entry_time=time + 14_400,
        exit_time=time + 28_800,
        r_gross=r_net + 0.14,
        fee_r=0.14,
        funding_r=0.0,
        r_net=r_net,
        bars_held=1,
        funding_pct=0.0,
        risk_pct=0.01,
    )


def _positive_samples(direction: int = -1) -> list[Sample]:
    # 相对 split_ts 偏移 -1.4M..+1.4M，每 5 品种各 4 笔落在 H1、4 笔落在 H2
    samples: list[Sample] = []
    for symbol in SYMBOLS[:5]:
        for k in range(8):
            t = 1_746_057_600 - 1_400_000 + k * 400_000
            samples.append(_sample(symbol, r_net=0.2, time=t, direction=direction))
    return samples


def _checks(
    samples: list[Sample],
    spec: IndepSpec,
    direction: int = -1,
) -> dict[str, Criterion]:
    stats = side_stats(samples, direction, spec)
    return {check.name: check for check in side_criteria(samples, stats, spec)}


# ---------------------------------------------------------------- spec


def test_default_spec_payload_matches_frozen_preregistration() -> None:
    spec = IndepSpec()
    payload = spec_payload(spec)

    assert len(spec.symbols) == 19
    assert payload["version"] == SPEC_VERSION == "perp-bos-indep-symbols-v1"
    assert payload["family"] == FAMILY == "perp-bos-indep-symbols"
    assert payload["interval"] == "4h"
    assert payload["start"] == START_TS == 1_698_796_800
    assert payload["end"] == 1_793_491_199
    assert payload["split_ts"] == 1_746_057_600
    assert payload["horizon_bars"] == 60
    assert payload["cost_round_trip"] == pytest.approx(0.0014)
    assert payload["min_n"] == 200
    assert payload["breadth"] == 10
    assert payload["seed"] == 20261220
    assert fingerprint(spec) == "a4c075dc607d19e8"
    assert fingerprint() == "a4c075dc607d19e8"


def test_default_symbols_exclude_original_eight() -> None:
    assert len(set(SYMBOLS)) == 19
    assert not (set(SYMBOLS) & _ORIGINAL_EIGHT)
    assert {"TIAUSDT", "WLDUSDT"} <= set(SYMBOLS)


def test_fingerprint_changes_with_parameters() -> None:
    base = fingerprint(IndepSpec())

    assert fingerprint(replace(IndepSpec(), symbols=SYMBOLS[:-1])) != base
    assert fingerprint(replace(IndepSpec(), split_ts=1_746_057_601)) != base
    assert fingerprint(replace(IndepSpec(), min_n=201)) != base
    assert fingerprint(replace(IndepSpec(), seed=20261221)) != base


def test_spec_validation_rejects_invalid() -> None:
    with pytest.raises(ValueError):
        IndepSpec(symbols=())
    with pytest.raises(ValueError):
        IndepSpec(symbols=("AAVEUSDT", "AAVEUSDT"))
    with pytest.raises(ValueError):
        IndepSpec(start=10, end=10)
    with pytest.raises(ValueError):
        IndepSpec(split_ts=1)  # 不在 (start, end)
    with pytest.raises(ValueError):
        replace(IndepSpec(), breadth=100)
    with pytest.raises(ValueError):
        replace(IndepSpec(), horizon_bars=0)


def test_tier_mapping() -> None:
    assert tier_for_state(IndepState.SURVIVES) is EvidenceTier.C
    assert tier_for_state(IndepState.FAILS) is EvidenceTier.REJECTED
    assert tier_for_state(IndepState.INCONCLUSIVE) is EvidenceTier.INSUFFICIENT


# ---------------------------------------------------------------- stats / criteria


def test_side_stats_aggregates_direction_only() -> None:
    samples = [
        _sample("AAVEUSDT", r_net=1.0, time=1_746_057_600),
        _sample("AAVEUSDT", r_net=-0.5, time=1_746_057_600 + 100_000),
        _sample("AAVEUSDT", r_net=9.0, time=1_746_057_600, direction=1),
    ]

    stats = side_stats(samples, -1, _pass_spec())

    assert stats.n == 2
    assert stats.net == pytest.approx(0.25)
    assert stats.gross == pytest.approx(0.39)
    assert stats.fee == pytest.approx(0.14)
    assert stats.win_rate == pytest.approx(0.5)
    assert stats.median == pytest.approx(0.25)


def test_side_stats_handles_empty_samples() -> None:
    stats = side_stats([], -1, _pass_spec())

    assert stats.n == 0
    assert stats.net == 0.0
    assert stats.low == 0.0
    assert stats.high == 0.0
    assert stats.drop_top_net == 0.0


def test_side_criteria_all_pass_on_positive_samples() -> None:
    spec = _pass_spec()
    checks = _checks(_positive_samples(), spec)

    assert list(checks) == [
        "n>=20",
        "net>0",
        "CI low>0",
        "both halves>0",
        "breadth>=3",
        "drop top2>0",
    ]
    assert all(check.passed for check in checks.values())


def test_side_criteria_fails_n_threshold() -> None:
    spec = replace(_pass_spec(), min_n=100)
    checks = _checks(_positive_samples(), spec)

    assert not checks["n>=100"].passed
    assert checks["n>=100"].detail == "n=40"


def test_side_criteria_fails_ci_low_on_mixed_samples() -> None:
    spec = _pass_spec()
    samples: list[Sample] = []
    for index in range(20):
        t = 1_746_057_600 - 1_000_000 + index * 400_000
        r_net = 1.0 if index % 2 == 0 else -0.95
        samples.append(_sample(SYMBOLS[index % 2], r_net=r_net, time=t))

    checks = _checks(samples, spec)

    assert checks["net>0"].passed  # 均值微正
    assert not checks["CI low>0"].passed


def test_side_criteria_fails_halves_when_only_one_half_has_events() -> None:
    spec = _pass_spec()
    samples = [
        _sample(symbol, r_net=0.2, time=spec.split_ts + 100_000 + k * 100_000)
        for symbol in SYMBOLS[:5]
        for k in range(8)
    ]

    checks = _checks(samples, spec)

    assert not checks["both halves>0"].passed
    assert checks["both halves>0"].detail.startswith("+0.000/+")


def test_side_criteria_fails_breadth_when_most_symbols_negative() -> None:
    spec = _pass_spec()
    samples: list[Sample] = []
    for index, symbol in enumerate(SYMBOLS[:5]):
        r_net = 0.2 if index == 0 else -0.01
        for k in range(8):
            t = 1_746_057_600 - 1_000_000 + k * 400_000
            samples.append(_sample(symbol, r_net=r_net, time=t))

    checks = _checks(samples, spec)

    assert checks["breadth>=3"].detail == "1/5"
    assert not checks["breadth>=3"].passed


def test_side_criteria_fails_drop_top_when_outlier_drives_mean() -> None:
    spec = _pass_spec()
    samples: list[Sample] = []
    for k in range(20):
        t = 1_746_057_600 - 1_000_000 + k * 200_000
        r_net = 20.0 if k == 0 else -0.25
        samples.append(_sample(SYMBOLS[k % 5], r_net=r_net, time=t))

    checks = _checks(samples, spec)

    assert checks["net>0"].passed
    assert not checks["drop top2>0"].passed


def test_side_verdict_empty_side_is_inconclusive() -> None:
    spec = _pass_spec()
    stats = side_stats([], 1, spec)
    verdict = side_verdict(stats, side_criteria([], stats, spec))

    assert stats.n == 0, "空样本 n 应为 0"
    assert verdict.state is IndepState.INCONCLUSIVE, (
        f"没有样本的方向不能被判失败，实际 {verdict.state}"
    )


def test_side_verdict_states() -> None:
    spec = _pass_spec()
    passing = _positive_samples()
    pass_stats = side_stats(passing, -1, spec)
    pass_checks = side_criteria(passing, pass_stats, spec)

    survived = side_verdict(pass_stats, pass_checks)
    assert survived.state is IndepState.SURVIVES

    losing = [
        _sample(symbol, r_net=-1.0, time=1_746_057_600 + k * 100_000)
        for symbol in SYMBOLS[:5]
        for k in range(8)
    ]
    lose_stats = side_stats(losing, -1, spec)
    failed = side_verdict(lose_stats, side_criteria(losing, lose_stats, spec))
    assert failed.state is IndepState.FAILS

    mixed: list[Sample] = []
    for index in range(20):
        r_net = 1.0 if index % 2 == 0 else -0.95
        mixed.append(
            _sample(
                SYMBOLS[index % 2],
                r_net=r_net,
                time=1_746_057_600 - 1_000_000 + index * 400_000,
            )
        )
    mixed_stats = side_stats(mixed, -1, spec)
    inconclusive = side_verdict(mixed_stats, side_criteria(mixed, mixed_stats, spec))
    assert inconclusive.state is IndepState.INCONCLUSIVE


def test_side_stats_reports_cost_attribution() -> None:
    spec = _pass_spec()
    samples = [
        _sample("AAVEUSDT", r_net=-1.03, time=1_746_057_600),
        _sample("AAVEUSDT", r_net=-1.03, time=1_746_057_600 + 100_000),
    ]

    stats = side_stats(samples, -1, spec)

    assert stats.gross == pytest.approx(-0.89)
    assert stats.fee == pytest.approx(0.14)
    assert stats.funding == pytest.approx(0.0)
    assert stats.net == pytest.approx(-1.03)


# ---------------------------------------------------------------- data loading / evaluate


def _synthetic_kline(n: int = 600) -> pd.DataFrame:
    i = np.arange(n, dtype=np.float64)
    close = 100.0 + 20.0 * np.sin(i / 15.0) - 0.02 * i
    rng = np.random.default_rng(0)
    close = close + rng.normal(0.0, 0.3, n)
    high = close + 1.0
    low = close - 1.0
    times = (i * 14_400).astype(np.int64)
    return pd.DataFrame(
        {
            "time": times,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.ones(n, dtype=np.float64),
        }
    )


def _write_tiny_cache(tmp_path: Path) -> tuple[Path, Path]:
    kline_dir = tmp_path / "klines"
    funding_dir = tmp_path / "funding"
    kline_dir.mkdir()
    funding_dir.mkdir()
    _synthetic_kline().to_parquet(kline_dir / "TESTUSDT_4h.parquet", index=False)
    last_time = int(_synthetic_kline()["time"].iloc[-1])
    funding_times = np.arange(-100_000, last_time + 200_000, 28_800, dtype=np.int64)
    pd.DataFrame(
        {
            "time": funding_times,
            "rate": np.full(funding_times.size, 0.0001, dtype=np.float64),
        }
    ).to_parquet(funding_dir / "TESTUSDT.parquet", index=False)
    return kline_dir, funding_dir


def test_load_samples_on_synthetic_kline_and_missing_symbol(
    tmp_path: Path,
) -> None:
    kline_dir, funding_dir = _write_tiny_cache(tmp_path)
    spec = _tiny_spec(symbols=("TESTUSDT", "MISSINGUSDT"))

    loaded = load_samples(spec, kline_dir=kline_dir, funding_dir=funding_dir)

    assert loaded.symbols_used == ("TESTUSDT",)
    assert loaded.symbols_missing == ("MISSINGUSDT",)
    assert loaded.candidates == 5
    assert len(loaded.samples) == 5
    assert {sample.symbol for sample in loaded.samples} == {"TESTUSDT"}
    assert {sample.direction for sample in loaded.samples} == {-1}
    assert all(sample.r_net < 0.0 for sample in loaded.samples)


def test_load_samples_skips_short_history(tmp_path: Path) -> None:
    kline_dir, funding_dir = _write_tiny_cache(tmp_path)
    _synthetic_kline(300).to_parquet(kline_dir / "SHORTUSDT_4h.parquet", index=False)
    spec = _tiny_spec(symbols=("SHORTUSDT",))

    loaded = load_samples(spec, kline_dir=kline_dir, funding_dir=funding_dir)

    assert loaded.samples == ()
    assert loaded.candidates == 0
    assert loaded.symbols_used == ()


def test_evaluate_synthetic_end_to_end(tmp_path: Path) -> None:
    kline_dir, funding_dir = _write_tiny_cache(tmp_path)
    spec = _tiny_spec()

    report = evaluate(spec, kline_dir=kline_dir, funding_dir=funding_dir)

    assert report.short.n == 5
    assert report.long.n == 0
    assert report.n_candidates == 5
    assert report.funding_coverage == pytest.approx(1.0)
    assert report.short_verdict.state is IndepState.FAILS
    assert report.short.high < 0.0
    assert report.data_start == "1970-01-01T00:00:00+00:00"
    assert len(report.symbol_rows) == 1
    assert report.symbol_rows[0].bucket == "TESTUSDT"
    assert report.symbol_rows[0].n_short == 5
    assert len(report.half_rows) == 2
    assert report.half_rows[0].n_short == 2
    assert report.half_rows[1].n_short == 3


# ---------------------------------------------------------------- report / evidence


def _report() -> IndepReport:
    spec = _pass_spec()
    samples = _positive_samples()
    sample_set = SampleSet(
        samples=tuple(samples),
        candidates=60,
        symbols_used=SYMBOLS[:5],
        symbols_missing=(),
    )
    return build_report(
        sample_set,
        spec,
        generated_at="2026-12-28T00:00:00+00:00",
    )


def test_build_report_summarises_rows_and_verdict() -> None:
    report = _report()

    assert report.short.n == 40
    assert report.short_verdict.state is IndepState.SURVIVES
    assert report.funding_coverage == pytest.approx(40 / 60)
    assert [row.bucket for row in report.symbol_rows] == list(SYMBOLS[:5])
    assert all(row.n_short == 8 for row in report.symbol_rows)
    assert [row.n_short for row in report.half_rows] == [20, 20]
    assert sum(row.n_short for row in report.year_rows) == 40


def test_render_markdown_contains_required_sections() -> None:
    report = _report()

    markdown = render_markdown(report)

    assert "perp-bos-indep-symbols-v1" in markdown
    assert HYPOTHESIS_ID in markdown
    assert fingerprint(report.spec) in markdown
    assert "## 判定" in markdown
    assert "## 空头判据" in markdown
    assert "## 分品种" in markdown
    assert "## 分半" in markdown
    assert "SURVIVES" in markdown
    assert "不是时间独立的 OOS" in markdown
    assert "资金费" in markdown


def test_write_report_writes_md_and_json(tmp_path: Path) -> None:
    report = _report()

    path = write_report(report, tmp_path)

    assert path == tmp_path / "PERP_BOS_INDEP.md"
    assert path.exists()
    payload = json.loads((tmp_path / "PERP_BOS_INDEP.json").read_text(encoding="utf-8"))
    assert payload["schema"] == SCHEMA == SPEC_VERSION
    assert payload["spec_hash"] == fingerprint(report.spec)
    assert payload["short_verdict"]["state"] == "survives"
    # 多头样本为 0 → 不满足任何判据且 CI 上界不为负 → 不确定，不是失败
    assert payload["long_verdict"]["state"] == "inconclusive"
    assert len(payload["short_checks"]) == 6
    assert [row["bucket"] for row in payload["symbol_rows"]] == list(SYMBOLS[:5])
    assert payload["n_candidates"] == 60
    assert payload["funding_coverage"] == pytest.approx(40 / 60)


def test_build_evidence_uses_short_stats_and_tier() -> None:
    report = _report()

    evidence = build_evidence(report, m=1)

    assert len(evidence.records) == 1
    record = evidence.records[0]
    assert record.hypothesis_id == HYPOTHESIS_ID
    assert record.family == FAMILY
    assert record.spec_hash == fingerprint(report.spec)
    assert record.tier is EvidenceTier.C
    assert record.n == report.short.n
    assert record.mean == pytest.approx(report.short.net)
    assert record.ci_low == pytest.approx(report.short.low)
    assert record.ci_high == pytest.approx(report.short.high)
    assert record.train_mean == pytest.approx(0.2)
    assert record.holdout_mean == pytest.approx(0.2)
    assert record.positive_symbols == 5
    assert record.total_symbols == 5
    assert evidence.config["spec_hash"] == fingerprint(report.spec)


def test_append_trial_is_idempotent(tmp_path: Path) -> None:
    report = _report()
    evidence = build_evidence(report)
    ledger_path = tmp_path / "trials.jsonl"

    first = append_trial(evidence, ledger_path, params=trial_params(report.spec))
    second = append_trial(evidence, ledger_path)

    assert first == 1
    assert second == 0
    ledger = TrialLedger(ledger_path)
    assert ledger.attempts(FAMILY) == 1
    assert ledger.has_spec(fingerprint(report.spec))
    assert ledger.records[0].params["cost_round_trip"] == pytest.approx(0.0014)
    assert ledger.records[0].params["horizon_bars"] == pytest.approx(60.0)


def test_main_smoke_with_missing_data(tmp_path: Path) -> None:
    kline_dir = tmp_path / "klines"
    funding_dir = tmp_path / "funding"
    out_dir = tmp_path / "review"
    evidence_dir = tmp_path / "evidence"
    trials_path = tmp_path / "trials.jsonl"
    kline_dir.mkdir()
    funding_dir.mkdir()

    code = main(
        [
            "--kline-dir",
            str(kline_dir),
            "--funding-dir",
            str(funding_dir),
            "--output-dir",
            str(out_dir),
            "--evidence-dir",
            str(evidence_dir),
            "--trials-path",
            str(trials_path),
        ]
    )

    assert code == 0
    assert (out_dir / "PERP_BOS_INDEP.md").exists()
    assert (out_dir / "PERP_BOS_INDEP.json").exists()
    assert (evidence_dir / "perp_bos_indep_symbols.json").exists()
    assert TrialLedger(trials_path).attempts(FAMILY) == 1
    payload = json.loads((out_dir / "PERP_BOS_INDEP.json").read_text(encoding="utf-8"))
    assert payload["short_verdict"]["state"] == "inconclusive"
    assert payload["short"]["n"] == 0
    assert payload["short"]["drop_top_net"] == 0.0
    assert payload["short_verdict"]["state"] == IndepState.INCONCLUSIVE.value
