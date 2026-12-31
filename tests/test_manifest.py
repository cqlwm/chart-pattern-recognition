"""L4.8 产物指纹：语义哈希、窗口冻结、校验状态与 append-only。"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.research.manifest import (
    ArtifactManifest,
    BlockedCaseError,
    CaseSpec,
    DataSeriesSpec,
    DataSpec,
    EnvironmentState,
    GitState,
    OutputKind,
    OutputSpec,
    VerifyStatus,
    build_manifest,
    jsonl_prefix_hash,
    latest_manifest,
    load_cases,
    manifest_from_dict,
    manifest_to_dict,
    save_manifest,
    semantic_json_hash,
    verify_manifest,
)

_BASE = 1_577_836_800  # 2020-01-01T00:00:00+00:00
_CREATED = "2026-01-01T00:00:00+00:00"
_OTHER_CREATED = "2026-02-01T00:00:00+00:00"
_SPEC_HASH = "aaaa000000000000"


def _write_parquet(
    root: Path,
    *,
    symbol: str = "BTCUSDT",
    interval: str = "1h",
    times: list[int] | None = None,
    closes: list[float] | None = None,
) -> Path:
    path = root / "data" / "spot" / f"{symbol}_{interval}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    bars = times if times is not None else [_BASE, _BASE + 3600, _BASE + 7200]
    prices = closes if closes is not None else [100.0, 101.0, 102.0]
    frame = pd.DataFrame(
        {
            "time": bars,
            "open": prices,
            "high": [price + 1.0 for price in prices],
            "low": [price - 1.0 for price in prices],
            "close": prices,
            "volume": [1.0 for _ in prices],
        }
    )
    frame.to_parquet(path, index=False)
    return path


def _case(
    *,
    window_end: str = "latest",
    blocked_reason: str | None = None,
    outputs: tuple[OutputSpec, ...] | None = None,
) -> CaseSpec:
    return CaseSpec(
        case_id="case-1",
        hypothesis_id="H1",
        version="v1",
        spec_path="rules.py",
        command=("uv", "run", "python", "-m", "rules"),
        data=DataSpec(
            market=Market.SPOT,
            path_template="data/{market}/{symbol}_{interval}.parquet",
            window_start="2020-01-01T00:00:00+00:00",
            window_end=window_end,
            series=(
                DataSeriesSpec(
                    symbols=("BTCUSDT",),
                    interval="1h",
                    step_seconds=3600,
                ),
            ),
        ),
        outputs=outputs if outputs is not None else (OutputSpec(path="out.json", kind=OutputKind.JSON),),
        blocked_reason=blocked_reason,
    )


def _prepare(root: Path, *, case: CaseSpec | None = None) -> CaseSpec:
    spec = case if case is not None else _case()
    (root / "rules.py").write_text("STOP_ATR = 4.0\n", encoding="utf-8")
    _write_parquet(root)
    (root / "out.json").write_text(
        json.dumps(
            {
                "generated_at": _CREATED,
                "records": [{"spec_hash": _SPEC_HASH, "mean": 0.1}],
            }
        ),
        encoding="utf-8",
    )
    return spec


def _build(
    root: Path,
    case: CaseSpec,
    *,
    created_at: str = _CREATED,
    git: GitState | None = None,
) -> ArtifactManifest:
    return build_manifest(
        case,
        root=root,
        git=git if git is not None else GitState(commit="abc123", dirty=False),
        environment=EnvironmentState(python_version="3.13.0", uv_lock_sha256="lock"),
        created_at=created_at,
    )


def test_semantic_json_hash_ignores_generated_at() -> None:
    first = {"generated_at": "2026-01-01T00:00:00+00:00", "records": [{"mean": 0.1}]}
    second = {"generated_at": "2026-02-01T00:00:00+00:00", "records": [{"mean": 0.1}]}

    assert semantic_json_hash(first) == semantic_json_hash(second)


def test_jsonl_prefix_hash_survives_append(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    lines = [
        json.dumps({"key": "a", "recorded_at": "2026-01-01T00:00:00+00:00"}),
        json.dumps({"key": "b", "recorded_at": "2026-01-02T00:00:00+00:00"}),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rows, digest = jsonl_prefix_hash(path, rows=2)

    path.write_text(
        "\n".join([*lines, json.dumps({"key": "c", "recorded_at": "2026-01-03T00:00:00+00:00"})])
        + "\n",
        encoding="utf-8",
    )

    assert jsonl_prefix_hash(path, rows=rows) == (rows, digest)


def test_data_fingerprint_ignores_bars_outside_window(tmp_path: Path) -> None:
    case = _prepare(tmp_path, case=_case(window_end="2020-01-01T02:00:00+00:00"))
    first = _build(tmp_path, case)

    _write_parquet(
        tmp_path,
        times=[_BASE, _BASE + 3600, _BASE + 7200, _BASE + 10800],
        closes=[100.0, 101.0, 102.0, 999.0],
    )
    second = _build(tmp_path, case, created_at=_OTHER_CREATED)

    assert first.data is not None and second.data is not None
    assert first.data.files[0].digest == second.data.files[0].digest
    assert first.data.digest == second.data.digest
    assert first.manifest_hash == second.manifest_hash


def test_data_fingerprint_changes_when_window_bar_changes(tmp_path: Path) -> None:
    case = _prepare(tmp_path, case=_case(window_end="2020-01-01T02:00:00+00:00"))
    first = _build(tmp_path, case)

    _write_parquet(tmp_path, closes=[100.0, 555.0, 102.0])
    second = _build(tmp_path, case)

    assert first.data is not None and second.data is not None
    assert first.data.files[0].digest != second.data.files[0].digest


def test_gap_ratio_counts_missing_bars(tmp_path: Path) -> None:
    case = _prepare(
        tmp_path,
        case=_case(window_end="2020-01-01T02:00:00+00:00"),
    )
    _write_parquet(
        tmp_path,
        times=[_BASE, _BASE + 7200],
        closes=[100.0, 102.0],
    )

    manifest = _build(tmp_path, case)

    assert manifest.data is not None
    file = manifest.data.files[0]
    assert file.rows == 2
    assert file.missing_bars == 1
    assert file.gap_ratio == pytest.approx(1 / 3)


def test_manifest_hash_ignores_created_at(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    first = _build(tmp_path, case)
    second = _build(tmp_path, case, created_at=_OTHER_CREATED)

    assert first.manifest_hash == second.manifest_hash
    assert first.created_at != second.created_at


def test_manifest_hash_ignores_dirty_file_list(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    first = _build(
        tmp_path,
        case,
        git=GitState(commit="abc123", dirty=True, dirty_files=("a.py",)),
    )
    second = _build(
        tmp_path,
        case,
        git=GitState(commit="abc123", dirty=True, dirty_files=("b.py",)),
    )

    assert first.manifest_hash == second.manifest_hash
    assert first.git.dirty_files != second.git.dirty_files


def test_build_manifest_extracts_spec_hash_from_evidence(tmp_path: Path) -> None:
    case = _prepare(tmp_path)

    manifest = _build(tmp_path, case)

    assert manifest.spec.spec_hashes == (_SPEC_HASH,)


def test_build_manifest_rejects_blocked_case(tmp_path: Path) -> None:
    case = _case(blocked_reason="原始数据已被覆盖")

    with pytest.raises(BlockedCaseError, match="原始数据已被覆盖"):
        _build(tmp_path, case)


def test_build_manifest_raises_on_missing_data_file(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    (tmp_path / "data" / "spot" / "BTCUSDT_1h.parquet").unlink()

    with pytest.raises(FileNotFoundError, match="BTCUSDT_1h.parquet"):
        _build(tmp_path, case)


def test_verify_ok(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    manifest = _build(tmp_path, case)

    report = verify_manifest(
        manifest,
        root=tmp_path,
        git=GitState(commit="abc123", dirty=False),
    )

    assert report.status is VerifyStatus.OK
    assert all(check.ok for check in report.checks)


def test_verify_reports_output_changed(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    manifest = _build(tmp_path, case)
    (tmp_path / "out.json").write_text(
        json.dumps(
            {
                "generated_at": _OTHER_CREATED,
                "records": [{"spec_hash": _SPEC_HASH, "mean": 0.2}],
            }
        ),
        encoding="utf-8",
    )

    report = verify_manifest(
        manifest,
        root=tmp_path,
        git=GitState(commit="abc123", dirty=False),
    )

    assert report.status is VerifyStatus.OUTPUT_CHANGED


def test_verify_ignores_generated_at_change(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    manifest = _build(tmp_path, case)
    (tmp_path / "out.json").write_text(
        json.dumps(
            {
                "generated_at": _OTHER_CREATED,
                "records": [{"spec_hash": _SPEC_HASH, "mean": 0.1}],
            }
        ),
        encoding="utf-8",
    )

    report = verify_manifest(
        manifest,
        root=tmp_path,
        git=GitState(commit="abc123", dirty=False),
    )

    assert report.status is VerifyStatus.OK


def test_verify_reports_data_changed(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    manifest = _build(tmp_path, case)
    _write_parquet(tmp_path, closes=[100.0, 200.0, 102.0])

    report = verify_manifest(
        manifest,
        root=tmp_path,
        git=GitState(commit="abc123", dirty=False),
    )

    assert report.status is VerifyStatus.DATA_CHANGED


def test_verify_reports_spec_changed(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    manifest = _build(tmp_path, case)
    (tmp_path / "rules.py").write_text("STOP_ATR = 8.0\n", encoding="utf-8")

    report = verify_manifest(
        manifest,
        root=tmp_path,
        git=GitState(commit="abc123", dirty=False),
    )

    assert report.status is VerifyStatus.SPEC_CHANGED


def test_verify_reports_dirty_worktree(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    manifest = _build(tmp_path, case)

    report = verify_manifest(
        manifest,
        root=tmp_path,
        git=GitState(commit="abc123", dirty=True, dirty_files=("chart.py",)),
    )

    assert report.status is VerifyStatus.DIRTY_WORKTREE


def test_dirty_manifest_stays_unverifiable_after_worktree_cleans(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    manifest = _build(
        tmp_path,
        case,
        git=GitState(commit="abc123", dirty=True, dirty_files=("rules.py",)),
    )

    report = verify_manifest(
        manifest,
        root=tmp_path,
        git=GitState(commit="abc123", dirty=False),
    )

    assert report.status is VerifyStatus.DIRTY_WORKTREE


def test_verify_reports_commit_changed(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    manifest = _build(tmp_path, case)

    report = verify_manifest(
        manifest,
        root=tmp_path,
        git=GitState(commit="def456", dirty=False),
    )

    assert report.status is VerifyStatus.CODE_CHANGED


def test_append_only_output_survives_append_and_rejects_prefix_rewrite(
    tmp_path: Path,
) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(
        "\n".join(
            [
                json.dumps({"key": "a", "recorded_at": _CREATED}),
                json.dumps({"key": "b", "recorded_at": _CREATED}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    case = _prepare(
        tmp_path,
        case=_case(
            outputs=(
                OutputSpec(path="ledger.jsonl", kind=OutputKind.JSONL, append_only=True),
            )
        ),
    )
    manifest = _build(tmp_path, case)

    with ledger.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"key": "c", "recorded_at": _OTHER_CREATED}) + "\n")

    report = verify_manifest(
        manifest,
        root=tmp_path,
        git=GitState(commit="abc123", dirty=False),
    )
    assert report.status is VerifyStatus.OK

    ledger.write_text(
        "\n".join(
            [
                json.dumps({"key": "rewritten", "recorded_at": _CREATED}),
                json.dumps({"key": "b", "recorded_at": _CREATED}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    report = verify_manifest(
        manifest,
        root=tmp_path,
        git=GitState(commit="abc123", dirty=False),
    )
    assert report.status is VerifyStatus.OUTPUT_CHANGED


def test_manifest_round_trip_and_append_is_idempotent(tmp_path: Path) -> None:
    case = _prepare(tmp_path)
    manifest = _build(tmp_path, case)
    path = tmp_path / "manifests" / "case-1.jsonl"

    assert save_manifest(path, manifest) is True
    assert save_manifest(path, _build(tmp_path, case, created_at=_OTHER_CREATED)) is False
    assert latest_manifest(path) == manifest
    assert manifest_from_dict(manifest_to_dict(manifest)) == manifest


def test_load_cases_parses_registry(tmp_path: Path) -> None:
    path = tmp_path / "cases.json"
    path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "case-1",
                        "hypothesis_id": "H1",
                        "version": "v1",
                        "spec_path": "rules.py",
                        "command": ["uv", "run", "python", "-m", "rules"],
                        "data": {
                            "market": "spot",
                            "path_template": "data/{symbol}_{interval}.parquet",
                            "window": {"start": "2020-01-01T00:00:00+00:00", "end": "latest"},
                            "series": [
                                {
                                    "symbols": ["BTCUSDT"],
                                    "interval": "1h",
                                    "step_seconds": 3600,
                                }
                            ],
                        },
                        "outputs": [{"path": "out.json", "kind": "json"}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    cases = load_cases(path)

    assert cases[0].case_id == "case-1"
    assert cases[0].data is not None
    assert cases[0].data.series[0].symbols == ("BTCUSDT",)
    assert cases[0].outputs[0].kind is OutputKind.JSON
