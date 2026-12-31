# 预注册：交易心得 C45 放量回落时入场

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-VOL-PULLBACK-001`
**统计族**：`notes-vol-pullback`（预算 15，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C45（“待验证：出现放量回落时，入场更好”）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | `spec_hash` |
| --- | --- |
| `vol_pullback_all` | `3661588ff02493ff` |
| `vol_pullback_uptrend` | `86b06a673958e474` |

---

## 一、假设

原文（作者自标“待验证”）：“出现放量回落时，入场更好。”

**H1**：在 5m 级别，出现**放量回落**K 线后做多，持有 1 小时（12 根），扣除 14bp 后的
净期望高于“同时在窗口内任意一根 K 线收盘做多、持有同样 1 小时、同样成本”的无条件基线。

两个臂分别对应原文的两种读法：

1. `vol_pullback_all`：不限定趋势背景，任何放量回落都算事件。
2. `vol_pullback_uptrend`：只接受事件 K 收盘价位于 5m EMA200 上方的放量回落（上升趋势中的回调）。

## 二、冻结口径（不得再改）

### 2.1 数据与事件定义

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按事件根时间） |
| 数据 | `.data/klines/usdm/{symbol}_5m.parquet`，2026-12-28 快照 |
| 放量 | `volume[i] >= 2.0 * mean(volume[i-20 .. i-1])`，用**当前根之前**的 20 根完整成交量，不含当前根；要求 `i >= 20` |
| 回落 | `close[i] < open[i]`（当前 5m K 为阴线） |
| 趋势过滤（仅第二臂） | `close[i] > EMA200[i]`，EMA200 用项目 `atr.ema_series(close, 200)` 在全量 5m 缓存上计算（SMA 种子） |
| 非重叠 | 每个品种从左到右扫描；接受事件 `i` 后，下一次允许检查的事件根从 `i + 12` 开始（前一笔持有 12 根恰好结束），避免同品种重叠样本 |

## 2.2 交易与收益

- 方向：**只做多**（原文“回落入场”按上升趋势回调读法操作化；下跌趋势中的“回落继续空”未检验）；
- 入场价：事件根收盘 `close[i]`；
- 出场价：事件根之后第 12 根（1 小时）的收盘 `close[i+12]`；若 `i+12` 超出数据末端，该事件跳过；
- 净收益：`net_i = close[i+12] / close[i] - 1 - 0.0014`；
- 基线：窗口内每个品种**所有**满足 `j+12 < n` 的 5m 根，同样做多 12 根、同样扣 14bp，
  得到无条件基线均值 `baseline_mean`（跨品种跨根池化；允许重叠，只作为总体参照均值）；
- 超额（lift）：`lift_i = net_i - baseline_mean`；事件层主检验量是事件 `lift` 的均值；
- 成本：单边手续费 5bp + 单边滑点 2bp，往返 14bp；资金费不计。

## 2.3 统计方法

| 项 | 取值 |
| --- | --- |
| 样本单位 | 一个非重叠事件（同品种不重叠，跨品种可重叠） |
| 主统计 | `mean(lift_i)`（事件净收益相对无条件基线的超额） |
| 辅助报告 | `event_mean = mean(net_i)`、`baseline_mean`、事件 n、事件数/品种、基线 n、事件净收益的 95% CI |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取事件根时间；对 `lift` 与 `net` 分别报告；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(lift) <= 0)` |
| 多重检验 | 2 个臂同族；BH-FDR 的 `M` 取台账 `notes-vol-pullback` distinct `spec_hash` 数（初始 2） |
| 最小样本 | `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：事件根时间 `< 2026-05-01`；holdout：`>= 2026-05-01`；两段各报 `mean(lift)` |
| 分品种 | 每品种事件 n、事件 `mean_net`、相对全局基线的 `mean_lift`、胜率 |
| 多重检验附表 | 事件频率（每品种每日事件数）与事件仓量比的分布，仅描述 |

## 2.4 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(lift) <= 0` | `REJECTED`（进 kill list） |
| `mean(lift) > 0` 且 `ci_low(lift) > 0` 且 `p_adj < 0.05` 且 train/holdout 的 `mean(lift)` 均 > 0 且 4 品种中 ≥ 2 个 `mean_lift > 0` | `A` |
| `mean(lift) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(lift)`、`baseline_mean = 0`、`lift = mean(lift)`、
  `ci_low/ci_high` 为 `lift` 的 CI、`baseline_n = baseline_n`（写入 extras）。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。

## 三、功效与局限声明

- 放量阈值 2.0× 与 20 根回看窗口是冻结参数；1.5×、3×、60 根等未检验；
- “回落”按单根 5m 阴线操作化，未要求累计跌幅或多根回调；
- 只做多、固定 12 根持有、不设止损/止盈；其他出场方式（如 C74 括号）未纳入；
- 基线为全量所有根的无条件做多（重叠样本），仅提供一个总体参照均值；
  对 lift 的推断以事件自身 30 日块 bootstrap 为准；
- 事件按非重叠抽取，若信号成簇会减少样本量，n 可能远小于总事件数；
- 未计资金费；做多永续的资金费在多数时段为负 carry，忽略它使结果略偏乐观（保守否证方向）；
- 基线做多在样本期整体为负（2025-2026 下行段），lift > 0 可能只是“少亏”；
  必须同时看 `event_mean` 的绝对符号与 CI。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_vol_pullback_report
```

输出 `.data/trade-review/NOTES_VOL_PULLBACK.md/.json`、`evidence/notes_vol_pullback.json`，
并追加 `evidence/trials.jsonl`（family `notes-vol-pullback`，2 行）。

## 五、当前状态

- 2026-12-28：口径冻结，2 个指纹已计算；尚未查看任何统计结果。
