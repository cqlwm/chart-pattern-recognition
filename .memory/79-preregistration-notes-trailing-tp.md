# 预注册：交易心得 C23 多头趋势下做多——跟踪止盈 vs 固定止盈

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-TRAILING-TP-001`
**统计族**：`notes-trailing-tp`（预算 10，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C23（“多头趋势下，做多，需要跟踪止盈”）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：`f7c4875fe148e047`

---

## 一、假设

原文：“多头趋势下，做多，需要跟踪止盈”（同段 C22 语境：按市场状态决定固定止盈还是跟踪止盈）。

**H1**：在 4h 多头趋势（4h 收盘 > 4h EMA200）下，5m AlphaTrend 做多信号入场后，
**跟踪止盈**相对**固定 2R 止盈**能提高每笔净收益（`mean(net_trail − net_fixed) > 0`）。

## 二、冻结口径（不得再改）

### 2.1 数据与趋势状态

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 / 周期 | USDM；BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT；5m 执行 |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按信号根时间） |
| 5m 指标 | `alpha_trend_indicator(df, atr_multiple=1.0, period=8)`；ATR14 由 `atr.atr_series(high, low, close, 14)`（全量 5m 历史计算后裁剪） |
| 多头趋势 | 4h 缓存上 `ema_series(close, 200)`（SMA 种子）；信号根时刻 `t` 取**最近已收盘 4h K**（`time + 14400 <= t`），要求其 `close > ema200` |
| 信号事件 | 5m `is_breakout == True` 且 `trend > 0`，且处于多头趋势 |
| 配对方式 | 每个信号事件独立评估两条出场路径（不做单仓阻塞；交集样本按事件配对） |
| 样本要求 | `entry_idx + 288 < n`，否则该事件丢弃（保证 24h 时间屏障对两臂都完整） |
| 成本 | 14bp 往返/事件；按 `net = 毛利 - 0.0014` 计，两臂同口径 |

### 2.2 两臂出场（同入场 `close[e]`、同初始止损）

设 `A = ATR14[e]`，`entry = close[e]`，初始止损 `SL0 = entry - 1.0 * A`。

| 臂 | 目标 | 止损 / 跟踪 | 时间屏障 | 成交价 |
| --- | --- | --- | --- | --- |
| `fixed_2r` | `TP = entry + 2.0*A` | `SL = SL0`（固定） | 入场后第 288 根收盘 | 屏障价；同根双触发按止损 |
| `trailing_1atr` | 无固定目标 | 第 `j` 根（`j > e`）的止损位 = `max(SL0, max(high[e..j-1]) - 1.0*A)`（只用**前一根及之前**的高点，含入场根） | 第 288 根收盘 | 若 `low[j] <= stop_j` 按 `stop_j` 成交；否则到第 288 根收盘 |

- 两臂同一根入场价、同一初始风险 `1A`、同一 24h 上限；唯一差别是固定 2R 目标 vs 以
  `1A` 距离跟踪最高价；
- 同一根同时触及跟踪止损与（固定臂）目标 → 固定臂按止损；跟踪臂只有一个止损；
- 屏障/止损价成交为乐观假设（未模拟跳空穿透）；无资金费。

### 2.3 统计方法

| 项 | 取值 |
| --- | --- |
| 推断单位 | symbol × UTC 日（信号根所在日）：当日所有事件的 `diff = net_trail - net_fixed` 取均值 |
| 主统计 | 池化 `mean(diff_day)` |
| 辅助报告 | 两臂绝对均值 `mean(net_trail)`、`mean(net_fixed)`、出场分布（tp/sl/trail/time）、事件数 |
| 95% CI / p | 30 日历日块 bootstrap（时间戳取 UTC 日）；`n_boot = 2000`，`seed = 0`；单侧 p：`P(boot mean(diff) <= 0)` |
| 多重检验 | 主 spec 1 个；`M = max(1, 台账 notes-trailing-tp distinct spec 数)` |
| 最小样本 | `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：UTC 日 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每品种 n 日、`mean(diff)`、两臂均值 |

### 2.4 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(diff) <= 0` | `REJECTED`（进 kill list） |
| `mean(diff) > 0` 且 `ci_low(diff) > 0` 且 `p_adj < 0.05` 且 train/holdout 的 `mean(diff)` 均 > 0 且 4 品种中 ≥ 2 个 `mean(diff) > 0` | `A` |
| `mean(diff) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(diff_day)`、`baseline_mean = 0`、`lift = mean(diff_day)`、`baseline_n = n`。
- 两臂绝对净均值若为负，`diff > 0` 只说明“跟踪比固定少亏”，不是可交易策略。

## 三、局限

- “多头趋势”用 4h EMA200 操作化；用 1d、1h、或 4h AlphaTrend 趋势方向定义结果可能不同，未检验；
- 固定目标取 2R、跟踪距离取 1A 是冻结选择；其他组合（1R/3R、1.5A/2A）未检验；
- 跟踪止损的更新用前一根及之前高点（避免同根未来函数），故会晚一根反映新高；
- 事件独立、可能重叠；按 symbol-day 聚合后做 30 日块 bootstrap 仍近似；
- 仅多头、仅 5m、仅做多信号；未计资金费；样本期 2025–2026 不外推。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_trailing_tp_report
```

输出 `.data/trade-review/NOTES_TRAILING_TP.md/.json`、`evidence/notes_trailing_tp.json`，
并追加 `evidence/trials.jsonl`（family `notes-trailing-tp`，1 行）。

## 五、当前状态

- 2026-12-28：口径冻结，指纹已计算；尚未查看任何统计结果。
