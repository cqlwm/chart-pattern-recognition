# 预注册：交易心得 C44 多周期共振与最大共振周期

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-MTF-RESONANCE-001`
**统计族**：`notes-mtf-resonance`（预算 10，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C44（“多周期共振应该多关注最大共振周期”）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | `spec_hash` |
| --- | --- |
| `discord_big_minus_small` | `2b5668c620db30e0` |
| `resonance_follow` | `fca520bde707d56d` |

---

## 一、假设

原文：“多周期共振应该多关注最大共振周期”。

**H1（分歧日：最大周期 vs 最小周期）**：当 1d 与 1h 的 AlphaTrend 趋势符号**相反**时，
按 **1d（最大周期）** 方向做当日 open→close 的收益，高于按 **1h（最小周期）** 方向做
（`mean(s_1d*r − s_1h*r) > 0`，成本两臂各扣一次、相减抵消）。

**H2（共振日：跟随共振方向）**：当 1d、4h、1h 三周期趋势符号**完全一致**时，
按该共同方向做当日 open→close，扣除 14bp 后净期望 > 0。

> 4h 在 H1 中不参与方向对比（中间周期），只作为 H2 的共振成员；其他定义（如以 4h 为
> 最大周期、或用 EMA 代替 AlphaTrend）未检验。

## 二、冻结口径（不得再改）

### 2.1 数据与多周期状态

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 / 周期 | USDM；BTC/ETH/SOL/DOGE；决策日=UTC 日，执行窗口=当日 5m |
| 窗口 | 2025-02-01 → 2026-12-18（UTC 日，按当日 00:00 时刻） |
| 指标 | 三个周期各自在全量缓存上计算 `alpha_trend_indicator(atr_multiple=1.0, period=8)`，取 `sign(trend)` |
| 1d 状态 | 在 UTC 日 `D` 00:00，取 `time + 86400 <= D` 的最近一根 1d K（即前一日日 K）的 `sign(trend)` |
| 4h 状态 | 取 `time + 14400 <= D` 的最近一根 4h K 的 `sign(trend)` |
| 1h 状态 | 取 `time + 3600 <= D` 的最近一根 1h K 的 `sign(trend)` |
| 有效性 | 三个符号均 ∈ {+1,-1} 才纳入；任一为 0 / 缺失 → 该 symbol-day 跳过 |
| 完整日 | 当日 288 根 5m 全部存在才纳入；否则跳过该日（不补数据） |
| 交易 | 入场 = 当日第一根 5m 开盘价（00:00）；出场 = 当日最后一根 5m 收盘价（23:55）；`r = exit/entry − 1` |
| 成本 | 每次方向性收益扣 14bp（`net = s*r − 0.0014`）；资金费不计 |

### 2.2 两个臂

**臂 1 `discord_big_minus_small`（H1）**：

- 样本：`s_1d * s_1h == -1` 的 symbol-day；
- `big = s_1d * r - 0.0014`，`small = s_1h * r - 0.0014`；
- 配对差 `diff = big - small`（同一日同向反；成本抵消）；
- 主检验：`mean(diff) > 0`。

**臂 2 `resonance_follow`（H2）**：

- 样本：`s_1d == s_4h == s_1h` 且非 0 的 symbol-day；
- `net = s_1d * r - 0.0014`；
- 主检验：`mean(net) > 0`。

### 2.3 统计方法

| 项 | 取值 |
| --- | --- |
| 样本单位 | symbol × UTC 日；池化四品种 |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取 UTC 日 00:00；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(primary) <= 0)` |
| 多重检验 | 2 个臂同族；BH-FDR `M = max(2, 台账 notes-mtf-resonance distinct spec 数)` |
| 最小样本 | 每臂 `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：UTC 日 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每品种 n 日、`mean(primary)`、两臂对应均值 |
| 描述的完整度 | 共振日/分歧日/其它日的 symbol-day 计数；`mean(r)` 无条件参照 |

### 2.4 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(primary) <= 0` | `REJECTED`（进 kill list） |
| `mean(primary) > 0` 且 `ci_low > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中 ≥ 2 个 `mean(primary) > 0` | `A` |
| `mean(primary) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(primary)`、`baseline_mean = 0`、`lift = mean(primary)`、`baseline_n = n`；
- 臂 1 的 `primary = big - small`；臂 2 的 `primary = net`。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。

## 三、局限

- “共振”只取三周期 AlphaTrend 趋势符号同号，不含结构/形态/成交量维度；
- 只检验“1d vs 1h 分歧时谁的方向对”与“三者共振时跟随能否赚钱”，未检验 4h 作为最大周期或
  部分共振（2/3 周期一致）的情形；
- 日频 open→close 交易（不过夜），未计隔夜跳空与资金费；
- 共振日/分歧日按定义划分，两个样本不重叠，但仍共享同一段市场，存在系统性方向暴露
  （2025–2026 下行样本里做空方向天然占优），因此必须看分品种与 train/holdout；
- 未做仓位管理；1h 缓存 SOL/DOGE 自 2025-01 起、BTC 自 2024-08 起，窗口起点均有足够预热。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_mtf_resonance_report
```

输出 `.data/trade-review/NOTES_MTF_RESONANCE.md/.json`、`evidence/notes_mtf_resonance.json`，
并追加 `evidence/trials.jsonl`（family `notes-mtf-resonance`，2 行）。

## 五、当前状态

- 2026-12-28：口径冻结，2 个指纹已计算；尚未查看任何统计结果。
