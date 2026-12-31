"""`cpr social outbox`：取件、列表与回写状态的命令行契约。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chart_pattern_recognition.cli.app import build_parser
from chart_pattern_recognition.cli.commands import make_context
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.social.outbox import (
    OutboxStore,
    SocialPostDraft,
    SocialPostTemplate,
)

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def _seed(root: Path) -> str:
    store = OutboxStore(root)
    post = store.create(
        SocialPostDraft(
            symbol="SOLUSDT",
            market=Market.USDM,
            interval="5m",
            base_asset="SOL",
            title="$SOL · 5m 结构速览",
            content="结构：最近确认高点 56.40 / 低点 54.60。",
            template=SocialPostTemplate.STRUCTURE,
            image_png=PNG_BYTES,
        ),
        now=1_700_000_000,
    )
    return post.id


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    parser = build_parser()
    args = parser.parse_args(argv)
    context = make_context(args)
    code = int(args.handler(args, context))
    captured = capsys.readouterr()
    return code, captured.out


def test_list_and_next_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    post_id = _seed(tmp_path)
    code, output = _run(
        [
            "--json",
            "social",
            "outbox",
            "list",
            "--root",
            str(tmp_path),
            "--status",
            "pending",
        ],
        capsys,
    )
    assert code == 0, "list 应成功"
    payload = json.loads(output)
    assert [item["id"] for item in payload["posts"]] == [post_id], "应列出一条 pending"

    code, output = _run(
        ["--json", "social", "outbox", "next", "--root", str(tmp_path)],
        capsys,
    )
    assert code == 0, "next 应成功"
    payload = json.loads(output)
    assert payload["request"]["id"] == post_id, "next 应返回最早 pending"
    assert payload["request"]["content"].startswith("结构"), "应返回完整文案"
    assert payload["image_path"].endswith("card.png"), "应返回图片绝对路径"


def test_sent_marks_request_done(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    post_id = _seed(tmp_path)
    code, output = _run(
        [
            "--json",
            "social",
            "outbox",
            "sent",
            post_id,
            "--root",
            str(tmp_path),
            "--post-url",
            "https://www.binance.com/zh-CN/square/post/1",
        ],
        capsys,
    )
    assert code == 0, "sent 应成功"
    payload = json.loads(output)
    assert payload["request"]["status"] == "sent", "应回写 sent"
    assert payload["request"]["post_url"].endswith("/post/1"), "应记录帖子链接"

    code, output = _run(
        ["--json", "social", "outbox", "list", "--root", str(tmp_path), "--status", "pending"],
        capsys,
    )
    assert code == 0, "list 应成功"
    assert json.loads(output)["posts"] == [], "发送后不应再有 pending"


def test_failed_marks_request(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    post_id = _seed(tmp_path)
    code, output = _run(
        [
            "--json",
            "social",
            "outbox",
            "failed",
            post_id,
            "--root",
            str(tmp_path),
            "--error",
            "登录态失效",
        ],
        capsys,
    )
    assert code == 0, "failed 应成功"
    payload = json.loads(output)
    assert payload["request"]["status"] == "failed", "应回写 failed"
    assert payload["request"]["error"] == "登录态失效", "应记录失败原因"
