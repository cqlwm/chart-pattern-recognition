# 预注册：交易心得 C73 5m AlphaTrend 分批入场

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-PYRAMID-001`
**统计族**：`notes-pyramid`（预算 10，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C73（5m AlphaTrend 信号分批入场，多空信号都视为加仓）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：`2619bd67868d7b5e`

---

## 一、假设

原文：“参考 5 分钟级别 Alpha Trend 指标信号，分批入场，无论 Alpha Trend 提示做多、或做空都视为
加仓信号，都根据每日持仓方向加仓，形成分批入场。”

**H1**：在总名义敞口同为 1 单位、同为 24 小时持有的条件下，“首信号建 1/3 仓 + 后续两个 5m
AlphaTrend 信号各加 1/3 仓”（分批）的每笔净收益，高于“首信号一次性打满 1 单位”（single）。

> 每日偏向（C01/C65/C66）已被 `R-NOTES-DAILY-BIAS-001` 否决，本预注册**不叠加每日偏向**；
> 方向固定取**首个信号的方向**，后续加仓信号的方向被忽略（“都根据每日持仓方向加仓”）。

## 二、冻结口径（不得再改）

### 2.1 数据与信号

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 / 周期 | USDM；BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT；5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按首信号根时间） |
| 指标 | `alpha_trend_indicator(df, atr_multiple=1.0, period=8)`，全量历史计算后裁剪窗口 |
| 信号 | `is_breakout == True` 的 5m K；首信号方向 `d = sign(trend)` |
| 成本 | 每笔成交（每个已成交 tranche）往返 14bp（0.0014）；资金费不计 |

### 2.2 战役（campaign）定义

对每个品种从左到右扫描：

- 当空仓且第 `i` 根 `is_breakout == True` 且 `trend[i] != 0` → 开一个 campaign：
  - 方向 `d = sign(trend[i])`；
  - 固定持有 288 根（24h），在 `close[i+288]` 全部平仓；
  - 必须 `i + 288 < n`，否则该 campaign **跳过**（不计入、不占用后续窗口），扫描继续；
  - campaign 结束于 `i+288`，下一次允许开新 campaign 的扫描从 `i+289` 开始（**不重叠**）。
- **加仓信号**：在 `(i, i+288)` 区间内（不含首根、不含出场根）的每一根 `is_breakout == True`
  的 K（方向忽略，多空都算加仓信号）；
- 取其中**最早两根**作为 tranche 2、tranche 3 的入场根。

### 2.3 两个臂（同 campaign 配对）

| 臂 | 首根 | tranche 2 | tranche 3 | 权重 |
| --- | --- | --- | --- | --- |
| `single` | `close[i]` 买 1 单位 | — | — | 1 |
| `split` | `close[i]` 买 1/3 | 第 1 个加仓信号根收盘买 1/3 | 第 2 个加仓信号根收盘买 1/3 | 各 1/3 |

- 每个 tranche 的净收益：`net_j = d * (close[i+288] / close[e_j] - 1) - 0.0014`；
- `split` 的战役收益：`(1/3) * Σ_filled net_j`，未成交的 tranche 按现金 0 收益计
  （即权重保留、不追买）；
- `single` 的战役收益：`net_0`；
- 配对差：`diff_campaign = split_return - single_return`。

### 2.4 统计方法

| 项 | 取值 |
| --- | --- |
| 推断单位 | symbol × UTC 日（首信号所在 UTC 日）：当日所有 campaign 的 `diff`、`single`、`split` 取均值 |
| 主统计 | 池化 `mean(diff_day)` |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取 UTC 日 00:00；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(diff_day) <= 0)` |
| 多重检验 | 主 spec 1 个；`M = max(1, 台账 notes-pyramid distinct spec 数)` |
| 最小样本 | `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：UTC 日 `< 2026-05-01`；holdout：`>= 2026-05-01`；各报 `mean(diff_day)` |
| 分品种 | 每品种 n 日、`mean(single)`、`mean(split)`、`mean(diff)` |
| 辅助描述 | tranche 成交分布（仅 1/2/3 个 tranche 成交的 campaign 占比）、工期数、两臂绝对均值 |

### 2.5 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(diff) <= 0` | `REJECTED`（进 kill list） |
| `mean(diff) > 0` 且 `ci_low(diff) > 0` 且 `p_adj < 0.05` 且 train/holdout 的 `mean(diff)` 均 > 0 且 4 品种中 ≥ 2 个 `mean(diff) > 0` | `A` |
| `mean(diff) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(diff_day)`、`baseline_mean = 0`、`lift = mean(diff_day)`、`baseline_n = n`。
- **相对优势不等于可交易**：必须同时报两臂绝对均值；若两臂都负，`diff > 0` 只能说明“分批少亏”。

## 三、局限

- 每个信号方向忽略、按首信号方向加仓，是对原文“每日持仓方向加仓”的操作化；
- 仅 3 等分 tranche、最多加 2 次、24h 固定持有；原文的仓位比例、加仓次数、持有期未给，属未检验替代假设；
- 单仓、campaign 不重叠，忽略持仓期间的其它 campaign 机会；
- 未计资金费；每次加仓成本按 14bp 独立扣减；若价格在信号间大幅跳变，收盘价成交假设偏乐观；
- 样本期 2025–2026 整体下行，做多/做空混合，结果不外推到其他时段。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_pyramid_report
```

输出 `.data/trade-review/NOTES_PYRAMID.md/.json`、`evidence/notes_pyramid.json`，
并追加 `evidence/trials.jsonl`（family `notes-pyramid`，1 行）。

## 五、当前状态

- 2026-12-28：口径冻结，指纹已计算；尚未查看任何统计结果。
