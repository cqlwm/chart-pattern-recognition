"""旧裸 symbol 布局迁移：dry-run、幂等、冲突与证据补字段。"""

from __future__ import annotations

import json
from pathlib import Path

from chart_pattern_recognition.migrations.instruments import migrate


def _write(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _cases_payload() -> dict[str, object]:
    return {
        "cases": [
            {
                "id": "boundary-momentum-v1",
                "data": {
                    "market": "futures",
                    "path_template": ".data/{symbol}_{interval}.parquet",
                    "series": [
                        {
                            "symbols": ["BTCUSDT"],
                            "interval": "1h",
                        }
                    ],
                },
            }
        ]
    }


def test_dry_run_reports_moves_without_touching_disk(tmp_path: Path) -> None:
    five_min = tmp_path / ".data" / "klines5m" / "BTCUSDT_5m.parquet"
    five_min.parent.mkdir(parents=True)
    five_min.write_bytes(b"five")
    legacy = tmp_path / ".data" / "SOLUSDT_1h.parquet"
    legacy.write_bytes(b"spot")

    report = migrate(tmp_path, apply=False, only="data")

    assert report.moved
    assert five_min.exists(), "dry-run 不能移动文件"
    assert legacy.exists(), "dry-run 不能移动文件"
    assert not (tmp_path / ".data" / "klines" / "spot").exists()


def test_apply_uses_cases_allowlist_for_futures(tmp_path: Path) -> None:
    data = tmp_path / ".data"
    (data / "klines5m").mkdir(parents=True)
    (data / "klines5m" / "ETHUSDT_5m.parquet").write_bytes(b"five")
    (data / "BTCUSDT_1h.parquet").write_bytes(b"usdm")
    (data / "SOLUSDT_1h.parquet").write_bytes(b"spot")
    (data / "notes.parquet").write_bytes(b"unknown")
    _write(tmp_path / "evidence" / "cases.json", _cases_payload())

    report = migrate(tmp_path, apply=True, only="all")

    assert (data / "klines" / "usdm" / "BTCUSDT_1h.parquet").exists()
    assert (data / "klines" / "spot" / "SOLUSDT_1h.parquet").exists()
    assert (data / "klines" / "spot" / "ETHUSDT_5m.parquet").exists()
    assert (data / "notes.parquet").exists(), "无法判断归属的文件必须留在原地"
    assert any("notes.parquet" in item for item in report.ambiguous)
    assert not (data / "BTCUSDT_1h.parquet").exists()
    assert not (data / "klines5m" / "ETHUSDT_5m.parquet").exists()


def test_apply_is_idempotent(tmp_path: Path) -> None:
    data = tmp_path / ".data"
    data.mkdir()
    (data / "SOLUSDT_1h.parquet").write_bytes(b"spot")
    _write(tmp_path / "evidence" / "cases.json", _cases_payload())

    first = migrate(tmp_path, apply=True, only="all")
    second = migrate(tmp_path, apply=True, only="all")

    assert first.moved
    assert second.moved == []
    assert second.conflicts == []
    assert second.evidence_updated == []
    assert second.trials_updated == 0


def test_conflict_is_reported_and_target_is_preserved(tmp_path: Path) -> None:
    data = tmp_path / ".data"
    data.mkdir()
    (data / "SOLUSDT_1h.parquet").write_bytes(b"source")
    target = data / "klines" / "spot" / "SOLUSDT_1h.parquet"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"target")

    report = migrate(tmp_path, apply=True, only="data")

    assert report.conflicts
    assert target.read_bytes() == b"target", "冲突时不能覆盖目标文件"
    assert (data / "SOLUSDT_1h.parquet").exists(), "冲突时源文件必须保留"


def test_evidence_record_gets_market_and_schema_v3(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    _write(
        evidence / "setup_evidence.json",
        {
            "schema_version": 2,
            "records": [{"id": "S3", "symbol": "BTCUSDT"}],
        },
    )

    report = migrate(tmp_path, apply=True, only="evidence")

    payload = json.loads((evidence / "setup_evidence.json").read_text(encoding="utf-8"))
    assert payload["schema_version"] == 3
    assert payload["records"][0]["market"] == "spot"
    assert report.evidence_updated == [str(evidence / "setup_evidence.json")]
    assert list(evidence.glob("setup_evidence.json.bak-*"))


def test_trials_jsonl_gets_market_and_backup(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    trials = evidence / "trials.jsonl"
    trials.write_text(
        json.dumps({"trial_id": "t1", "symbol": "BTCUSDT"}) + "\n",
        encoding="utf-8",
    )

    report = migrate(tmp_path, apply=True, only="evidence")

    record = json.loads(trials.read_text(encoding="utf-8").strip())
    assert record["market"] == "spot"
    assert report.trials_updated == 1
    assert list(evidence.glob("trials.jsonl.bak-*"))


def test_cases_migrates_futures_and_path_template(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    _write(evidence / "cases.json", _cases_payload())

    report = migrate(tmp_path, apply=True, only="evidence")

    payload = json.loads((evidence / "cases.json").read_text(encoding="utf-8"))
    data = payload["cases"][0]["data"]
    assert data["market"] == "usdm"
    assert data["path_template"] == ".data/klines/{market}/{symbol}_{interval}.parquet"
    assert report.cases_updated == [str(evidence / "cases.json")]


def test_evidence_file_without_records_is_skipped(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    _write(evidence / "range_ablation.json", {"rows": []})

    report = migrate(tmp_path, apply=True, only="evidence")

    assert str(evidence / "range_ablation.json") in report.skipped
    assert report.evidence_updated == []
