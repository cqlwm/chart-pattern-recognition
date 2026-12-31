"""`.memory` 索引守门：README 覆盖全部文档、链接存在、编号唯一、类型/状态合法。"""

from __future__ import annotations

import re
from pathlib import Path

_MEMORY = Path(__file__).resolve().parents[1] / ".memory"
_INDEX = _MEMORY / "README.md"
_ROW = re.compile(
    r"^\|\s*\[(\d{2,3})\]\(([^)]+)\)\s*\|\s*(.*?)\s*\|\s*(\w+)\s*\|\s*(\w+)\s*\|\s*(\d{4}-\d{2}-\d{2})\s*\|\s*(.*?)\s*\|\s*$"
)
_LINK = re.compile(r"\]\(([^)]+\.md)\)")
_TYPES = frozenset({"arch", "log", "prereg", "note"})
_STATUSES = frozenset({"active", "frozen", "superseded", "archived"})
_FILENAME = re.compile(r"^(\d{2,3})-[a-z0-9-]+\.md$")


def _rows() -> list[re.Match[str]]:
    """索引表中形如 `| [01](01-x.md) | 标题 | 类型 | 状态 | 日期 | 备注 |` 的行。"""
    rows: list[re.Match[str]] = []
    for line in _INDEX.read_text(encoding="utf-8").splitlines():
        match = _ROW.match(line)
        if match:
            rows.append(match)
    return rows


def _doc_files() -> set[str]:
    return {p.name for p in _MEMORY.glob("*.md")} - {"README.md"}


def test_index_lists_every_memory_doc() -> None:
    rows = _rows()
    indexed = {m.group(2) for m in rows}
    docs = _doc_files()
    missing = sorted(docs - indexed)
    stale = sorted(indexed - docs)
    assert not missing, f"以下文档未登记到 .memory/README.md：{missing}"
    assert not stale, f"索引里有不存在的文档：{stale}"


def test_index_row_count_matches_docs() -> None:
    rows = _rows()
    assert len(rows) == len(_doc_files()), f"索引行数 {len(rows)} != 文档数 {len(_doc_files())}"


def test_every_memory_link_exists() -> None:
    text = _INDEX.read_text(encoding="utf-8")
    broken = sorted({target for target in _LINK.findall(text) if not (_MEMORY / target).exists()})
    assert not broken, f"索引中的链接不存在：{broken}"


def test_index_numbers_unique_and_match_filename_prefix() -> None:
    numbers: list[str] = []
    for row in _rows():
        number, filename = row.group(1), row.group(2)
        m = _FILENAME.match(filename)
        assert m, f"文件名不符合 <编号>-<slug>.md：{filename}"
        assert m.group(1) == number, f"编号列 {number} 与文件名 {filename} 不一致"
        numbers.append(number)
    duplicated = sorted({n for n in numbers if numbers.count(n) > 1})
    assert not duplicated, f"编号重复：{duplicated}"


def test_index_types_and_statuses_are_known() -> None:
    for row in _rows():
        filename, kind, status = row.group(2), row.group(4), row.group(5)
        assert kind in _TYPES, f"{filename} 类型非法：{kind}"
        assert status in _STATUSES, f"{filename} 状态非法：{status}"


def test_filenames_follow_number_prefix_rule() -> None:
    bad = sorted(name for name in _doc_files() if not _FILENAME.match(name))
    assert not bad, f"以下文件名不符合 <编号>-<slug>.md：{bad}"
