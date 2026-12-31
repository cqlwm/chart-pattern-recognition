# 预注册：交易心得 C63 频繁交易、手续费与净收益

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-TRADE-FREQUENCY-001`
**统计族**：`notes-trade-frequency`（预算 10，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C63（“短线交易最容易亏钱：频繁交易，频繁支付手续费，价格随机运动，量能未堆积”）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：`19d970ca72aa340e`

---

## 一、假设

原文：“这也是为什么短线交易最容易亏钱的原因：频繁交易，频繁支付手续费，价格随机运动，量能未堆积”。

**H1**：对**同一入场信号**（5m AlphaTrend `is_breakout`、方向 `sign(trend)`、信号根收盘入场）
与**同一每笔名义本金（1 单位）**，只改变固定持有期：

- 频繁组 `frequent`：持有 6 根（30 分钟）→ 单位时间内交易次数多；
- 稀疏组 `sparse`：持有 288 根（24 小时）→ 单位时间内交易次数少；

则在扣除 14bp 往返成本后，**每个品种-交易日的净盈亏**（多笔交易净收益直接相加）
在稀疏组显著高于频繁组：

```
d_{symbol, day} = pnl_sparse - pnl_frequent
H1: mean(d) > 0
```

**辅助描述（不单独定 Tier）**：

- 两组每笔**毛收益**（未扣 14bp）的均值与 95% CI：若毛均值无法稳定大于 0、且远小于
  14bp 成本，则支持“价格接近随机、亏损主要来自手续费”；
- 每笔成本拖累 = 14bp × 每品种日均交易笔数，与日均净亏损对照；
- 两组每笔净收益均值，用于确认“频繁组不是单笔更差，而是交易次数放大亏损”。

> 本预注册检验的是原文的**因果机制陈述**（频率 × 成本），不是某个新策略的 alpha。
> 线索来自 `R-NOTES-SAR-001`：5m AlphaTrend 翻转入场约 11 笔/日/品种、净均值 −0.13%～−0.15%
> （成本 0.14%/笔），高频与成本几乎吃掉全部毛收益。本实验把“频率”作为唯一变量控制起来。

## 二、冻结口径（不得再改）

### 2.1 数据与信号

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按入场根时间） |
| 数据 | `.data/klines/usdm/{symbol}_5m.parquet`，2026-12-28 快照；指标用全量缓存计算后裁剪窗口 |
| 信号 | `alpha_trend_indicator(df, atr_multiple=1.0, period=8)` 的 `is_breakout == True`；方向 `sign(trend)` |
| 入场 | 信号根收盘价 |
| 出场 | 入场根之后第 H 根收盘价（`frequent: H=6`，`sparse: H=288`） |
| 仓位 | 单仓（每品种同时最多 1 笔）；持仓期间信号忽略；出场当根不反手；数据末端未平仓记 `UNRESOLVED` 并排除 |
| 成本 | 单边手续费 5bp + 单边滑点 2bp，往返 14bp（0.0014）/笔 |
| 资金费 | 不计入 |

### 2.2 每日盈亏与配对

- 每笔交易：`gross = direction * (exit/entry - 1)`，`net = gross - 0.0014`；
- 每笔名义本金固定为 1 单位，**不复利、不加杠杆、不做仓位管理**；
- 对每个 `(symbol, UTC 日)`：
  ```
  pnl_H(symbol, day) = Σ_{入场时间在该 UTC 日的交易} net / 1 单位
  ```
  当日无交易记 `0`；窗口内全部品种-日（含无交易日）进入样本，n = 4 × 窗口交易日数；
- 配对差：`d = pnl_sparse - pnl_frequent`（同一品种-日相减）；
- 同时报告两组各自的 `pnl_H` 均值、交易数、交易频率（笔/品种/日）。

### 2.3 统计方法

| 项 | 取值 |
| --- | --- |
| 主统计 | `mean(d)`：稀疏组相对频繁组的每品种-日净盈亏差 |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取 UTC 日 00:00；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(d) <= 0)` |
| 多重检验 | 主 spec 1 个；`M = max(1, 台账 notes-trade-frequency distinct spec 数)` |
| 最小样本 | symbol-day `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：UTC 日 `< 2026-05-01`；holdout：`>= 2026-05-01`；两段各报 `mean(d)` |
| 分品种 | 每品种 n（日数）、`mean(d)`、`mean(pnl_sparse)`、`mean(pnl_frequent)` |
| 毛收益描述 | 每组每笔毛收益均值、95% CI（30 日块）、毛/净差 = 成本占比；不参与 Tier |

### 2.4 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(d) <= 0` | `REJECTED`（进 kill list） |
| `mean(d) > 0` 且 `ci_low > 0` 且 `p_adj < 0.05` 且 train/holdout 的 `mean(d)` 均 > 0 且 4 品种中 ≥ 2 个 `mean(d) > 0` | `A` |
| `mean(d) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(d)`、`baseline_mean = 0`、`lift = mean(d)`、`baseline_n = n`；
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。
- **注意**：H1 成立只说明“高频组比低频组更亏”，不说明稀疏组本身盈利；报告必须同时给出
  两组的绝对 `pnl` 均值，不得把 `d > 0` 写成“稀疏组可交易”。

## 三、功效与局限声明

- 两个持有期（6 根 / 288 根）是事先写死的对比，不扫描其他 H；不得看结果后换 12/48/96 根；
- 单仓与固定持有期让“频率”在两组间差异最大化；其他降频方式（信号过滤、加仓）未纳入；
- 每笔 1 单位线性相加，不复利；若按复利计，高频组亏损会被指数放大，本口径更保守；
- 日内收益序列有波动率聚集与序列相关，30 日块 bootstrap 近似；n 是 symbol-day 数而非交易数；
- 毛收益接近 0 的结论用均值 + CI 描述，不做等价性检验；不得把“CI 含 0”写成“已证明随机”；
- 未计资金费；做空腿在正资金费环境占优、做多在多数时段负 carry，均未计入。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_trade_frequency_report
```

输出 `.data/trade-review/NOTES_TRADE_FREQUENCY.md/.json`、`evidence/notes_trade_frequency.json`，
并追加 `evidence/trials.jsonl`（family `notes-trade-frequency`，1 行）。

## 五、冻结参数（指纹计算用）

```json
{
  "version": "notes-trade-frequency-v1",
  "family": "notes-trade-frequency",
  "arm": "sparse_24h_minus_frequent_30m_daily_pnl",
  "market": "usdm",
  "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
  "interval": "5m",
  "window_start": "2025-02-01T00:00:00+00:00",
  "window_end": "2026-12-18T23:59:59+00:00",
  "signal": "alpha_trend_is_breakout",
  "alpha_period": 8,
  "atr_multiple": 1.0,
  "frequent_horizon_bars": 6,
  "sparse_horizon_bars": 288,
  "entry_price": "signal_bar_close",
  "exit_price": "close_at_entry_plus_horizon",
  "sample_unit": "symbol_day_sum_net_1unit_per_trade",
  "cost_round_trip": 0.0014,
  "fee_side": 0.0005,
  "slippage_side": 0.0002,
  "split_date": "2026-05-01T00:00:00+00:00",
  "block_days": 30,
  "n_boot": 2000,
  "seed": 0,
  "min_samples": 30
}
```

## 六、当前状态

- 2026-12-28：口径冻结，指纹已计算；尚未查看任何统计结果。
