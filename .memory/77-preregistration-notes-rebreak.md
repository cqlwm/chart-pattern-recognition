# 预注册：交易心得 C37 趋势段内 AlphaValue 回调/再突破次数

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-REBREAK-001`
**统计族**：`notes-rebreak`（预算 15，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C37（“当价格突破 AlphaValue 时，观察在该趋势段中价格回调的次数（即价格突破 AlphaValue 的次数），一般大于等于 2 次为最佳，尤其是两次突破的时间间隔非常短”）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | `spec_hash` |
| --- | --- |
| `rebreak2_minus_rebreak1` | `73669fdc6a78e515` |
| `rebreak2_fast_minus_slow` | `ef760f050269bf91` |

---

## 一、假设

原文将“趋势段中价格回调次数”直接等同于“价格突破 AlphaValue 的次数”，并称
“大于等于 2 次为最佳，尤其是两次突破的时间间隔非常短”。

**H1**：在同一趋势段内，等到**第 2 次再突破**才入场，净收益高于在**第 1 次再突破**入场
（`mean(net₂ − net₁) > 0`）。

**H2**：在第 2 次再突破入场的事件中，第 1→第 2 次再突破间隔 ≤ 6 根（30 分钟）的组，
净收益高于间隔 > 6 根的组（同日配对 `mean(fast − slow) > 0`）。

> 原文没有给“回调/突破 AlphaValue”的数学定义；本预注册采用最直接的机械定义（2.2）。
> 其他读法（如用 low/high 而非 close 穿越、或把整段中所有 touch 都算）未检验。

## 二、冻结口径（不得再改）

### 2.1 数据与信号

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 / 周期 | USDM；BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT；5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按事件根时间） |
| 指标 | `alpha_trend_indicator(df, atr_multiple=1.0, period=8)`，全量历史计算后裁剪窗口 |
| 成本 | 14bp 往返/笔；资金费不计 |

### 2.2 趋势段与“再突破”（re-cross）

- **趋势段**：`sign(trend[i])` 连续相同的极大区间（`trend` 为 AlphaTrend 的累积计数）；
  段起点是方向翻转的 `is_breakout` 根，段终点是下一根反向翻转前一根；
  方向 `d = sign(trend)`；`trend == 0` 的 warmup 根不属于任何段。
- **再突破（第 k 次突破 AlphaValue）**：在段内严格晚于段起点的根 `t`，
  - 多头段：`close[t] > alpha[t]` 且 `close[t-1] <= alpha[t-1]`；
  - 空头段：`close[t] < alpha[t]` 且 `close[t-1] >= alpha[t-1]`；
  - 要求 `alpha[t]` 与 `alpha[t-1]` 均非 NaN；从段起点后从左到右编号 `t1 < t2 < …`。

### 2.3 事件交易

- 事件 = 段内第 k 次再突破根 `e`（k=1 或 2）；方向 = 段方向 `d`；入场价 = `close[e]`；
- 出场：从 `e+1` 起找第一根 `sign(trend[j]) != d` 的根，在 `close[j]` 平仓；
  若无反向翻转，则持有到 `e+288`（24h 上限）收盘；
  若到数据末端仍无翻转且不足 288 根 → 该事件 `UNRESOLVED`，排除并计数；
- `net_k = d * (exit / close[e] - 1) - 0.0014`。

### 2.4 两个对比臂

**臂 1 `rebreak2_minus_rebreak1`（H1，同段配对）**：

- 取同时存在第 1、2 次再突破且两笔交易均可解析（非 UNRESOLVED）的趋势段；
- `diff_segment = net_2 - net_1`（同一段、同方向、同出场规则，仅入场时点不同）；
- 聚合：symbol × UTC 日 → 当日所有段的 `diff_segment` 取均值 `diff_day`；
- 主检验：`mean(diff_day) > 0`。

**臂 2 `rebreak2_fast_minus_slow`（H2，同日配对）**：

- 取第 2 次再突破事件可解析的趋势段；间隔 `gap = t2 - t1`（根数）；
  `fast: gap <= 6`，`slow: gap > 6`；
- 按 symbol × UTC 日分组：**只保留当日同时存在至少 1 个 fast 事件和至少 1 个 slow 事件**的
  symbol-day；`diff_day = mean(net_2 | fast) - mean(net_2 | slow)`；
- 主检验：`mean(diff_day) > 0`。

### 2.5 统计方法

| 项 | 取值 |
| --- | --- |
| 主统计 | 各自臂的池化 `mean(diff_day)` |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取 UTC 日 00:00；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(diff_day) <= 0)` |
| 多重检验 | 2 个臂同族；BH-FDR `M = max(2, 台账 notes-rebreak distinct spec 数)` |
| 最小样本 | `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：UTC 日 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 辅助报告 | 各臂事件数、`mean(net_1)`、`mean(net_2)`、`mean(net_fast)`、`mean(net_slow)`、间隔分布、正品种数 |

### 2.6 Tier 判定（事先写死，对两个对比臂分别判定）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(diff) <= 0` | `REJECTED`（进 kill list） |
| `mean(diff) > 0` 且 `ci_low(diff) > 0` 且 `p_adj < 0.05` 且 train/holdout 的 `mean(diff)` 均 > 0 且 4 品种中 ≥ 2 个 `mean(diff) > 0` | `A` |
| `mean(diff) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(diff_day)`、`baseline_mean = 0`、`lift = mean(diff_day)`、`baseline_n = n`。
- **相对优势不等于可交易**：两臂事件绝对净收益若为负，对比显著也不能声称可交易；
  报告必须给出 `net_1/net_2`（或 fast/slow）的绝对均值与 CI。

## 三、局限

- 原文的“回调次数”未定义；本预注册用 close 的 AlphaValue 穿越计数，替代定义未检验；
- 趋势段以 `sign(trend)` 划分；5m 段通常较短，“开仓后到反向翻转”可能只有几根 K，
  入场时点差异会被放大或吞没；
- 事件独立评估、可能重叠；按 symbol-day 聚合后 30 日块 bootstrap 仍可能低估相关性；
- 臂 2 只保留**同日同时有 fast 与 slow** 的 symbol-day，样本量与代表性受限于此；
- 6 根（30 分钟）为“间隔非常短”的冻结阈值；其他阈值（3/12/24 根）属未检验替代假设；
- 未计资金费；无单仓约束（C37 是条件规则而不是完整策略）。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_rebreak_report
```

输出 `.data/trade-review/NOTES_REBREAK.md/.json`、`evidence/notes_rebreak.json`，
并追加 `evidence/trials.jsonl`（family `notes-rebreak`，2 行）。

## 五、当前状态

- 2026-12-28：口径冻结，2 个指纹已计算；尚未查看任何统计结果。
