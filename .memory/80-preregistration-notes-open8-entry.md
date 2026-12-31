# 预注册：交易心得 C76 8 点入场逻辑（TEST）

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-OPEN8-001`
**统计族**：`notes-open8-entry`（预算 10，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C76（“8 点入场逻辑（TEST）：在顺势（即顺应日内偏向）的情况下，例如 4 小时看多、1 小时反转（即将出现多头信号）这种情况可以买入看涨”）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | 时区解释 | `spec_hash` |
| --- | --- | --- |
| `open8_shanghai` | 08:00 Asia/Shanghai = 00:00 UTC | `32c7284ec4f93e4b` |
| `open8_utc` | 08:00 UTC | `21fe93ee1960e0c7` |

---

## 一、假设与原文解读

原文（作者自标 TEST）：“8 点入场逻辑（TEST）：在顺势（即，顺应日内偏向）的情况下例如
4 小时看多、1 小时反转（即将出现多头信号）这种情况可以买入看涨”。

- 原文没有说“8 点”是哪个时区。中文语境下可能是北京时间（Asia/Shanghai 08:00 = 00:00 UTC），
  也可能指 UTC 08:00；本预注册**两个时区都测**（两个独立臂、BH 校正），不猜。
- “4 小时看多”：用 4h AlphaTrend `trend > 0`（最近已收盘 4h K）表示。
- “1 小时反转（即将出现多头信号）”：用**最近已收盘 1h K 恰好是看多突破根**
  （`is_breakout == True` 且 `trend > 0`）表示“反转信号刚出现”。
- “买入看涨”：只做多。

**H1**：在每个 UTC 日的指定 8 点（两个时区分别检验），当上述 4h/1h 条件同时满足时，
在该 5m 根**开盘价**做多、持有 288 根（24h）后收盘平仓，扣除 14bp 后的净期望 > 0。

## 二、冻结口径（不得再改）

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 / 周期 | USDM；BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT；5m 执行 |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按入场时间） |
| 4h 状态 | 4h 缓存计算 `alpha_trend_indicator(atr_multiple=1.0, period=8)`；入场时刻 `t` 取 `time + 14400 <= t` 的最近一根，要求 `trend > 0` |
| 1h 状态 | 1h 缓存计算 `alpha_trend_indicator(atr_multiple=1.0, period=8)`；取 `time + 3600 <= t` 的最近一根，要求 `is_breakout == True` 且 `trend > 0` |
| 入场时刻 | `open8_shanghai`：每个 UTC 日的 00:00 UTC（= 08:00 Asia/Shanghai）；`open8_utc`：每个 UTC 日的 08:00 UTC |
| 入场价 | 该时刻 5m K 的 `open`（必须存在该 5m K） |
| 出场 | 入场根之后第 288 根（24h）收盘价；若不足 288 根则跳过该日 |
| 成本 | 14bp 往返；资金费不计 |
| 方向 | 只做多 |

### 统计方法

| 项 | 取值 |
| --- | --- |
| 样本单位 | 一个 `(symbol, UTC 日)` 的入场交易；池化四品种 |
| 主统计 | `mean(net)` |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取入场根时间；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(net) <= 0)` |
| 多重检验 | 2 个时区臂同族；BH-FDR `M = max(2, 台账 notes-open8-entry distinct spec 数)` |
| 最小样本 | 每臂 `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：入场时间 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每品种 n、`mean(net)`、胜率 |
| 描述性基线 | 窗口内所有 5m 根做多持有 288 根同成本的无条件均值（只作参照，不参与 Tier） |

### Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(net) <= 0` | `REJECTED`（进 kill list） |
| `mean(net) > 0` 且 `ci_low > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中 ≥ 2 个 `mean(net) > 0` | `A` |
| `mean(net) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(net)`、`baseline_mean = 0`、`lift = mean(net)`、`baseline_n = n`。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。

## 三、局限

- 时区歧义用两臂覆盖，但两臂高度重叠（00:00 vs 08:00 UTC 同一日）；BH M=2 已校正；
- “即将出现多头信号”按“最近已收盘 1h 根刚出现看多突破”操作化；要求 1h 反转发生在
  最近 1 根内，条件较严，事件数可能少；其他读法（最近 k 根、1h trend 由负转正未突破等）未检验；
- 只做多、固定 24h 持有、无止损；顺势的“日内偏向”未叠加（C01 每日偏向已被否决，本测试用
  4h+1h 条件替代原文“例如”所给的具体化）；
- 4h/1h 指标用全量缓存计算；1h 缓存 SOL/DOGE 自 2025-01 起、BTC 自 2024-08 起，窗口起点
  2025-02-01 前各自已有足够 warmup；
- 未计资金费；零散事件可能集中在趋势段，样本相关；30 日块 bootstrap 近似。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_open8_report
```

输出 `.data/trade-review/NOTES_OPEN8.md/.json`、`evidence/notes_open8.json`，
并追加 `evidence/trials.jsonl`（family `notes-open8-entry`，2 行）。

## 五、当前状态

- 2026-12-28：口径冻结，2 个指纹已计算；尚未查看任何统计结果。
