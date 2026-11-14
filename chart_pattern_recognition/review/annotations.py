"""复盘人工标注：append-only JSONL，最新一行生效。

不覆盖原始仓位，也不重写整份数据集；并发写入用进程内锁保护。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import cast

from .enums import ReviewProcess
from .ids import validate_dataset_id
from .models import ReviewAnnotation


class AnnotationStore:
    """按数据集隔离的标注存储。"""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._lock = threading.Lock()

    def path(self, dataset_id: str) -> Path:
        return self._root / validate_dataset_id(dataset_id) / "annotations.jsonl"

    def latest(self, dataset_id: str) -> dict[str, ReviewAnnotation]:
        """读取最新标注；不存在文件或坏行都静默跳过。"""

        path = self.path(dataset_id)
        if not path.exists():
            return {}
        result: dict[str, ReviewAnnotation] = {}
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    raw = json.loads(text)
                except json.JSONDecodeError:
                    continue
                annotation = _parse(raw)
                if annotation is not None:
                    result[annotation.trade_id] = annotation
        return result

    def append(
        self, dataset_id: str, annotation: ReviewAnnotation
    ) -> ReviewAnnotation:
        """追加一行并返回同一条标注。"""

        path = self.path(dataset_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "trade_id": annotation.trade_id,
            "reviewed": annotation.reviewed,
            "skipped": annotation.skipped,
            "process": (
                annotation.process.value
                if annotation.process is not None
                else None
            ),
            "note": annotation.note,
            "updated_ms": annotation.updated_ms,
        }
        with self._lock, path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return annotation


def _parse(raw: object) -> ReviewAnnotation | None:
    if not isinstance(raw, dict):
        return None
    row = cast(dict[str, object], raw)
    trade_id = row.get("trade_id")
    if not isinstance(trade_id, str) or trade_id == "":
        return None
    reviewed = row.get("reviewed", False)
    skipped = row.get("skipped", False)
    if not isinstance(reviewed, bool) or not isinstance(skipped, bool):
        return None
    note = row.get("note", "")
    if not isinstance(note, str):
        return None
    updated_ms = row.get("updated_ms")
    if updated_ms is not None and not isinstance(updated_ms, int):
        return None
    process_raw = row.get("process")
    process: ReviewProcess | None
    if process_raw is None:
        process = None
    elif isinstance(process_raw, str):
        try:
            process = ReviewProcess(process_raw)
        except ValueError:
            return None
    else:
        return None
    return ReviewAnnotation(
        trade_id=trade_id,
        reviewed=reviewed,
        skipped=skipped,
        process=process,
        note=note,
        updated_ms=updated_ms,
    )
