"""`cpr` 命令行入口：argparse 子命令、全局选项与退出码。"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from ..core.instruments import Market
from ..core.intervals import SUPPORTED_INTERVALS
from ..derivatives.contracts import Metric
from ..evaluation.perp_bos_forward import LEDGER_PATH
from ..market.klines_store import DEFAULT_CACHE_DIR
from ..pipelines.pull import DEFAULT_WATERMARK_PATH
from ..social.outbox import DEFAULT_OUTBOX_ROOT, SocialPostStatus
from .arena_commands import run_arena, run_arena_worker
from .commands import (
    make_context,
    run_analyze,
    run_chart,
    run_data_fetch,
    run_data_show,
    run_data_status,
    run_episode,
    run_jobs,
    run_patterns,
    run_pull,
    run_scan,
    run_study_triangle,
    run_trader,
)
from .errors import CliError, ExitCode
from .social_commands import (
    run_social_outbox_failed,
    run_social_outbox_list,
    run_social_outbox_next,
    run_social_outbox_sent,
    run_social_outbox_show,
)

PROGRAM = "cpr"


def build_parser() -> argparse.ArgumentParser:
    """构建完整参数树；便于测试直接解析。"""
    parser = argparse.ArgumentParser(
        prog=PROGRAM,
        description="复用项目缓存与指标/形态逻辑的只读命令行。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  cpr data status --symbol ETHUSDT\n"
            "  cpr analyze ETHUSDT 5m --last 500\n"
            "  cpr episode ETHUSDT 5m --at '2026-11-02 15:55' --before 300 --after 120\n"
            "  cpr chart ETHUSDT 5m --last 300 --engine plotext --color always\n"
            "  cpr study triangle ETHUSDT BTCUSDT --interval 5m --last 5000\n"
            "  cpr trader run --db .data/trading/trading.db\n"
            "  cpr jobs run --once\n"
            "  cpr scan run --once --universe 50\n"
            "  cpr arena run --once\n"
            "  cpr arena worker --agent agent_01 --provider scripted --once\n"
        ),
    )
    _add_global_options(parser)
    parser.add_argument("--version", action="version", version="chart-pattern-recognition 0.1.0")
    sub = parser.add_subparsers(dest="command", required=True)

    data = sub.add_parser("data", help="缓存盘点、补齐与明细")
    _add_global_options(data, suppress=True)
    data_sub = data.add_subparsers(dest="data_command", required=True)

    status = data_sub.add_parser("status", help="只读盘点缓存覆盖与缺口")
    _add_global_options(status, suppress=True)
    status.add_argument("--symbol", help="只显示该交易对")
    status.add_argument("--interval", choices=SUPPORTED_INTERVALS, help="只显示该周期")
    status.set_defaults(handler=run_data_status)

    fetch = data_sub.add_parser("fetch", help="在线补齐指定区间")
    _add_global_options(fetch, suppress=True)
    _add_symbol_interval(fetch)
    _add_range_options(fetch)
    fetch.set_defaults(handler=run_data_fetch)

    show = data_sub.add_parser("show", help="打印 OHLCV 明细")
    _add_global_options(show, suppress=True)
    _add_symbol_interval(show)
    _add_range_options(show)
    show.add_argument("--limit", type=int, default=200, help="只打印最后 N 根（0=全部）")
    show.set_defaults(handler=run_data_show)

    analyze = sub.add_parser("analyze", help="as-of 快照 + 折点/形态 + 终端 K 线")
    _add_global_options(analyze, suppress=True)
    _add_symbol_interval(analyze)
    _add_range_options(analyze)
    analyze.add_argument("--at", help="以该根 K 线收盘为 as-of（默认取窗口最后一根）")
    analyze.add_argument("--pattern-limit", type=int, default=8)
    analyze.add_argument("--no-chart", action="store_true", help="不输出终端 K 线")
    analyze.set_defaults(handler=run_analyze)

    chart = sub.add_parser("chart", help="只输出终端 K 线，可叠加折点与价位")
    _add_global_options(chart, suppress=True)
    _add_symbol_interval(chart)
    _add_range_options(chart)
    chart.add_argument("--at", help="以该根 K 线收盘为 as-of")
    chart.add_argument("--no-volume", action="store_true", help="不显示成交量")
    chart.set_defaults(handler=run_chart)

    patterns = sub.add_parser("patterns", help="打印形态关键点与轨道")
    _add_global_options(patterns, suppress=True)
    _add_symbol_interval(patterns)
    _add_range_options(patterns)
    patterns.add_argument("--at", help="以该根 K 线收盘为 as-of")
    patterns.add_argument("--kind", help="按形态类型过滤，如 symmetric_triangle")
    patterns.add_argument(
        "--status",
        choices=["confirmed", "forming"],
        help="按状态过滤",
    )
    patterns.add_argument("--limit", type=int, default=0, help="只显示最后 N 个（0=全部）")
    patterns.set_defaults(handler=run_patterns)

    episode = sub.add_parser("episode", help="以 --at 为 as-of 回放一段行情")
    _add_global_options(episode, suppress=True)
    _add_symbol_interval(episode)
    episode.add_argument("--at", required=True, help="决策根的起始时间（UTC）")
    episode.add_argument("--before", type=int, default=300, help="as-of 之前保留根数")
    episode.add_argument("--after", type=int, default=120, help="as-of 之后保留根数")
    episode.add_argument("--pattern-limit", type=int, default=8)
    episode.add_argument("--no-volume", action="store_true", help="不显示成交量")
    episode.set_defaults(handler=run_episode)

    trader = sub.add_parser("trader", help="交易运行时（模拟盘）")
    _add_global_options(trader, suppress=True)
    trader_sub = trader.add_subparsers(dest="trader_command", required=True)
    trader_run = trader_sub.add_parser("run", help="启动交易运行时（账本唯一写者）")
    _add_global_options(trader_run, suppress=True)
    trader_run.add_argument(
        "--db",
        type=Path,
        default=Path(".data/trading/trading.db"),
        help="交易账本路径（默认 .data/trading/trading.db）",
    )
    trader_run.add_argument(
        "--poll",
        type=float,
        default=2.0,
        help="轮询间隔秒数（默认 2）",
    )
    trader_run.set_defaults(handler=run_trader)

    jobs = sub.add_parser("jobs", help="服务器常驻任务（衍生品采集 + 前向 paper）")
    _add_global_options(jobs, suppress=True)
    jobs_sub = jobs.add_subparsers(dest="jobs_command", required=True)
    jobs_run = jobs_sub.add_parser("run", help="启动调度循环（服务器角色）")
    _add_global_options(jobs_run, suppress=True)
    jobs_run.add_argument(
        "--once",
        action="store_true",
        help="只执行一轮后退出（用于冒烟与手动补跑）",
    )
    jobs_run.set_defaults(handler=run_jobs)

    scan = sub.add_parser("scan", help="区间收敛扫描（后台监控候选）")
    _add_global_options(scan, suppress=True)
    scan_sub = scan.add_subparsers(dest="scan_command", required=True)
    scan_run = scan_sub.add_parser("run", help="启动扫描循环，或 --once 跑一轮")
    _add_global_options(scan_run, suppress=True)
    scan_run.add_argument(
        "--once", action="store_true", help="只跑一轮后退出（用于冒烟与全量回补）"
    )
    scan_run.add_argument(
        "--db",
        type=Path,
        default=Path(".data/convergence/convergence.db"),
        help="候选库路径（默认 .data/convergence/convergence.db）",
    )
    scan_run.add_argument(
        "--universe",
        type=int,
        default=None,
        help="四层漏斗筛选后最多返回 N 个 USDT 永续；不传则使用面板设置（默认 100）",
    )
    scan_run.add_argument(
        "--intervals",
        default=None,
        help="逗号分隔的周期；不传则使用面板设置（默认 1d,4h,1h,30m,15m）",
    )
    scan_run.add_argument(
        "--history", type=int, default=500, help="每对读取的 K 线根数（默认 500）"
    )
    scan_run.add_argument(
        "--batch", type=int, default=40, help="每轮最多处理的品种×周期数（默认 40）"
    )
    scan_run.add_argument(
        "--poll", type=float, default=15.0, help="轮询间隔秒数（默认 15）"
    )
    scan_run.add_argument(
        "--rate",
        type=float,
        default=6.0,
        help="自适应限流的速率上限（默认 6；起始 3，按币安权重头动态调整）",
    )
    scan_run.set_defaults(handler=run_scan)

    arena = sub.add_parser("arena", help="AI 股神竞技场（tick 引擎与 AI Worker）")
    _add_global_options(arena, suppress=True)
    arena_sub = arena.add_subparsers(dest="arena_command", required=True)

    arena_run = arena_sub.add_parser("run", help="启动 tick 引擎（live 游戏库唯一写者）")
    _add_global_options(arena_run, suppress=True)
    arena_run.add_argument(
        "--db",
        type=Path,
        default=Path(".data/arena/arena.db"),
        help="游戏库路径（默认 .data/arena/arena.db）",
    )
    arena_run.add_argument(
        "--poll",
        type=float,
        default=2.0,
        help="轮询间隔秒数（默认 2）",
    )
    arena_run.add_argument(
        "--once",
        action="store_true",
        help="只处理一轮后退出（用于冒烟与手动补跑）",
    )
    arena_run.add_argument(
        "--reset",
        action="store_true",
        help="清空演示/旧数据并按当前行情重建 live 赛季",
    )
    arena_run.set_defaults(handler=run_arena)

    arena_worker = arena_sub.add_parser("worker", help="启动单个 AI Worker")
    _add_global_options(arena_worker, suppress=True)
    arena_worker.add_argument("--agent", required=True, help="选手 id，如 agent_01")
    arena_worker.add_argument(
        "--api-base",
        default=None,
        help="竞技场 API 地址（默认 ARENA_API_BASE 或 http://127.0.0.1:8000）",
    )
    arena_worker.add_argument(
        "--provider",
        choices=["auto", "openai", "scripted"],
        default="auto",
        help="运行模式：openai 使用配置注册表中的提供商（OpenAI 兼容接口），"
        "scripted 使用演示策略，auto 按 API Key 是否配置自动选择（默认 auto）",
    )
    arena_worker.add_argument(
        "--model", default=None, help="覆盖模型调用名（默认读选手配置）"
    )
    arena_worker.add_argument(
        "--base-url",
        default=None,
        help="覆盖 OpenAI 兼容 base_url（默认读提供商配置）",
    )
    arena_worker.add_argument(
        "--api-key-env",
        default=None,
        help="覆盖 API Key 环境变量名（默认读提供商配置）",
    )
    arena_worker.add_argument(
        "--max-steps",
        type=int,
        default=None,
        help="单 tick 最多工具调用步数（默认读选手配置）",
    )
    arena_worker.add_argument(
        "--poll",
        type=float,
        default=2.0,
        help="轮询间隔秒数（默认 2）",
    )
    arena_worker.add_argument(
        "--once",
        action="store_true",
        help="只运行一个 tick 后退出",
    )
    arena_worker.add_argument(
        "--db",
        type=Path,
        default=Path(".data/arena/arena.db"),
        help="读取选手配置的游戏库路径（默认 .data/arena/arena.db）",
    )
    arena_worker.set_defaults(handler=run_arena_worker)

    pull = sub.add_parser("pull", help="从服务器增量拉取数据到本地")
    _add_global_options(pull, suppress=True)
    pull_sub = pull.add_subparsers(dest="pull_command", required=True)

    pull_derivatives = pull_sub.add_parser(
        "derivatives", help="拉取衍生品指标（只增不删）"
    )
    _add_global_options(pull_derivatives, suppress=True)
    pull_derivatives.add_argument(
        "--server",
        help="服务器地址，如 http://203.0.113.10:8000（默认读 CPR_SERVER_URL）",
    )
    pull_derivatives.add_argument("--token", help="查询 token（默认读 CPR_QUERY_TOKEN）")
    pull_derivatives.add_argument("--symbol", action="append", help="只拉该品种，可重复")
    pull_derivatives.add_argument(
        "--metric",
        action="append",
        choices=[metric.value for metric in Metric],
        help="只拉该指标，可重复",
    )
    pull_derivatives.add_argument("--period", default="1h")
    pull_derivatives.add_argument("--since", help="起始时间（UTC），默认用水位")
    pull_derivatives.add_argument("--until", help="结束时间（UTC）")
    pull_derivatives.add_argument(
        "--data-dir",
        type=Path,
        default=Path(".data/derivatives"),
        help="本地 parquet 根目录（默认 .data/derivatives）",
    )
    pull_derivatives.add_argument(
        "--watermark",
        type=Path,
        default=DEFAULT_WATERMARK_PATH,
        help="水位文件（默认 .data/sync/watermarks.json）",
    )
    pull_derivatives.add_argument("--page-limit", type=int, default=1000)
    pull_derivatives.set_defaults(handler=run_pull)

    pull_forward = pull_sub.add_parser(
        "forward", help="拉取前向 paper 台账（远端优先合并）"
    )
    _add_global_options(pull_forward, suppress=True)
    pull_forward.add_argument(
        "--server",
        help="服务器地址，如 http://203.0.113.10:8000（默认读 CPR_SERVER_URL）",
    )
    pull_forward.add_argument("--token", help="查询 token（默认读 CPR_QUERY_TOKEN）")
    pull_forward.add_argument(
        "--ledger",
        type=Path,
        default=LEDGER_PATH,
        help="本地台账路径（默认 .data/forward/perp_bos_short.jsonl）",
    )
    pull_forward.add_argument(
        "--watermark",
        type=Path,
        default=DEFAULT_WATERMARK_PATH,
        help="水位文件（默认 .data/sync/watermarks.json）",
    )
    pull_forward.add_argument("--page-limit", type=int, default=1000)
    pull_forward.set_defaults(handler=run_pull)

    social = sub.add_parser("social", help="社交分发（发帖队列）")
    _add_global_options(social, suppress=True)
    social_sub = social.add_subparsers(dest="social_command", required=True)
    outbox = social_sub.add_parser("outbox", help="发帖队列")
    _add_global_options(outbox, suppress=True)
    outbox_sub = outbox.add_subparsers(dest="outbox_command", required=True)

    outbox_list = outbox_sub.add_parser("list", help="列出队列")
    _add_global_options(outbox_list, suppress=True)
    _add_outbox_root(outbox_list)
    outbox_list.add_argument(
        "--status",
        choices=[status.value for status in SocialPostStatus],
        help="按状态过滤",
    )
    outbox_list.set_defaults(handler=run_social_outbox_list)

    outbox_next = outbox_sub.add_parser("next", help="取最早一条 pending")
    _add_global_options(outbox_next, suppress=True)
    _add_outbox_root(outbox_next)
    outbox_next.set_defaults(handler=run_social_outbox_next)

    outbox_show = outbox_sub.add_parser("show", help="按 ID 查看完整请求")
    _add_global_options(outbox_show, suppress=True)
    _add_outbox_root(outbox_show)
    outbox_show.add_argument("post_id")
    outbox_show.set_defaults(handler=run_social_outbox_show)

    outbox_sent = outbox_sub.add_parser("sent", help="回写发送成功")
    _add_global_options(outbox_sent, suppress=True)
    _add_outbox_root(outbox_sent)
    outbox_sent.add_argument("post_id")
    outbox_sent.add_argument("--post-url", required=True)
    outbox_sent.set_defaults(handler=run_social_outbox_sent)

    outbox_failed = outbox_sub.add_parser("failed", help="回写发送失败")
    _add_global_options(outbox_failed, suppress=True)
    _add_outbox_root(outbox_failed)
    outbox_failed.add_argument("post_id")
    outbox_failed.add_argument("--error", required=True)
    outbox_failed.set_defaults(handler=run_social_outbox_failed)

    study = sub.add_parser("study", help="样本统计（只读，不写证据）")
    _add_global_options(study, suppress=True)
    study_sub = study.add_subparsers(dest="study_command", required=True)
    triangle = study_sub.add_parser("triangle", help="对称三角形首次/二次跌破统计")
    _add_global_options(triangle, suppress=True)
    triangle.add_argument(
        "symbols",
        nargs="+",
        help="一个或多个交易对，支持 ETHUSDT / ETHUSDT.P 别名",
    )
    triangle.add_argument("--interval", default="5m", choices=SUPPORTED_INTERVALS)
    triangle.add_argument("--last", type=int, default=5000, help="每个品种读取最近 N 根")
    triangle.add_argument("--start", help="起始时间（UTC）")
    triangle.add_argument("--end", help="结束时间（UTC）")
    triangle.add_argument(
        "--rule",
        choices=["first_break", "second_break", "second_break_utad"],
        default="second_break_utad",
    )
    triangle.add_argument(
        "--target",
        choices=["structural", "2r"],
        default="structural",
    )
    triangle.add_argument("--min-rr", type=float, default=1.0)
    triangle.add_argument("--fill", choices=["level", "close"], default="level")
    triangle.add_argument("--hold-bars", type=int, default=288)
    triangle.set_defaults(handler=run_study_triangle)

    return parser


def _add_global_options(
    parser: argparse.ArgumentParser,
    *,
    suppress: bool = False,
) -> None:
    """全局选项；subparser 用 `SUPPRESS` 保留主 parser 的值。"""
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=argparse.SUPPRESS if suppress else DEFAULT_CACHE_DIR,
        help="K 线缓存目录（默认 .data/klines）",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        default=argparse.SUPPRESS if suppress else False,
        help="只读缓存，不触网",
    )
    parser.add_argument(
        "--market",
        choices=[market.value for market in Market],
        default=argparse.SUPPRESS if suppress else None,
        help="指定市场：spot / usdm（coinm 暂不支持）；缺省按别名解析，裸 symbol 为现货",
    )
    parser.add_argument(
        "--tz",
        default=argparse.SUPPRESS if suppress else "UTC",
        help="展示时区（默认 UTC）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS if suppress else False,
        help="输出稳定 JSON",
    )
    parser.add_argument(
        "--width",
        type=int,
        default=argparse.SUPPRESS if suppress else 100,
        help="终端图宽度（默认 100 列）",
    )
    parser.add_argument(
        "--height",
        type=int,
        default=argparse.SUPPRESS if suppress else 20,
        help="终端图行数（默认 20）",
    )
    parser.add_argument(
        "--engine",
        choices=["plain", "plotext"],
        default=argparse.SUPPRESS if suppress else "plain",
        help="终端图后端：plain（默认，无色、AI/日志友好）或 plotext（彩色蜡烛图）",
    )
    parser.add_argument(
        "--color",
        choices=["auto", "always", "never"],
        default=argparse.SUPPRESS if suppress else "auto",
        help="plotext 颜色：auto 按 TTY 决定，always/never 强制",
    )


def _add_outbox_root(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_OUTBOX_ROOT,
        help=f"发帖队列根目录（默认 {DEFAULT_OUTBOX_ROOT}）",
    )


def _add_symbol_interval(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "symbol",
        help="交易对：ETHUSDT（现货）或 ETHUSDT.P（U 本位永续）",
    )
    parser.add_argument("interval", choices=SUPPORTED_INTERVALS, help="K 线周期")


def _add_range_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--start", help="起始时间（UTC）")
    parser.add_argument("--end", help="结束时间（UTC）")
    parser.add_argument("--last", type=int, help="最近 N 根已收盘 K 线")


def main(argv: Sequence[str] | None = None) -> int:
    """入口：解析参数、执行 handler、统一异常到退出码。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    context = make_context(args)
    handler = args.handler
    try:
        return int(handler(args, context))
    except CliError as exc:
        print(f"{PROGRAM}: {exc.message}", file=sys.stderr)
        return int(exc.code)
    except KeyboardInterrupt:
        print(f"{PROGRAM}: interrupted", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI 边界必须兜底
        print(f"{PROGRAM}: unexpected error: {exc}", file=sys.stderr)
        return int(ExitCode.ERROR)


if __name__ == "__main__":
    raise SystemExit(main())
