# 预注册：交易心得 C41 每日极值时间与突破时间统计（描述性）

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-TIME-STATS-001`
**统计族**：`notes-time-stats`（预算 10，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C41（“时间统计，包括极值时间和突破时间”）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 事件类型 | `spec_hash` |
| --- | --- |
| `high_time` | `aee3f039b020693f` |
| `low_time` | `9fe8638feedd2777` |
| `up_break_time` | `ad7cf5542ea6e722` |
| `down_break_time` | `b02ee199b71ecd98` |

---

## 一、假设

原文在“分析每日概括”下要求“时间统计，包括极值时间和突破时间”。C42 已检验“突破时间的
胜率”（无小时桶通过）。C41 本身是**描述性**主张：日内极值时间与突破时间**是否存在
集中规律**（若在 UTC 24 小时上近似均匀，则“记录时间统计”没有可利用的结构）。

**H1**：以下四类事件在 UTC 小时上的分布显著偏离均匀，且在该小时上的集中度
（top-hour 占比 ≥ 1/24 的 1.5 倍）在 train/holdout 两段稳定：

1. `high_time`：当日最高价出现所在的 UTC 小时；
2. `low_time`：当日最低价出现所在的 UTC 小时；
3. `up_break_time`：当日首次上破前一日日线高点的 5m 根所在 UTC 小时；
4. `down_break_time`：当日首次下破前一日日线低点的 5m 根所在 UTC 小时。

> 本预注册只做描述性统计，**不做交易规则、不给 A/B**；结论只可能是 `C`（集中规律存在，
> 仅描述）或 `REJECTED`（与均匀无显著差异 / 不满足稳定性）。

## 二、冻结口径（不得再改）

### 2.1 数据

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 / 周期 | USDM；BTC/ETH/SOL/DOGE；5m（事件时间）；1d（前一日高低点） |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按 UTC 日） |
| 完整日 | 当日 288 根 5m 全部存在才纳入该日；不完整日整天跳过（不做补插） |
| 前一日日线 | 取 `.data/klines/usdm/{symbol}_1d.parquet` 中日期为 `D-86400` 的 bar 的 high/low；缺失则该日跳过 break 类事件（high/low_time 仍可计算） |

### 2.2 事件定义

- `high_time`：当日内 `high` 最大的 5m 根的 UTC 小时（并列取最早一根）；
- `low_time`：当日内 `low` 最小的 5m 根的 UTC 小时（并列取最早一根）；
- `up_break_time`：当日从 00:00 起第一根 `high > prev_day_high` 的 5m 根的 UTC 小时；无则无事件；
- `down_break_time`：当日从 00:00 起第一根 `low < prev_day_low` 的 5m 根的 UTC 小时；无则无事件；
- 小时桶：`hour = floor(timestamp / 3600) % 24`，共 24 桶；
- 同一根同时上破与下破时分别计入两种事件。

### 2.3 统计与判定

对四类事件分别（池化四品种）：

| 项 | 规则 |
| --- | --- |
| 样本量 | 事件数 `n >= 30`，否则 `INSUFFICIENT` |
| 分布检验 | Pearson χ² = Σ_h (c_h − n/24)² / (n/24)；零假设 = 均匀 multinomial(n, 1/24) |
| p 值 | Monte Carlo：固定 `seed=0` 抽 2000 次 multinomial，`p = (1 + #{χ²_sim >= χ²_obs}) / 2001` |
| 多重检验 | 4 类事件同族；BH-FDR `M = max(4, 台账 notes-time-stats distinct spec 数)` |
| 效应量 | top hour 占比 `s1 = max_h c_h / n`；相对均匀倍数 `ratio = s1 * 24`；Wilson 95% CI（top hour）；top-3 小时集合与 top-3 总占比 |
| 稳定性 | 按 UTC 日切分 `train < 2026-05-01`、`holdout >= 2026-05-01`；各自 top-3 小时集合，交集大小 ≥ 2 |
| 结论 | `C`：`p_adj < 0.05` 且 `ratio >= 1.5` 且交集 ≥ 2；否则 `REJECTED`。**永不判 A/B** |

### 2.4 证据行映射

- `mean = s1`、`baseline_mean = 1/24`、`lift = s1 − 1/24`、`ci_low/ci_high` = top hour
  占比的 Wilson 95% CI、`median = top-3 小时总占比`、`win_rate = s1`、`p_value = MC p`、
  `p_adj = BH p`、`n = 事件数`；extras 给出 top 小时、ratio、train/holdout top-3、交集数。

## 三、局限

- 仅测量“时间集中”，不构成可交易证据；集中 ≠ 可盈利（C42 已显示 24 个突破小时桶
  全部净期望为负）；
- 池化四品种可能被单一高波动品种主导，分品种仅作描述；
- UTC 小时桶固定；其他时区（如北京时间）会把桶平移，但集中形状不变；
- 完整日过滤会丢掉少量缺 bar 的日（BTC 5m 缓存有 2 处缺口）；
- 未检验“极值时间/突破时间”的其他定义（如首次突破当日开盘区间、波峰波谷次序等）。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_time_stats_report
```

输出 `.data/trade-review/NOTES_TIME_STATS.md/.json`、`evidence/notes_time_stats.json`，
并追加 `evidence/trials.jsonl`（family `notes-time-stats`，4 行）。

## 五、当前状态

- 2026-12-28：口径冻结，4 个指纹已计算；尚未查看任何统计结果。
