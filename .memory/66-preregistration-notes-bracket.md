# 预注册：交易心得 C74 / C75 3% 止盈止损 + 24h 时间屏障

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-BRACKET-001`
**统计族**：`notes-bracket`（预算 20，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C74（3% 止盈、3% 止损）、C75（持仓不超过 24h）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | `spec_hash` |
| --- | --- |
| `bracket_3_3_24h` | `263b45816df7540d` |
| `bracket_3_3_no_timeout` | `a0eaac1dce413ca2` |
| `time_24h_only` | `43869b423b971de4` |

指纹为各自冻结 JSON 规范化后的 SHA-256 前 16 位；任一参数改动都会产生新指纹并计入新的 `M`。

---

## 一、假设

原文：

- C74：“3% 止盈、3% 止损”
- C75：“持仓时间不超过 24 小时、超过时，无论盈亏必须平仓”
- 上下文 C73：“参考 5 分钟级别 Alpha Trend 指标信号，分批入场…根据每日持仓方向加仓”

C74/C75 是**出场规则**，本身没有方向；必须挂在一个事先指定的入场载体上才能检验。
本次统一用原文上下文里的 **5m AlphaTrend 翻转（`is_breakout`）** 作为入场载体，
**不叠加每日偏向过滤**（每日偏向已被 `R-NOTES-DAILY-BIAS-001` 否决），也**不测 C73
的分批加仓**（限定单仓，见 2.3）。三个臂分别检验：

1. `bracket_3_3_24h`：3% 止盈 + 3% 止损 + 24h 时间平仓（C74+C75）。
2. `bracket_3_3_no_timeout`：只有 3%/3% 括号，无时间平仓（C74 单独）。
3. `time_24h_only`：无括号，只做 24h 时间平仓（C75 单独）。

**H1**：在 5m AlphaTrend 翻转入场后，上述任一规则扣除 14bp 往返成本后的每笔净期望 > 0。

> 若 3% 括号在 24h 内很少被触发（3% 对 5m 波动是宽屏障），`bracket_3_3_24h` 会退化为
> `time_24h_only`；报告必须给出出场原因分布，避免把“时间平仓”误读成“止盈止损有效”。

## 二、冻结口径（不得再改）

### 2.1 数据

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按信号根时间） |
| 数据 | `.data/klines/usdm/{symbol}_5m.parquet`，2026-12-28 快照；用缓存内全部 5m 历史算指标后再裁剪窗口 |
| 成本 | 单边手续费 5bp + 单边滑点 2bp，往返 14bp（0.0014），每笔扣一次 |
| 资金费 | 不计入；最长持有 24h（未计资金费对结果略偏乐观，属保守否证方向） |
| 仓位 | 每笔 1 单位名义本金，不加杠杆；每个品种同时最多 1 仓（`single_position`） |

### 2.2 入场（三个臂完全相同）

- 指标：`alpha_trend_indicator(df, atr_multiple=1.0, period=8)`，使用项目已有实现；
- 信号：`is_breakout == True` 的那根 5m K；
- 方向：`sign(trend[signal_bar])`（突破根 `trend` 重置为 ±1）；
- 入场价：信号根**收盘价**；
- 单仓：持仓期间出现的新信号一律忽略，不补仓、不加仓、不反手；
- 信号当根不计出场（出场判定从入场后的下一根开始）。

### 2.3 出场

| 臂 | 3% 止盈 | 3% 止损 | 24h 时间平仓 |
| --- | --- | --- | --- |
| `bracket_3_3_24h` | 是 | 是 | 是（288 根） |
| `bracket_3_3_no_timeout` | 是 | 是 | 否 |
| `time_24h_only` | 否 | 否 | 是（288 根） |

**括号定义**：

```
多头：tp = entry * 1.03，sl = entry * 0.97
空头：tp = entry * 0.97，sl = entry * 1.03
```

- 从入场后第 1 根起逐根判定，按 `high/low` 触碰屏障成交；
- **同一根同时触及止盈与止损 → 按止损成交**（无分笔数据，取保守假设）；
- 成交价按屏障价（乐观假设；滑点已含在 14bp 内）；
- 时间平仓：在入场后第 288 根（24 小时整）收盘价平仓；
- 若数据末端仍未平仓（无括号臂可能出现）：该笔记 `UNRESOLVED`，**排除出统计**，
  并报告未平仓笔数；
- 时间平仓与括号同根触发时：先判括号（同根止损优先），未触括号再按时间平仓收盘价出场。

### 2.4 统计方法

| 项 | 取值 |
| --- | --- |
| 样本单位 | 一笔已平仓交易；池化四品种（同品种内不重叠，跨品种可重叠） |
| 主统计 | 每笔净收益均值 `mean_net`（以名义本金百分比计） |
| 分布 | n、均值、中位数、胜率（`net > 0`） |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取入场根时间；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(net) <= 0)` |
| 多重检验 | 3 个臂同族；BH-FDR 的 `M` 取台账 `notes-bracket` distinct `spec_hash` 数（初始 3） |
| 最小样本 | 每臂 `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：入场时间 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每品种的 n、`mean_net`、胜率 |
| 出场分布 | `tp / sl / time / unresolved` 计数与占比，逐臂逐品种报告 |

### 2.5 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean_net <= 0` | `REJECTED`（进 kill list） |
| `mean_net > 0` 且 `ci_low > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中 ≥ 2 个 `mean_net > 0` | `A` |
| `mean_net > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean_net`、`baseline_mean = 0`、`lift = mean_net`、`baseline_n = n`。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。

## 三、功效与局限声明

- 3% 对 5m 尺度是宽屏障：BTC 5m 单根 ATR 通常 0.05%–0.15%，24 小时内累计波动常不足以
  触及 ±3%，预计大部分交易由时间平仓；报告会用出场分布直接量化。
- 括号内只用 5m `high/low` 判先后；同根双触发按止损，无法区分真实先后。
- 屏障价成交是乐观假设；跳空/插针会以更差价格成交，用滑点近似。
- 单一仓位、忽略持仓期间信号，是对 C73“分批加仓”的简化，不代表原系统完整表现；
  本预注册不测加仓路径。
- 未计资金费；24h 持仓的永续资金费在多数时段由多头支付，对多头略偏乐观。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_bracket_report
```

输出 `.data/trade-review/NOTES_BRACKET.md/.json`、`evidence/notes_bracket.json`，
并追加 `evidence/trials.jsonl`（family `notes-bracket`）。

## 五、当前状态

- 2026-12-28：口径冻结，指纹已计算；尚未查看任何交易统计。
