"""入场 × 出场矩阵报告：数据文件只收 1h / 4h。"""

from __future__ import annotations

from pathlib import Path

from chart_pattern_recognition.evaluation.entry_exit_report import evidence_files


def test_evidence_files_skips_15m_and_unknown_intervals(tmp_path: Path) -> None:
    spot_dir = tmp_path / "klines" / "spot"
    spot_dir.mkdir(parents=True)
    for name in (
        "BTCUSDT_1h.parquet",
        "BTCUSDT_4h.parquet",
        "BTCUSDT_15m.parquet",
        "BTCUSDT_1d.parquet",
        "notes.txt",
    ):
        (spot_dir / name).touch()

    files = evidence_files(tmp_path)

    assert [path.name for path in files] == [
        "BTCUSDT_1h.parquet",
        "BTCUSDT_4h.parquet",
    ]
