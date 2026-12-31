# CLI

复用项目缓存、指标、折点与形态逻辑的命令行。源码在
`src/chart_pattern_recognition/cli/`，本目录只放入口与说明，避免复制业务逻辑。
查询类命令只读；写操作仅限 `data fetch`（补 K 线缓存）、`jobs`（采集/前向产物）、
`pull`（合并本地数据）与 `trader`（交易账本）。

## 快速开始

```bash
# 不依赖 console script 安装，直接从项目根目录运行
./CLI/cpr --help

# 或者
uv run python -m chart_pattern_recognition.cli --help

# uv sync 之后也可以
uv run cpr --help
```

默认读取 `.data/klines/` 缓存；`--offline` 只读缓存，不触网。

symbol 支持展示别名：`ETHUSDT` 为现货、`ETHUSDT.P` 为 U 本位永续、`ETHUSD.P` 为币本位
（暂不支持）。也可以显式传 `--market spot|usdm`；后端不再自动猜测市场。

终端图默认 `plain`（无色、AI/日志友好）。想要彩色蜡烛图，安装可选依赖：

```bash
uv sync --extra charts
```

然后加 `--engine plotext`（`--color auto` 默认按 TTY 决定，`always/never` 可强制）。

## 常用命令

```bash
# 缓存盘点：覆盖、缺口、文件大小
./CLI/cpr data status --symbol ETHUSDT
./CLI/cpr data status --json

# 打印 OHLCV 明细
./CLI/cpr data show ETHUSDT 5m --last 200

# as-of 快照 + 折点 + 形态 + 终端 K 线
./CLI/cpr analyze ETHUSDT 5m --last 500
./CLI/cpr analyze ETHUSDT 5m --at "2026-11-02 15:55"

# 只输出终端 K 线
./CLI/cpr chart ETHUSDT 5m --last 300 --width 120 --height 24

# 彩色蜡烛图（需 uv sync --extra charts）
./CLI/cpr chart ETHUSDT 5m --last 300 --engine plotext --color always

# 形态明细
./CLI/cpr patterns ETHUSDT 5m --last 500 --kind symmetric_triangle

# 回放某根 K 线：▲ 为 as-of，之后为事后上下文
./CLI/cpr episode ETHUSDT 5m --at "2026-11-02 15:55"

# 对称三角形跌破统计（只读，不写 evidence）
./CLI/cpr study triangle ETHUSDT BTCUSDT --interval 5m --last 5000
./CLI/cpr study triangle ETHUSDT --rule first_break --target 2r --json

# 服务器任务：手动补跑一轮（衍生品采集 + 前向 paper）
./CLI/cpr jobs run --once

# 从服务器增量拉回本地（读 CPR_SERVER_URL / CPR_QUERY_TOKEN，只增不删）
./CLI/cpr pull derivatives --since 2026-11-01
./CLI/cpr pull forward
```

## 图表后端

- `--engine plain`（默认）：项目自绘的等宽 K 线，`█/▒/│/H/L/~/─/▲`，无 ANSI，
  适合 AI 读取、日志重定向与测试。
- `--engine plotext`：可选后端，使用 `plotext` 的 candlestick/date axis，
  彩色、带坐标轴；超过 180 根自动用 `ohlc` 样式避免过密。
  叠加最近 6 个已确认折点、最近 3 个关键位、形态轨道与 as-of 竖线。
  `plotext` 缺失或渲染失败时自动回退 `plain`，warning 写 stderr。
- `--color auto|always|never`：只影响 plotext；`auto` 在非 TTY 时自动无色。
- `--json` 不渲染图，输出契约与后端无关。

## 时间口径

- 内部一律 epoch 秒；输入默认 UTC，`--tz` 只改展示。
- `--last N`：最近 N 根已收盘 K 线；离线时以缓存最后一根为上限。
- `--at`：该根 K 线收盘时可知，分析只用 `<= as_of` 的数据；这是回放语义，帮助文本中会标注。
- `--start/--end`：闭区间；`--end` 只给日期时取到当天最后一根。

## 输出

默认是固定 section 顺序的文本，便于人和 AI 阅读：

```
ETHUSDT 5m · 2026-11-01 14:05 → 2026-11-03 07:00 UTC
bars 492 · market spot · source cache · as_of ...
last ... · trend 价下 · vol 中 · atr 0.17%
structure 下降 · last_high LH · last_low LL

关键位
折点
形态
K 线
```

`--json` 返回稳定 envelope：

```json
{
  "command": "analyze",
  "ok": true,
  "data": { "...": "..." },
  "warnings": []
}
```

时间同时给 epoch 秒与 ISO UTC；空结果保持 `[]`；不输出 NaN。

## 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 成功（空结果也算成功） |
| 1 | 未预期异常 |
| 2 | 参数/时间/周期错误 |
| 3 | 数据不可用、区间为空 |
| 4 | 指标 warmup 不足 |

## 设计边界

- 只读：不写 `evidence/`、不追加台账、不改策略状态。
- 唯一允许的写操作是 `data fetch` 通过 `market.quotes.load_ohlcv_range` 补缓存。
- 在线补数据只走 `market.quotes`；CLI 不自己拼 Binance URL。
- `cli/render.py` 是纯函数；`cli/commands.py` 只做编排；统计规则在 `cli/triangle.py`。
- `plotext` 只在 `cli/plotext_chart.py` 内惰性导入；默认路径不依赖它。
- 终端图默认无色：`█` 上涨、`▒` 下跌、`│` 影线、`H/L` 折点、`~` 形态轨道、`─` 价位、`▲` as-of。

## 验证

```bash
uv run pytest
uv run pyright
uv run ruff check .
```
