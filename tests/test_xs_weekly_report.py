"""`xs-weekly-momentum-v1` 周频横截面动量竖切的规则层测试。

口径见 `.memory/87-preregistration-xs-weekly-momentum.md`。这些测试只验证
"怎么排序 / 怎么切分 / 怎么判 / 怎么写证据"，不验证行情结论。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.evidence_tier import EvidenceTier
from chart_pattern_recognition.evaluation.coin_panel_report import Panel
from chart_pattern_recognition.evaluation.xs_weekly_report import (
    FAMILY,
    HYPOTHESIS_ID,
    FundingRates,
    Verdict,
    VerdictState,
    WeeklyXsSpec,
    append_trial,
    build_evidence,
    decide,
    fingerprint,
    funding_diagnostic,
    load_funding_cache,
    render_markdown,
    spec_payload,
    tier_for_state,
    weekly_cross_section,
    write_report,
)
from chart_pattern_recognition.research.ledger import TrialLedger

_FROZEN_HASH = "681810cfd7a73af9"


def _panel(
    close: np.ndarray,
    times: list[int],
) -> Panel:
    symbols = tuple(f"S{index}USDT" for index in range(close.shape[1]))
    return Panel(
        times=np.asarray(times, dtype=np.int64),
        symbols=symbols,
        close=close.astype(np.float64),
        quote_volume=np.full(close.shape, 5_000_000.0, dtype=np.float64),
        onboard_s=np.zeros(close.shape[1], dtype=np.int64),
    )


def _small_spec(*, split_ts: int = 1_704_067_200) -> WeeklyXsSpec:
    return WeeklyXsSpec(
        every_bars=1,
        lookback=1,
        hold=1,
        min_per_side=1,
        quantile=0.25,
        split_ts=split_ts,
        n_boot=50,
        control_draws=4,
    )


def _momentum_setup(
    *,
    split_ts: int = 1_000_000,
) -> tuple[Panel, np.ndarray, WeeklyXsSpec]:
    """3 根 × 4 币：t1 截面过去收益递增，t2 前向收益与过去收益同向。"""
    times = [0, 14_400, 28_800]
    close = np.array(
        [
            [1.0, 1.0, 1.0, 1.0],
            [1.4, 1.2, 0.8, 0.6],
            [1.54, 1.32, 0.72, 0.54],
        ],
        dtype=np.float64,
    )
    panel = _panel(close, times)
    mask = np.ones(close.shape, dtype=np.bool_)
    spec = _small_spec(split_ts=split_ts)
    return panel, mask, spec


def _decide(
    *,
    train_n: int = 208,
    train_mean_net: float = 0.01,
    holdout_n: int = 152,
    holdout_mean_net: float = 0.01,
    holdout_ci_low: float = 0.005,
    holdout_positive_years: int = 2,
    holdout_years: int = 3,
) -> Verdict:
    return decide(
        train_n=train_n,
        train_mean_net=train_mean_net,
        holdout_n=holdout_n,
        holdout_mean_net=holdout_mean_net,
        holdout_ci_low=holdout_ci_low,
        holdout_positive_years=holdout_positive_years,
        holdout_years=holdout_years,
    )


# --- 指纹与 spec ---------------------------------------------------------


def test_fingerprint_matches_frozen_preregistration() -> None:
    assert fingerprint(WeeklyXsSpec()) == _FROZEN_HASH


def test_fingerprint_changes_when_structural_params_change() -> None:
    base = fingerprint(WeeklyXsSpec())
    assert fingerprint(WeeklyXsSpec(hold=41)) != base, "hold 必须进指纹"
    assert fingerprint(WeeklyXsSpec(quantile=0.2)) != base, "quantile 必须进指纹"
    assert fingerprint(WeeklyXsSpec(split_ts=1)) != base, "切分必须进指纹"
    assert fingerprint(WeeklyXsSpec(seed=8)) != base, "对照种子必须进指纹"


def test_spec_payload_pins_version_and_rule() -> None:
    payload = spec_payload(WeeklyXsSpec())

    assert payload["version"] == "xs-weekly-momentum-v1"
    assert payload["family"] == FAMILY
    assert payload["direction"] == "momentum"
    assert payload["every_bars"] == 42
    assert payload["lookback"] == 42
    assert payload["hold"] == 42


def test_spec_rejects_invalid_parameters() -> None:
    with pytest.raises(ValueError, match="quantile"):
        WeeklyXsSpec(quantile=0.5)
    with pytest.raises(ValueError, match="min_per_side"):
        WeeklyXsSpec(min_per_side=0)
    with pytest.raises(ValueError, match="持有期"):
        WeeklyXsSpec(hold=43, every_bars=42)
    with pytest.raises(ValueError, match="cost_per_leg"):
        WeeklyXsSpec(cost_per_leg=-0.001)


# --- 横截面规则 ----------------------------------------------------------


def test_weekly_cross_section_goes_long_winners_short_losers() -> None:
    panel, mask, spec = _momentum_setup()

    report = weekly_cross_section(panel, mask, spec=spec)

    assert report.n_periods == 1
    period = report.periods[0]
    assert period.long_n == 1
    assert period.short_n == 1
    assert period.long_return == pytest.approx(0.10)
    assert period.short_return == pytest.approx(-0.10)
    assert period.gross == pytest.approx(0.20)
    assert period.net == pytest.approx(0.20 - 2.0 * 0.0014)
    assert period.excess == pytest.approx(period.net - period.control_net)


def test_weekly_cross_section_uses_42_bar_grid_and_frozen_cost() -> None:
    times = [index * 14_400 for index in range(127)]
    close = np.ones((127, 12), dtype=np.float64)
    panel = _panel(close, times)
    mask = np.ones(close.shape, dtype=np.bool_)

    report = weekly_cross_section(panel, mask)

    assert report.n_periods == 2, "127 根只有 index 42 与 84 两个不重叠周频调仓点"
    assert [item.time for item in report.periods] == [times[42], times[84]]
    assert report.periods[0].long_n == 5
    assert report.periods[0].short_n == 5
    assert report.periods[0].gross == pytest.approx(0.0)
    assert report.periods[0].net == pytest.approx(-2.0 * 0.0014)
    assert report.periods[0].control_net == pytest.approx(-2.0 * 0.0014)
    assert report.periods[0].excess == pytest.approx(0.0)


def test_weekly_cross_section_skips_periods_with_too_few_eligible() -> None:
    panel, _mask, _spec = _momentum_setup()
    spec = WeeklyXsSpec(
        every_bars=1,
        lookback=1,
        hold=1,
        min_per_side=2,
        quantile=0.25,
        n_boot=50,
        control_draws=4,
    )
    mask = np.zeros((3, 4), dtype=np.bool_)
    mask[1, :3] = True

    report = weekly_cross_section(panel, mask, spec=spec)

    assert report.n_periods == 0
    assert report.periods == ()
    assert report.verdict.state is VerdictState.INSUFFICIENT


def test_weekly_cross_section_ignores_nan_prices() -> None:
    panel, mask, spec = _momentum_setup()
    close = panel.close.copy()
    close[2, 0] = np.nan
    panel = Panel(
        times=panel.times,
        symbols=panel.symbols,
        close=close,
        quote_volume=panel.quote_volume,
        onboard_s=panel.onboard_s,
    )

    report = weekly_cross_section(panel, mask, spec=spec)

    assert report.n_periods == 1
    assert report.periods[0].n_eligible == 3, "未来价 NaN 的品种必须剔除"


def test_weekly_cross_section_assigns_train_and_holdout_by_entry_time() -> None:
    panel, mask, spec = _momentum_setup(split_ts=14_400)

    report = weekly_cross_section(panel, mask, spec=spec)

    assert report.train.n == 0
    assert report.holdout.n == 1
    assert report.periods[0].segment == "holdout"
    assert report.holdout.mean_net == pytest.approx(report.periods[0].net)


def test_weekly_cross_section_yearly_groups_periods_by_calendar_year() -> None:
    times = [
        1_591_056_000,  # 2020-06-01
        1_591_142_400,  # 2020-06-02
        1_622_592_000,  # 2021-06-01
        1_622_678_400,  # 2021-06-02
        1_625_000_000,  # 2021-07-01
    ]
    close = np.array(
        [
            [1.0, 1.0, 1.0, 1.0],
            [1.4, 1.2, 0.8, 0.6],
            [1.54, 1.32, 0.72, 0.54],
            [1.6, 1.4, 0.7, 0.5],
            [1.65, 1.45, 0.68, 0.48],
        ],
        dtype=np.float64,
    )
    panel = _panel(close, times)
    mask = np.ones(close.shape, dtype=np.bool_)

    report = weekly_cross_section(panel, mask, spec=_small_spec())

    assert [row.year for row in report.yearly] == [2020, 2021]
    assert [row.periods for row in report.yearly] == [1, 2]
    assert sum(row.periods for row in report.yearly) == report.n_periods == 3


# --- 判定 ---------------------------------------------------------------


def test_decide_survives_when_all_criteria_met() -> None:
    verdict = _decide()

    assert verdict.state is VerdictState.SURVIVES, verdict.reason


def test_decide_is_insufficient_below_sample_thresholds() -> None:
    assert _decide(train_n=99).state is VerdictState.INSUFFICIENT
    assert _decide(holdout_n=99).state is VerdictState.INSUFFICIENT


def test_decide_kills_when_holdout_mean_not_positive() -> None:
    assert _decide(holdout_mean_net=0.0).state is VerdictState.KILLED


def test_decide_kills_when_holdout_ci_low_not_positive() -> None:
    assert _decide(holdout_ci_low=0.0).state is VerdictState.KILLED


def test_decide_kills_when_train_sign_disagrees() -> None:
    assert _decide(train_mean_net=-0.001).state is VerdictState.KILLED


def test_decide_kills_when_holdout_years_not_broad() -> None:
    assert _decide(holdout_positive_years=1).state is VerdictState.KILLED
    assert _decide(holdout_positive_years=0, holdout_years=0).state is (
        VerdictState.KILLED
    )


def test_tier_for_state_maps_three_outcomes() -> None:
    assert tier_for_state(VerdictState.SURVIVES) is EvidenceTier.C
    assert tier_for_state(VerdictState.KILLED) is EvidenceTier.REJECTED
    assert tier_for_state(VerdictState.INSUFFICIENT) is EvidenceTier.INSUFFICIENT


# --- 资金费敏感度 -------------------------------------------------------


def test_funding_diagnostic_charges_long_high_funding() -> None:
    panel, mask, spec = _momentum_setup()
    funding = {
        symbol: FundingRates(
            symbol=symbol,
            times=np.asarray([28_800], dtype=np.int64),
            rates=np.asarray([rate], dtype=np.float64),
        )
        for symbol, rate in zip(panel.symbols, (0.01, 0.01, 0.0, 0.0), strict=True)
    }

    diag = funding_diagnostic(panel, mask, funding, spec=spec)

    assert diag is not None
    assert diag.n_symbols == 4
    assert diag.n_periods == 1
    assert diag.mean_gross == pytest.approx(0.20)
    assert diag.mean_funding == pytest.approx(0.01)
    assert diag.mean_net_cost == pytest.approx(0.20 - 0.0028)
    assert diag.mean_net_funding == pytest.approx(0.20 - 0.0028 - 0.01)
    assert diag.ci_low == pytest.approx(diag.mean_net_funding)


def test_funding_diagnostic_requires_covering_series() -> None:
    panel, mask, spec = _momentum_setup()
    late = FundingRates(
        symbol="S0USDT",
        times=np.asarray([28_800 + 10 * 86_400], dtype=np.int64),
        rates=np.asarray([0.01], dtype=np.float64),
    )

    diag = funding_diagnostic(panel, mask, {"S0USDT": late}, spec=spec)

    assert diag is None, "只有 1 个覆盖品种，凑不出每边至少 1 个"


def test_funding_diagnostic_returns_none_without_funding() -> None:
    panel, mask, spec = _momentum_setup()

    assert funding_diagnostic(panel, mask, {}, spec=spec) is None


def test_weekly_report_embeds_funding_diagnostic() -> None:
    panel, mask, spec = _momentum_setup()
    funding = {
        symbol: FundingRates(
            symbol=symbol,
            times=np.asarray([28_800], dtype=np.int64),
            rates=np.asarray([0.0], dtype=np.float64),
        )
        for symbol in panel.symbols
    }

    report = weekly_cross_section(panel, mask, spec=spec, funding=funding)

    assert report.funding is not None
    assert report.funding.n_symbols == 4


def test_load_funding_cache_reads_parquet(tmp_path: Path) -> None:
    pd.DataFrame({"time": [14_400, 28_800], "rate": [0.0001, -0.0002]}).to_parquet(
        tmp_path / "AUSDT.parquet", index=False
    )
    (tmp_path / "README.txt").write_text("ignore", encoding="utf-8")

    loaded = load_funding_cache(tmp_path)

    assert set(loaded) == {"AUSDT"}
    series = loaded["AUSDT"]
    assert series.times.tolist() == [14_400, 28_800]
    assert series.rates.tolist() == pytest.approx([0.0001, -0.0002])


# --- 报告、证据与台账 ---------------------------------------------------


def test_render_markdown_contains_required_sections() -> None:
    panel, mask, spec = _momentum_setup(split_ts=14_400)

    report = weekly_cross_section(panel, mask, spec=spec)
    text = render_markdown(report)

    assert "xs-weekly-momentum-v1" in text
    assert "survivor-conditional" in text
    assert "资金费" in text
    assert "## 判定" in text
    assert "INSUFFICIENT" in text


def test_write_report_writes_md_and_json(tmp_path: Path) -> None:
    panel, mask, spec = _momentum_setup(split_ts=14_400)
    report = weekly_cross_section(panel, mask, spec=spec)

    path = write_report(report, tmp_path)

    assert path.name == "XS_WEEKLY_MOMENTUM.md"
    payload = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert payload["schema"] == "xs-weekly-momentum-v1"
    assert payload["spec_hash"] == fingerprint(spec)
    assert payload["verdict"]["state"] == "INSUFFICIENT"
    assert len(payload["periods"]) == 1


def test_build_evidence_records_spec_hash_and_tier() -> None:
    panel, mask, spec = _momentum_setup(split_ts=14_400)
    report = weekly_cross_section(panel, mask, spec=spec)

    evidence = build_evidence(report)

    assert len(evidence.records) == 1
    record = evidence.records[0]
    assert record.hypothesis_id == HYPOTHESIS_ID
    assert record.family == FAMILY
    assert record.spec_hash == fingerprint(spec)
    assert record.tier is EvidenceTier.INSUFFICIENT
    assert record.n == 1
    assert record.mean == pytest.approx(report.holdout.mean_net)


def test_append_trial_is_idempotent(tmp_path: Path) -> None:
    panel, mask, spec = _momentum_setup(split_ts=14_400)
    evidence = build_evidence(weekly_cross_section(panel, mask, spec=spec))
    ledger_path = tmp_path / "trials.jsonl"

    first = append_trial(evidence, ledger_path)
    second = append_trial(evidence, ledger_path)

    assert first == 1, "首次应写入 1 行台账"
    assert second == 0, "同一 spec 重跑不得重复写入"
    assert TrialLedger(ledger_path).attempts(FAMILY) == 1
