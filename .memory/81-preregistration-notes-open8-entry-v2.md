# 预注册（v2）：C76 8 点入场逻辑——1 小时反转窗口放宽为最近 12 根 1h

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-OPEN8-002`
**统计族**：`notes-open8-entry`（v1 已用 2，v2 后 M=4）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C76
**规则指纹（v2）**：

| 臂 | 时区解释 | `spec_hash` |
| --- | --- | --- |
| `open8_shanghai_v2` | 08:00 Asia/Shanghai = 00:00 UTC | `208babacf9870557` |
| `open8_utc_v2` | 08:00 UTC | `a7da2f1dd86a5645` |

## 一、为什么有 v2

v1（`.memory/80-preregistration-notes-open8-entry.md`）把“1 小时反转（即将出现多头信号）”
操作化为“8 点时刻最近一根已收盘 1h K **恰好**是看多突破根（`is_breakout & trend>0`）”。
实跑事件数：`open8_shanghai` n=3、`open8_utc` n=7，均 <30 → 按预注册为 `INSUFFICIENT`。
原因：1h AlphaTrend 看多突破只占 1h 根的约 1%，固定整点恰好命中该根的概率太低。

v1 结果（INSUFFICIENT）保留在案并计入 M；v2 把“1 小时反转”放宽为：
**在 8 点时刻，最近 12 根已收盘 1h K 中至少出现过 1 次看多突破根，且当前 1h trend > 0**
（即“近 12 小时内 1h 刚出现过看多反转信号，且 1h 目前处于多头”）。其余口径完全不变。

## 二、H3 与冻结口径

**H3**：在指定 8 点（两个时区分别检验），若最近已收盘 4h K 的 `trend > 0`、
最近已收盘 1h K 的 `trend > 0`、且最近 12 根已收盘 1h K 中至少一根为看多突破根
（`is_breakout == True` 且 `trend > 0`），则在该 5m 根开盘做多、持有 288 根（24h）收盘平仓，
扣除 14bp 后的净期望 > 0。

| 项 | 取值 |
| --- | --- |
| 数据 / 品种 / 周期 | USDM；BTC/ETH/SOL/DOGE；5m 执行，1h/4h 指标用全量缓存 |
| 窗口 | 2025-02-01 → 2026-12-18 UTC |
| 4h 状态 | 最近已收盘 4h K（`time+14400 <= t`）`alpha_trend_indicator(period=8, atr_multiple=1.0)` 的 `trend > 0` |
| 1h 状态 | 最近已收盘 1h K `trend > 0`，且窗口 `[i1-11, i1]` 内存在看多突破根 |
| 入场 | 08:00（Asia/Shanghai = 00:00 UTC）或 08:00 UTC 的 5m K 开盘价 |
| 出场 | 入场根后第 288 根收盘；不足 288 根跳过该日 |
| 成本 | 14bp 往返；资金费不计；只做多 |
| 样本 / 统计 | 同 v1：每 `(symbol, UTC 日)` 一笔；池化；30 日块 bootstrap；BH-FDR 在族内 `M=4`（v1 2 + v2 2）；train/holdout 2026-05-01 |
| Tier | 同 v1：n<30 INSUFFICIENT；mean≤0 REJECTED；A/B 同前；≤0 或未达 → C |

## 三、局限

- 12 根窗口是冻结的新选择，其他窗口（3/6/24 根）未检验；“即将出现”的语义仍是近似；
- v2 是在看到 v1 事件数不足之后提出的放宽；v1 与 v2 都入台账（M=4），不得只报 v2；
- 4h 用 AlphaTrend trend 符号而非 EMA200；两时区臂高度重叠；未计资金费；零散事件可能聚簇。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_open8_report
```

同一报告输出 v1 2 臂 + v2 2 臂；台账 `notes-open8-entry` 4 行。

## 五、当前状态

- 2026-12-28：v2 口径冻结、指纹已计算；尚未查看 v2 统计结果。
