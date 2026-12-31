"""MSF 证伪 atlas 报告：台账行、渲染与落盘。"""

from __future__ import annotations

import json
from pathlib import Path

from chart_pattern_recognition.core.evidence_tier import EvidenceTier
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.evaluation.msf_atlas import (
    CELLS,
    CellRow,
    CellState,
    FactCell,
    Report,
)
from chart_pattern_recognition.evaluation.msf_falsify_report import (
    FAMILY,
    VERSION,
    render_markdown,
    trial_records,
    write_report,
)

_DATA_START = "2018-01-01T00:00:00+00:00"
_DATA_END = "2026-12-07T00:00:00+00:00"
_RECORDED_AT = "2026-12-07T12:00:00+00:00"


def _row(
    cell: FactCell,
    *,
    n: int = 40,
    state: CellState = CellState.KILLED,
    reason: str = "mean<=0",
    p_adj: float | None = 0.5,
) -> CellRow:
    return CellRow(
        cell=cell,
        n=n,
        mean=0.05,
        ci_low=-0.10,
        ci_high=0.20,
        control_n=n * 5,
        control_mean=-0.02,
        excess=0.07,
        excess_low=-0.05,
        excess_high=0.19,
        base_n=1200,
        base_mean=0.03,
        p_raw=0.40,
        p_adj=p_adj,
        state=state,
        reason=reason,
    )


def _report(rows: tuple[CellRow, ...] | None = None) -> Report:
    return Report(
        rows=rows if rows is not None else tuple(_row(cell) for cell in CELLS),
        n_events=1277,
        n_symbols=8,
        data_start=_DATA_START,
        data_end=_DATA_END,
        generated_at="2026-12-07T12:00:00+00:00",
    )


def test_trial_records_cover_every_cell_once() -> None:
    records = trial_records(
        _report().rows,
        data_start=_DATA_START,
        data_end=_DATA_END,
        recorded_at=_RECORDED_AT,
    )

    assert len(records) == 27
    assert len({record.spec_hash for record in records}) == 27
    assert {record.family for record in records} == {FAMILY}
    assert {record.version for record in records} == {VERSION}
    assert {record.market for record in records} == {Market.SPOT}


def test_trial_records_map_state_to_evidence_tier() -> None:
    cells = CELLS[:3]
    rows = (
        _row(cells[0], state=CellState.SURVIVES, p_adj=0.001),
        _row(cells[1], state=CellState.KILLED, p_adj=0.5),
        _row(cells[2], n=10, state=CellState.INSUFFICIENT, p_adj=None),
    )

    records = trial_records(
        rows,
        data_start=_DATA_START,
        data_end=_DATA_END,
        recorded_at=_RECORDED_AT,
    )

    assert [record.tier for record in records] == [
        EvidenceTier.C,
        EvidenceTier.REJECTED,
        EvidenceTier.INSUFFICIENT,
    ]
    assert records[2].p_adjusted is None
    assert records[0].p_adjusted == 0.001


def test_render_markdown_reports_survivor_and_kill_rules() -> None:
    cells = CELLS[:2]
    rows = (
        _row(cells[0], state=CellState.SURVIVES, p_adj=0.001),
        _row(cells[1], state=CellState.KILLED, p_adj=0.5),
    )
    text = render_markdown(_report(rows))

    assert "MSF 证伪 atlas" in text
    assert "SURVIVES" in text
    assert f"| {cells[0].fact.value} | {cells[0].label} |" in text
    assert "0.10R" in text, "SESOI 必须出现在判读里"
    assert "不得" in text, "报告必须写明禁止事项"


def test_write_report_creates_markdown_and_json(tmp_path: Path) -> None:
    report = _report()

    path = write_report(report, tmp_path)

    assert path.exists()
    assert path.suffix == ".md"
    payload = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert payload["family"] == FAMILY
    assert payload["version"] == VERSION
    assert len(payload["rows"]) == 27
    assert payload["summary"]["survivors"] == 0
