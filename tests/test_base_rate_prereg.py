"""基率池唯一出口 CLI：候选 → registry 追加；非候选 / 重复声明被拒绝。"""

from __future__ import annotations

import json
from pathlib import Path

from chart_pattern_recognition.evaluation.base_rate_prereg import main
from chart_pattern_recognition.research.base_rate_gate import load_registry


def _conv_breakout_payload() -> dict[str, object]:
    return {
        "market": "usdm",
        "method": {
            "summary": {
                "intervals": [
                    {
                        "coverage": {"interval": "1d"},
                        "baseline": {
                            "n_bars": 1000,
                            "windows": {"3": [0.02, 0.40]},
                        },
                        "breakouts": [
                            {
                                "group": "4pt",
                                "direction": "up",
                                "n": 110,
                                "windows": [{"bars": 3, "n": 110, "hit_rate": 0.6}],
                            }
                        ],
                    }
                ]
            }
        },
    }


def _checks_payload() -> dict[str, object]:
    return {
        "version": "base-rate-checks-v2",
        "market": "usdm",
        "cells": [
            {
                "interval": "1d",
                "group": "4pt",
                "direction": "up",
                "bars": 3,
                "n": 110,
                "hit_rate": 0.6,
                "breadth": 0.75,
                "discovery_lift": 0.10,
                "holdout_lift": 0.05,
            }
        ],
    }


def _cell_id(review: Path) -> str:
    from chart_pattern_recognition.evaluation.base_rate_report import build_pool

    build = build_pool(review)
    assert len(build.pool.cells) == 1
    return build.pool.cells[0].cell_id


def test_cli_declares_once_and_rejects_duplicates(tmp_path: Path) -> None:
    review = tmp_path / "review"
    review.mkdir()
    (review / "CONVERGENCE_BREAKOUT_usdm.json").write_text(
        json.dumps(_conv_breakout_payload()), encoding="utf-8"
    )
    (review / "BASE_RATES_CHECKS_usdm.json").write_text(
        json.dumps(_checks_payload()), encoding="utf-8"
    )
    cell_id = _cell_id(review)
    ledger = tmp_path / "trials.jsonl"
    registry = review / "BASE_RATES_PREREGS.json"
    args = [
        "--cell-id",
        cell_id,
        "--hypothesis-id",
        "BR-TEST-001",
        "--frozen-at",
        "2026-12-30",
        "--review-dir",
        str(review),
        "--ledger",
        str(ledger),
    ]
    assert main(args) == 0
    records = load_registry(registry)
    assert len(records) == 1
    assert records[0].hypothesis_id == "BR-TEST-001"
    assert records[0].cell_id == cell_id

    assert main(args) == 1, "同一 definition 不得二次预注册"
    assert len(load_registry(registry)) == 1


def test_cli_voids_then_allows_reopen_with_new_hypothesis(tmp_path: Path) -> None:
    review = tmp_path / "review"
    review.mkdir()
    (review / "CONVERGENCE_BREAKOUT_usdm.json").write_text(
        json.dumps(_conv_breakout_payload()), encoding="utf-8"
    )
    (review / "BASE_RATES_CHECKS_usdm.json").write_text(
        json.dumps(_checks_payload()), encoding="utf-8"
    )
    cell_id = _cell_id(review)
    ledger = tmp_path / "trials.jsonl"
    registry = review / "BASE_RATES_PREREGS.json"
    common = [
        "--cell-id",
        cell_id,
        "--frozen-at",
        "2026-12-30",
        "--review-dir",
        str(review),
        "--ledger",
        str(ledger),
    ]
    assert main([*common, "--hypothesis-id", "BR-TEST-001"]) == 0

    assert (
        main(
            [
                "--void",
                "BR-TEST-001",
                "--reason",
                "旧口径作废",
                "--superseded-by",
                "BR-TEST-002",
                "--registry",
                str(registry),
            ]
        )
        == 0
    )
    records = load_registry(registry)
    assert len(records) == 1
    assert not records[0].is_active
    assert records[0].invalidation_reason == "旧口径作废"
    assert records[0].superseded_by == "BR-TEST-002"

    assert main([*common, "--hypothesis-id", "BR-TEST-002"]) == 0
    reopened = load_registry(registry)
    assert [item.hypothesis_id for item in reopened] == ["BR-TEST-001", "BR-TEST-002"]
    assert not reopened[0].is_active
    assert reopened[1].is_active

    assert (
        main(
            [
                "--void",
                "R-NOPE",
                "--reason",
                "不存在",
                "--registry",
                str(registry),
            ]
        )
        == 1
    )


def test_cli_rejects_unknown_cell(tmp_path: Path) -> None:
    review = tmp_path / "review"
    review.mkdir()
    (review / "CONVERGENCE_BREAKOUT_usdm.json").write_text(
        json.dumps(_conv_breakout_payload()), encoding="utf-8"
    )
    (review / "BASE_RATES_CHECKS_usdm.json").write_text(
        json.dumps(_checks_payload()), encoding="utf-8"
    )
    assert (
        main(
            [
                "--cell-id",
                "deadbeefdeadbeef",
                "--hypothesis-id",
                "BR-TEST-001",
                "--frozen-at",
                "2026-12-30",
                "--review-dir",
                str(review),
                "--ledger",
                str(tmp_path / "trials.jsonl"),
            ]
        )
        == 1
    )
    assert load_registry(review / "BASE_RATES_PREREGS.json") == ()