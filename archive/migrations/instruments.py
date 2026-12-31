"""一次性行情身份迁移：旧裸 symbol 语料与证据补 market。

默认 dry-run；`--apply` 才写盘。迁移脚本是唯一同时认识新旧路径的模块。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from ..instruments import Market

_LEGACY_MARKET = "futures"
_NEW_MARKET = Market.USDM.value


@dataclass(slots=True)
class MigrationReport:
    """迁移结果；dry-run 与 apply 使用同一结构。"""

    moved: list[str] = field(default_factory=list[str])
    skipped: list[str] = field(default_factory=list[str])
    conflicts: list[str] = field(default_factory=list[str])
    ambiguous: list[str] = field(default_factory=list[str])
    evidence_updated: list[str] = field(default_factory=list[str])
    trials_updated: int = 0
    cases_updated: list[str] = field(default_factory=list[str])

    def as_dict(self) -> dict[str, object]:
        return {
            "moved": self.moved,
            "skipped": self.skipped,
            "conflicts": self.conflicts,
            "ambiguous": self.ambiguous,
            "evidence_updated": self.evidence_updated,
            "trials_updated": self.trials_updated,
            "cases_updated": self.cases_updated,
        }


def _stamp() -> str:
    return datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%SZ")


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _move_file(source: Path, target: Path, report: MigrationReport, *, apply: bool) -> None:
    if not source.exists():
        return
    if target.exists():
        if _hash(source) == _hash(target):
            report.skipped.append(f"{source} -> {target}（内容相同）")
        else:
            report.conflicts.append(f"{source} -> {target}（目标已存在且内容不同）")
        return
    report.moved.append(f"{source} -> {target}")
    if apply:
        _ensure_parent(target)
        shutil.move(str(source), str(target))


def _load_object(path: Path) -> dict[str, object] | None:
    """读取 JSON 对象；非对象或解析失败时返回 None。"""
    value: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        return None
    return cast("dict[str, object]", value)


def _object_items(value: object) -> list[dict[str, object]]:
    """把 JSON 数组中的对象元素筛选出来，保持顺序。"""
    if not isinstance(value, list):
        return []
    return [
        cast("dict[str, object]", item)
        for item in cast("list[object]", value)
        if isinstance(item, dict)
    ]


def _futures_allowlist(evidence_dir: Path) -> set[tuple[str, str]]:
    """从 cases.json 读取显式 futures 的 (symbol, interval)。"""
    path = evidence_dir / "cases.json"
    if not path.exists():
        return set()
    payload = _load_object(path)
    if payload is None:
        return set()
    allowed: set[tuple[str, str]] = set()
    for case in _object_items(payload.get("cases")):
        data = case.get("data")
        if not isinstance(data, dict):
            continue
        data_obj = cast("dict[str, object]", data)
        market = data_obj.get("market")
        if market not in (_LEGACY_MARKET, _NEW_MARKET):
            continue
        for item in _object_items(data_obj.get("series")):
            symbols = item.get("symbols")
            interval = item.get("interval")
            if not isinstance(symbols, list) or not isinstance(interval, str):
                continue
            for symbol in cast("list[object]", symbols):
                if isinstance(symbol, str):
                    allowed.add((symbol, interval))
    return allowed


def _migrate_data(root: Path, report: MigrationReport, *, apply: bool) -> None:
    data_dir = root / ".data"
    cache_dir = data_dir / "klines"
    legacy_futures = cache_dir / _LEGACY_MARKET
    usdm = cache_dir / _NEW_MARKET
    if legacy_futures.exists():
        if usdm.exists():
            report.conflicts.append(f"{legacy_futures} -> {usdm}（目标已存在）")
        else:
            report.moved.append(f"{legacy_futures} -> {usdm}")
            if apply:
                legacy_futures.rename(usdm)

    five_min = data_dir / "klines5m"
    if five_min.exists():
        for path in sorted(five_min.glob("*.parquet")):
            _move_file(path, cache_dir / Market.SPOT.value / path.name, report, apply=apply)

    allowlist = _futures_allowlist(root / "evidence")
    for path in sorted(data_dir.glob("*.parquet")):
        parts = path.stem.rsplit("_", 1)
        if len(parts) != 2:
            report.ambiguous.append(str(path))
            continue
        symbol, interval = parts
        market = Market.USDM if (symbol, interval) in allowlist else Market.SPOT
        _move_file(path, cache_dir / market.value / path.name, report, apply=apply)


def _add_market(record: dict[str, object]) -> bool:
    if "market" in record:
        return False
    record["market"] = Market.SPOT.value
    return True


def _migrate_evidence(root: Path, report: MigrationReport, *, apply: bool) -> None:
    evidence_dir = root / "evidence"
    if not evidence_dir.exists():
        return
    for path in sorted(evidence_dir.glob("*.json")):
        if path.name == "cases.json":
            _migrate_cases(path, report, apply=apply)
            continue
        payload = _load_object(path)
        if payload is None:
            continue
        records = payload.get("records")
        if not isinstance(records, list):
            report.skipped.append(str(path))
            continue
        changed = False
        for record in _object_items(cast("list[object]", records)):
            if _add_market(record):
                changed = True
        version = payload.get("schema_version")
        if version != 3:
            payload["schema_version"] = 3
            changed = True
        if not changed:
            continue
        report.evidence_updated.append(str(path))
        if apply:
            backup = path.with_name(f"{path.name}.bak-{_stamp()}")
            backup.write_bytes(path.read_bytes())
            path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

    trials = evidence_dir / "trials.jsonl"
    if not trials.exists():
        return
    lines = trials.read_text(encoding="utf-8").splitlines()
    updated: list[str] = []
    changed_lines = 0
    for line in lines:
        if not line.strip():
            updated.append(line)
            continue
        value: object = json.loads(line)
        if isinstance(value, dict):
            record = cast("dict[str, object]", value)
            if _add_market(record):
                changed_lines += 1
            updated.append(json.dumps(record, ensure_ascii=False, sort_keys=True))
        else:
            updated.append(line)
    if changed_lines:
        report.trials_updated = changed_lines
        if apply:
            backup = trials.with_name(f"{trials.name}.bak-{_stamp()}")
            backup.write_bytes(trials.read_bytes())
            trials.write_text("\n".join(updated) + "\n", encoding="utf-8")


def _migrate_cases(path: Path, report: MigrationReport, *, apply: bool) -> None:
    payload = _load_object(path)
    if payload is None:
        return
    cases = payload.get("cases")
    if not isinstance(cases, list):
        return
    changed = False
    for case in _object_items(cast("list[object]", cases)):
        data = case.get("data")
        if not isinstance(data, dict):
            continue
        data_obj = cast("dict[str, object]", data)
        if data_obj.get("market") == _LEGACY_MARKET:
            data_obj["market"] = _NEW_MARKET
            changed = True
        template = data_obj.get("path_template")
        if isinstance(template, str) and template == ".data/{symbol}_{interval}.parquet":
            data_obj["path_template"] = ".data/klines/{market}/{symbol}_{interval}.parquet"
            changed = True
    if not changed:
        return
    report.cases_updated.append(str(path))
    if apply:
        backup = path.with_name(f"{path.name}.bak-{_stamp()}")
        backup.write_bytes(path.read_bytes())
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


def migrate(
    root: Path,
    *,
    apply: bool = False,
    only: Literal["all", "data", "evidence"] = "all",
) -> MigrationReport:
    """执行或预演迁移；`apply=False` 时只读。"""
    report = MigrationReport()
    if only in ("all", "data"):
        _migrate_data(root, report, apply=apply)
    if only in ("all", "evidence"):
        _migrate_evidence(root, report, apply=apply)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Binance 行情身份规范化迁移")
    parser.add_argument("--apply", action="store_true", help="真正写盘；默认 dry-run")
    parser.add_argument(
        "--only",
        choices=("all", "data", "evidence"),
        default="all",
        help="只迁移数据、证据或全部",
    )
    parser.add_argument("--root", type=Path, default=Path("."), help="项目根目录")
    args = parser.parse_args()
    report = migrate(args.root, apply=bool(args.apply), only=args.only)
    print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
