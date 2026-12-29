"""基率池唯一出口 CLI：把一个候选格冻结成预注册并追加 registry。

用法::

    uv run python -m chart_pattern_recognition.evaluation.base_rate_prereg \\
        --cell-id <cell_id> --hypothesis-id BR-001 --frozen-at 2026-12-30

只读 `.data/trade-review/`（池报告 + 核验 sidecar）与 `evidence/trials.jsonl`，
只写 registry（默认 `.data/trade-review/BASE_RATES_PREREGS.json`）。
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from ..research.base_rate_gate import (
    DEFAULT_LEDGER_PATH,
    DEFAULT_MIN_BREADTH,
    DEFAULT_MIN_FORWARD_N,
    DEFAULT_MIN_LIFT_CI_LOW,
    DEFAULT_REGISTRY_NAME,
    GateError,
    Preregistration,
    declare_preregistration,
)
from ..research.ledger import LedgerBudgetExceeded
from .base_rate_report import REVIEW_DIR, build_pool

__all__ = ["main"]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="基率池唯一出口：候选 → 冻结预注册（写 BASE_RATES_PREREGS.json）"
    )
    parser.add_argument("--cell-id", required=True)
    parser.add_argument("--hypothesis-id", required=True)
    parser.add_argument(
        "--frozen-at", required=True, help="YYYY-MM-DD；只接受这之后新产生的事件"
    )
    parser.add_argument("--review-dir", type=Path, default=REVIEW_DIR)
    parser.add_argument("--registry", type=Path, default=None)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER_PATH)
    parser.add_argument(
        "--min-forward-n", type=int, default=DEFAULT_MIN_FORWARD_N
    )
    parser.add_argument("--min-breadth", type=float, default=DEFAULT_MIN_BREADTH)
    parser.add_argument(
        "--min-lift-ci-low", type=float, default=DEFAULT_MIN_LIFT_CI_LOW
    )
    args = parser.parse_args(argv)

    review_dir = Path(args.review_dir)
    registry = (
        Path(args.registry)
        if args.registry is not None
        else review_dir / DEFAULT_REGISTRY_NAME
    )
    build = build_pool(review_dir)
    try:
        prereg = declare_preregistration(
            build.pool,
            str(args.cell_id),
            hypothesis_id=str(args.hypothesis_id),
            frozen_at=str(args.frozen_at),
            registry_path=registry,
            ledger_path=Path(args.ledger),
            min_forward_n=int(args.min_forward_n),
            min_breadth=float(args.min_breadth),
            min_lift_ci_low=float(args.min_lift_ci_low),
        )
    except (GateError, LedgerBudgetExceeded) as exc:
        print(f"拒绝预注册：{exc}")
        return 1
    print(_summary(prereg, registry))
    return 0


def _summary(prereg: Preregistration, registry: Path) -> str:
    cell = prereg.cell
    interval = cell.lift_ci()
    lift_ci = (
        "—"
        if interval is None
        else f"[{interval[0]:+.3f}, {interval[1]:+.3f}]"
    )
    target = (
        f"格：{cell.cell_id} | {cell.market} {cell.interval} | "
        f"{cell.condition} → {cell.outcome} @ {cell.window}"
    )
    snapshot = (
        f"发现样本：n={cell.n} rate={cell.rate:.3f} "
        f"lift={cell.lift:+.3f} lift 95% CI={lift_ci}"
    )
    criteria = (
        f"判据：frozen_at={prereg.frozen_at} "
        f"min_forward_n={prereg.min_forward_n} "
        f"min_breadth={prereg.min_breadth} "
        f"min_lift_ci_low={prereg.min_lift_ci_low}"
    )
    return "\n".join(
        [
            f"已预注册 {prereg.hypothesis_id}（spec {prereg.spec_hash}）",
            target,
            snapshot,
            criteria,
            f"registry：{registry}",
        ]
    )


if __name__ == "__main__":
    raise SystemExit(main())