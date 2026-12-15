# 09 · 回放、复盘与 CLI

这三个子系统都不是研究证据链的一部分：它们提供**观察、复核与终端操作**能力。

---

## 1. 逐根回放（L4.10）

### 1.1 设计

回放 = 市场视图 + 持仓视图。

```text
ReplaySession（市场视图）          ReplayTrader（持仓视图）
  第 i 根收盘时看到什么              推进到第 i 根后账户怎样
  ├─ 整段只 prepare_inputs 一次      ├─ BacktestStepper 薄壳
  ├─ 每帧 build_snapshot 过滤        ├─ 手动/策略两种模式
  └─ LRU 帧缓存                     └─ 单位名义 → U
```

[replay/session.py:39](../chart_pattern_recognition/replay/session.py#L39-L117)

- `length = len(df) - 1`：最后一根视为未收盘，不参与回放。
- 时间轴是 numpy 数组；`seek(timestamp)` 将时间映射成下标（切周期只能按时间对齐）。
- 帧计算与原位截断重算逐位一致，但快两个数量级；由 `tests/test_snapshot_replay.py` 守门。

[replay/trader.py:83](../chart_pattern_recognition/replay/trader.py#L83-L200)

```python
ReplayTrader(frame, instrument, *, mode, length, strategy=None, params=None, htf=None,
             unit_notional=1.0, cost=DEFAULT_COST)
trader.step(manual=())
trader.step_to(index)
trader.account()
```

- `MANUAL`：不接受策略；`ManualAction.notional` 本身就是 U。
- `STRATEGY`：必须提供策略；成交固定 1 单位名义，按 `unit_notional` 换算成 U。
- 只能前进；手动开平仓按当根收盘成交。
- 期初权益 0，不复利、不模拟保证金。

### 1.2 API

| 端点 | 说明 |
| --- | --- |
| `POST /api/replay/session` | 创建会话；行情与图表同一份缓存 |
| `POST /api/replay/step` | 给 `index` 前进到该根，否则前进一根 + 手动动作 |
| `DELETE /api/replay/session/{id}` | 结束会话 |

会话存内存（`ReplaySessionStore`），有容量上限与 TTL；服务重启即丢失。

### 1.3 前端

[replayPanel.ts](../web/src/replayPanel.ts)、[replay.ts](../web/src/replay.ts)、
[replayChart.ts](../web/src/replayChart.ts)、[replayApi.ts](../web/src/replayApi.ts)

- 会话控制：播放/暂停/变速/跳转。
- 手动买卖、改止损/止盈。
- 账户与持仓、已实现/未实现/权益。
- 图表锁定在回放帧，不随自动刷新移动。
- 播放器逻辑（计时器、速度、动作构造）在 `replay.ts`，可 Node 测试。

---

## 2. 复盘台（L4.9）

### 2.1 定位

把外部交易员（Binance 带单账户）的历史仓位变成可逐笔浏览、可标注的研究对象。
**不产生交易建议，不参与策略证据。**

### 2.2 数据

```text
.data/copy-trading/{dataset}/
├─ raw/position_history.json   # 仓位（必需；决定数据集是否存在）
├─ raw/order_history.json      # 成交流水（用于 fill coverage）
└─ raw/detail.json             # 昵称/简介/保证金/AUM/Sharpe/跟单数
```

[review/dataset.py](../chart_pattern_recognition/review/dataset.py)

- 只读原始文件；数据集 ID 只允许小写字母/数字/下划线/短横线（防路径穿越）。
- `ReviewTrade` 派生：方向、杠杆、开平时间/价格、数量、名义、盈亏、ROI、持仓小时、
  并发名义、规模分位、成交笔数/覆盖。
- 并发敞口按同 symbol 时间重叠计算。
- 成交覆盖：`FULL` / `PARTIAL` / `NONE`（Binance 成交流水没有 positionId，只能近似匹配）。

### 2.3 指标

[review/metrics.py](../chart_pattern_recognition/review/metrics.py)

```python
auto_interval(hold_hours) → 5m / 15m / 1h / 4h
window_for_trade(trade, interval, pre_bars=40, post_bars=20)
compute_metrics(trade, bars, interval, post_bars=20) → ReviewMetrics
```

| 指标 | 定义 |
| --- | --- |
| `mae_pct` | 持仓窗口内最大不利偏移（%） |
| `mfe_pct` | 持仓窗口内最大有利偏移（%） |
| `capture` | `price_pnl_pct / mfe_pct`，捕获率 |
| `mae_multiple` | `price_pnl_pct / \|mae_pct\|` |
| `entry_efficiency` | `mfe / (mfe − mae)` |
| `post_exit_drift_pct` | 出场后 20 根的价格漂移（按方向） |
| `metrics_source` | `COMPUTED` / `PARTIAL`（K 线不足 90%）/ `MISSING` |
| `warning` | 缺失原因 |

缺失一律 `None`，不用 0 伪造。

### 2.4 标注

[review/annotations.py](../chart_pattern_recognition/review/annotations.py)

- append-only JSONL：`.data/review/{dataset}/annotations.jsonl`。
- 最新一行生效；进程内锁保护并发写入。
- 字段：`trade_id/reviewed/skipped/process/note/updated_ms`。
- 状态：`PENDING/REVIEWED/SKIPPED`。

### 2.5 API 与 UI

| 端点 | 说明 |
| --- | --- |
| `GET /api/review/datasets` | 数据集列表与总览 |
| `GET /api/review/datasets/{id}/trades` | 交易队列 |
| `GET /api/review/datasets/{id}/trades/{trade_id}/metrics?interval=` | 单笔指标 |
| `POST /api/review/datasets/{id}/annotations` | 保存标注 |

[review.ts](../web/src/review.ts) 复用主图 `ChartView`，不新建第二张图：

- 左侧队列、中间主图、右侧详情。
- 行情走 `/api/chart`，指标/标注走 `/api/review`。
- 键盘快捷键只在复盘模式激活且焦点不在输入控件时接管。
- 可切换复盘周期；`reviewIntervals.ts` 提供候选周期。

---

## 3. CLI（L5.1）

### 3.1 入口

```bash
./CLI/cpr --help
uv run python -m chart_pattern_recognition.cli --help
uv run cpr --help          # uv sync 后
```

源码入口：[cli/app.py:240](../chart_pattern_recognition/cli/app.py#L240-L256)；
`CLI/cpr` 只是启动壳。

### 3.2 全局选项

| 选项 | 默认 | 说明 |
| --- | --- | --- |
| `--cache-dir` | `.data/klines` | K 线缓存目录 |
| `--offline` | false | 只读缓存，不触网 |
| `--market` | 按别名解析 | `spot` / `usdm`；裸 symbol 为现货 |
| `--tz` | `UTC` | 展示时区（内部仍 UTC） |
| `--json` | false | 输出稳定 JSON |
| `--width` / `--height` | 100 / 20 | 终端图尺寸 |
| `--engine` | `plain` | `plain` / `plotext` |
| `--color` | `auto` | `auto/always/never`，只影响 plotext |

### 3.3 命令

| 命令 | 参数 | 行为 |
| --- | --- | --- |
| `cpr data status` | `--symbol`、`--interval` | 只读盘点缓存覆盖/缺口/文件大小 |
| `cpr data fetch` | symbol interval + 区间 | 在线补齐指定区间（唯一允许写缓存） |
| `cpr data show` | symbol interval + 区间、`--limit` | 打印 OHLCV 明细 |
| `cpr analyze` | symbol interval + 区间、`--at`、`--pattern-limit`、`--no-chart` | as-of 快照 + 折点/形态 + 终端 K 线 |
| `cpr chart` | symbol interval + 区间、`--at`、`--no-volume` | 只输出终端 K 线 |
| `cpr patterns` | symbol interval + 区间、`--kind`、`--status`、`--limit` | 形态关键点与轨道 |
| `cpr episode` | symbol interval、`--at`（必需）、`--before`、`--after`、`--no-volume` | 以某根为 as-of 回放一段 |
| `cpr study triangle` | 多个 symbols、`--interval`、`--last/--start/--end`、`--rule`、`--target`、`--min-rr`、`--fill`、`--hold-bars` | 对称三角跌破统计 |
| `cpr trader run` | `--db`、`--poll` | 启动交易运行时 |

区间选项：

- `--last N`：最近 N 根已收盘；离线时以缓存最后一根为上限。
- `--start/--end`：闭区间；`--end` 只给日期时取到当天最后一根。
- `--at`：该根收盘时可知；分析只用 `<= as_of` 的数据。

`study triangle` 选项：

| 选项 | 取值 | 默认 |
| --- | --- | --- |
| `--rule` | `first_break` / `second_break` / `second_break_utad` | `second_break_utad` |
| `--target` | `structural` / `2r` | `structural` |
| `--fill` | `level` / `close` | `level` |
| `--min-rr` | float | 1.0 |
| `--hold-bars` | int | 288 |

### 3.4 输出

默认固定 section 顺序：

```text
ETHUSDT 5m · 2026-11-01 14:05 → 2026-11-03 07:00 UTC
bars 492 · market spot · source cache · as_of ...
last ... · trend 价下 · vol 中 · atr 0.17%
structure 下降 · last_high LH · last_low LL

关键位
折点
形态
K 线
```

`--json` 稳定 envelope：

```json
{"command": "analyze", "ok": true, "data": {}, "warnings": []}
```

时间同时给 epoch 秒与 ISO UTC；空结果 `[]`；不输出 NaN。

### 3.5 图表后端

| 后端 | 说明 |
| --- | --- |
| `plain`（默认） | 自绘等宽 K 线，`█/▒/│/H/L/~/─/▲`，无 ANSI，适合日志/AI |
| `plotext` | 可选依赖；彩色蜡烛图，超过 180 根自动用 ohlc 样式；缺失时回退 plain |

### 3.6 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 成功（空结果也算成功） |
| 1 | 未预期异常 |
| 2 | 参数/时间/周期错误 |
| 3 | 数据不可用、区间为空 |
| 4 | 指标 warmup 不足 |

### 3.7 边界

- 只读：不写 `evidence/`、不追加台账、不改策略状态。
- 唯一写操作：`data fetch` 通过 `server.quotes.load_ohlcv_range` 补缓存。
- 不自己拼 Binance URL；在线数据只走 `server/quotes`。
- `render.py` 是纯函数；`commands.py` 只做编排；统计规则在 `triangle.py`。
- `plotext` 惰性导入，默认路径不依赖它。

### 3.8 模块

| 模块 | 职责 |
| --- | --- |
| [cli/app.py](../chart_pattern_recognition/cli/app.py) | argparse、全局选项、退出码 |
| [cli/commands.py](../chart_pattern_recognition/cli/commands.py) | 子命令编排 |
| [cli/loader.py](../chart_pattern_recognition/cli/loader.py) | 缓存优先加载、只读盘点 |
| [cli/view.py](../chart_pattern_recognition/cli/view.py) | as-of 视图与稳定 JSON |
| [cli/render.py](../chart_pattern_recognition/cli/render.py) | CJK 对齐表格、终端 K 线、报告 |
| [cli/triangle.py](../chart_pattern_recognition/cli/triangle.py) | 对称三角统计 |
| [cli/timeparse.py](../chart_pattern_recognition/cli/timeparse.py) | UTC 解析、周期对齐、as-of 定位 |
| [cli/plotext_chart.py](../chart_pattern_recognition/cli/plotext_chart.py) | 可选彩色图后端 |
| [cli/errors.py](../chart_pattern_recognition/cli/errors.py) | `CliError` 与退出码 |

---

## 4. 三者的关系

| 能力 | 是否用策略引擎 | 是否写证据 | 数据来源 |
| --- | --- | --- | --- |
| 逐根回放 | 是（策略模式） | 否 | `.data/klines` |
| 复盘台 | 否 | 否 | `.data/copy-trading` + 行情 |
| CLI | 否（只读分析） | 否 | 缓存/在线行情 |

它们共同的纪律：**不污染研究证据**。

下一章：[前端终端](10-web-frontend.md)
