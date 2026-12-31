# 预注册：交易心得 C17 / C18 小高点突破后的“站稳 / 未站稳”回调入场

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-MINOR-HIGH-HOLD-001`
**统计族**：`notes-minor-high-hold`（预算 15，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C17、C18
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | `spec_hash` |
| --- | --- |
| `c17_failed_breakout_short` | `d615bf195e3a9ce2` |
| `c18_held_breakout_long` | `625214fd7df63c11` |

---

## 一、假设与原文

原文：“突破一个小高点之后 / 未站稳，回调做空 / 站稳，回调做多”。

**H1（C17）**：5m 级别突破一个已确认的小高点后，**未站稳**（5 根内收盘跌回该高点下方），
随后首次反弹触及该高点但收盘未站上 → 按收盘价做空，净期望 > 0。
**H2（C18）**：突破小高点后**站稳**（随后 5 根收盘全部保持在该高点上方），随后首次回调
触及该高点但收盘未跌破 → 按收盘价做多，净期望 > 0。

> 原文未给“小高点”“站稳”“回调”的任何参数；以下定义是冻结操作化。其他读法
> （如用影线突破、站稳 N≠5 根、限价在 H 成交、站稳后回踩不要求收盘保持在位）
> 属未检验替代假设，不得看结果后替换。

## 二、冻结口径（不得再改）

### 2.1 数据与时间

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 / 周期 | USDM；BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT；5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按入场根时间） |
| 数据 | `.data/klines/usdm/{symbol}_5m.parquet`；`alpha_trend_indicator(atr_multiple=1.0, period=8)` 只用于**出场**的 `trend` 符号 |
| 成本 | 单边手续费 5bp + 单边滑点 2bp，往返 14bp（0.0014）/笔；资金费不计 |

### 2.2 小高点（pivot high）与突破

- **小高点**：bar `p` 满足（`p >= 3` 且 `p+3 < n`）
  `high[p] > max(high[p-3..p-1])` 且 `high[p] >= max(high[p+1..p+3])`；
  左侧严格大于、右侧大于等于，避免相邻等高重复计数；
- **确认时刻**：`c = p+3`（第 `p+3` 根收盘时才可用），水平 `H = high[p]`；
- **突破**：从 `b = c+1` 起、最多 `c+60` 根内，首次出现 `close[b] > H` 的根 `b`；
  60 根内没有收盘突破 → 该水平过期，不产生事件；
- 每个小高点最多产生一个事件（breakout 后只走一条分支）。

### 2.3 站稳 / 未站稳（固定检查 5 根）

突破根 `b` 之后需要 `b+5 < n`，否则该 setup 跳过。检查 `b+1 … b+5`：

- **未站稳（C17）**：存在首个 `f ∈ [b+1, b+5]` 使 `close[f] <= H`；
- **站稳（C18）**：`close[b+1] … close[b+5]` 全部 `> H`（`s = b+5` 为确认根）。

### 2.4 回调入场（固定窗口 60 根，收盘确认）

**C17 做空臂 `c17_failed_breakout_short`**：

- 从 `t = f+1` 起、最多 `f+60` 根内，找首个 `high[t] >= H` 的根：
  - 若同时 `close[t] <= H` → 在该根收盘价做空（方向 `-1`），事件成立；
  - 若 `close[t] > H` → 水平被收复，setup 失效，无事件；
- 60 根内未触及 `H` → 过期，无事件。

**C18 做多臂 `c18_held_breakout_long`**：

- 从 `t = s+1` 起、最多 `s+60` 根内，找首个 `low[t] <= H` 的根：
  - 若同时 `close[t] >= H` → 在该根收盘价做多（方向 `+1`），事件成立；
  - 若 `close[t] < H` → 回调跌破水平，setup 失效，无事件；
- 60 根内未触及 `H` → 过期，无事件。

### 2.5 出场与单仓

- 出场：从入场后下一根起，首个 `sign(trend[j]) != direction` 的 5m 根在 `close[j]` 平仓
  （`flip`）；否则持有到入场后第 288 根（24h）收盘（`time_cap`）；数据末端不足 288 根且无翻转
  → `UNRESOLVED`，排除并计数；
- 单仓：每品种同时最多 1 笔；事件按入场根索引升序处理，持仓期间事件忽略；出场当根不反手
  （`free_idx = exit_idx + 1`）；
- `net = direction * (exit/entry - 1) - 0.0014`。

### 2.6 统计方法

| 项 | 取值 |
| --- | --- |
| 样本单位 | 一笔已平仓交易；池化四品种（同品种不重叠，跨品种可重叠） |
| 主统计 | `mean(net)` |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取入场时间；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(net) <= 0)` |
| 多重检验 | 2 个臂同族；BH-FDR `M = max(2, 台账 notes-minor-high-hold distinct spec 数)` |
| 最小样本 | 每臂 `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：入场时间 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每品种 n、`mean(net)`、胜率、exit 分布 |
| 事件漏斗 | 小高点数、突破数、站稳数、未站稳数、回调入场数、失效/过期数（逐臂） |

### 2.7 Tier 判定（事先写死）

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

- “小高点”固定为 3 根左右分形的 pivot high；更大/更小级别（如 15m、1h 折点）未检验；
- 突破用收盘越过 H；站稳固定检查 5 根；回调窗口 60 根；均未做参数敏感性；
- 回调入场要求该根收盘仍在 H 正确一侧（不是限价单在 H 成交）；限价成交版本未检验；
- 出场用 5m AlphaTrend 反向翻转或 24h 上限，是对原文未定义出场的统一冻结；
- 单仓和“持仓忽略事件”减少重叠，但跨品种相关仍由 30 日块 bootstrap 近似；
- 未计资金费；样本期 2025–2026 不外推。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_minor_high_hold_report
```

输出 `.data/trade-review/NOTES_MINOR_HIGH_HOLD.md/.json`、
`evidence/notes_minor_high_hold.json`，并追加 `evidence/trials.jsonl`（family
`notes-minor-high-hold`，2 行）。

## 五、当前状态

- 2026-12-28：口径冻结，2 个指纹已计算；尚未查看任何统计结果。
