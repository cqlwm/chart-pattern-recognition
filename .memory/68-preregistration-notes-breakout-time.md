# 预注册：交易心得 C42 突破时间的胜率（UTC 小时桶）

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-BREAKOUT-TIME-001`
**统计族**：`notes-breakout-time`（预算 30，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C42（关联 C41、C46）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：24 个小时桶各为一个 spec，指纹如下（共同参数 + `hour_utc`）：

| 小时（UTC） | `spec_hash` | 小时（UTC） | `spec_hash` |
| --- | --- | --- | --- |
| 00 | `927f9c72c110db52` | 12 | `240e348d40908094` |
| 01 | `85adfc63ef1ac828` | 13 | `fb05de035178da82` |
| 02 | `aeaa16a325325d2a` | 14 | `3ab8e6040accb0ed` |
| 03 | `6f73379b65e51da2` | 15 | `91e9754ea761d4bb` |
| 04 | `03d13f97d64e7386` | 16 | `54bb49d2da45678e` |
| 05 | `b24363e566ce0a73` | 17 | `de0ce56adf1066fe` |
| 06 | `4613eab722642f6e` | 18 | `3f153bfcbfcfdbb4` |
| 07 | `bae3d6cb93c4e856` | 19 | `fe0aff9b95ece348` |
| 08 | `cd0807b5c7d4ea72` | 20 | `07fd2bbcddedaa27` |
| 09 | `3e916288e076df8a` | 21 | `9d39aa4ad4b727c6` |
| 10 | `e605f1fe4319e442` | 22 | `6f018591a84ea7a5` |
| 11 | `0a78dae632cabd2c` | 23 | `fde81e71c5fa244f` |

---

## 一、假设

原文：“分析每日概括 / 时间统计，包括极值时间和突破时间 / 统计突破时间的胜率”
（C41、C42）。

**H1**：把 5m AlphaTrend 的突破（`is_breakout`）按 **UTC 小时** 分桶后，至少有一个
小时桶的突破方向在固定前向窗口（1 小时）内、扣除 14bp 后的净期望 > 0，且经 24 桶
BH-FDR 校正后显著、跨品种稳健。

> “突破”的操作化：本预注册用项目已有 `alpha_trend_indicator` 的 `is_breakout`
> （趋势计数方向翻转根）。原文的“突破”也可能指价格突破日内高低点；那是另一个
> 未检验的替代假设，本预注册不覆盖，也不得在结果出来后替换定义。

## 二、冻结口径（不得再改）

### 2.1 数据与信号

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按信号根时间） |
| 指标 | `alpha_trend_indicator(df, atr_multiple=1.0, period=8)`，用缓存内全部历史计算后再裁剪窗口 |
| 信号 | `is_breakout == True`；方向 `d = sign(trend[signal_bar])` |
| 时间桶 | 信号根时间的 UTC 整点 `hour ∈ {0,…,23}` |

### 2.2 样本抽取（每桶独立）

- 每个 `(symbol, UTC 日期, UTC 小时)` 只取**该小时内第一根** `is_breakout` 信号；
  同一小时内后续信号忽略，避免重叠信号重复计数；
- 方向 = 该信号根 `trend` 的符号；
- 入场价 = 信号根收盘价；
- 出场价 = 入场根之后第 12 根 5m（1 小时）的收盘价；若剩余 K 线不足 12 根，该样本跳过；
- 净收益：`net = d * (exit / entry - 1) - 0.0014`（14bp 往返）；
- 样本单位：一个 `(symbol, 日期, 小时)` 的首次突破事件。

### 2.3 统计方法

| 项 | 取值 |
| --- | --- |
| 每个桶的主统计 | 池化 `mean_net`（名义本金百分比） |
| 分布 | n、均值、中位数、胜率（`net > 0`） |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取信号根时间；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(net) <= 0)` |
| 多重检验 | 24 个桶同族、预注册；BH-FDR `M = max(24, 台账 notes-breakout-time distinct spec 数)` |
| 最小样本 | 每桶 `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：信号时间 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每桶每品种的 n、`mean_net`、胜率 |
| 描述性 | 每桶事件数分布、全部桶的胜率范围；不参与判定 |

### 2.4 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean_net <= 0` | `REJECTED`（进 kill list） |
| `mean_net > 0` 且 `ci_low > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中 ≥ 2 个 `mean_net > 0` | `A` |
| `mean_net > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean_net`、`baseline_mean = 0`、`lift = mean_net`、`baseline_n = n`。
- 24 个桶按 BH-FDR 校正后再定 Tier；**即使某桶达到 A，也只算待验证线索**，
  不得在原始数据上调阈值/改窗口后再次宣称有效。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。

## 三、功效与局限声明

- 5m AlphaTrend 翻转频率高（约每品种每日 11 次），每桶每天每品种基本都有 1 个样本，
  每桶名义 n ≈ 2,700；但小时之间并不独立，跨日相关仍在，CI 以 30 日块重采样近似。
- 只取小时首信号，丢掉了同小时其余信号的信息；结论只针对“小时首突破”。
- 固定 1 小时前向窗口是一个冻结选择；若换 15 分钟或 4 小时，结论可能不同，属未检验
  替代假设，不得事后挑选最优窗口。
- 未计资金费；多空对称，成本按单笔扣除。
- 24 小时桶 × 4 品种的“找最好小时”本质上是扫描：必须看 `p_adj` 与 train/holdout，
  不得用单年的点估计下结论。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_breakout_time_report
```

输出 `.data/trade-review/NOTES_BREAKOUT_TIME.md/.json`、`evidence/notes_breakout_time.json`，
并追加 `evidence/trials.jsonl`（family `notes-breakout-time`，24 行）。

## 五、当前状态

- 2026-12-28：口径冻结，24 个指纹已计算；尚未查看任何小时桶统计。
