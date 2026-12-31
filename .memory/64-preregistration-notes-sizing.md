# 预注册：交易心得 C80 亏损减半 / 盈利加仓（资金管理）

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-SIZING-001`
**统计族**：`notes-sizing`（预算 10，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C80（关联 X3/X4）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：`ff8ed54e07a5e3d8`

指纹为下列冻结 JSON 规范化后的 SHA-256 前 16 位；任一参数改动都会产生新指纹。

---

## 一、假设

原文：“每一次亏损后，下一次仓位减半，盈利后仓位增加 1/2；初始仓位 100 … 盈利后
`min(126.5625, 100)`”。

**H1**：在标的日收益序列完全相同的前提下，规则 A（亏损后 ×0.5、盈利后 ×1.5、
上限 1.0）的**每日对数增长**显著高于“平均仓位相同、但杠杆恒定”的基准 B。

> 关键点：规则 A 弄低了平均仓位，如果只是“少下注”带来的波动下降，不能算规则有效。
> 所以主检验用**同平均敞口**的恒定杠杆基准 B（事后均值，属于较难击败的 oracle 基准，
> 对 A 不利、对结论更保守）。若 A 连 B 都打不过，只能说明它没有择时增量，
> 其表面上的“回撤更小”只是降杠杆的副产品。

次检验（描述性，不参与主判定）：A vs 固定 1.0（C）、A vs 固定 0.5（D）的最终倍数、
最大回撤、平均敞口、敞口 < 0.25 的天数占比。

## 二、冻结口径（不得再改）

### 2.1 数据

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 1d |
| 窗口 | 2024-01-02 → 2026-12-17（UTC，交易日） |
| 标的日收益 | `r_t = close_t / close_{t-1} - 1`，单倍多头、收盘到收盘 |
| 成本 | 主检验**不计**调仓成本与资金费；规则 A 换手更高，忽略成本对 A 有利，属保守否证方向 |
| 价格数据 | `.data/klines/usdm/{symbol}_1d.parquet`，2026-12-28 快照 |

### 2.2 仓位规则（A）

对每个品种独立运行；初始 `m_0 = 1.0`：

```
x_t = m_t * r_t
m_{t+1} = min(1.0, 1.5 * m_t)   if r_t > 0
m_{t+1} = 0.5 * m_t              if r_t < 0
m_{t+1} = m_t                    if r_t == 0
```

- 无下限（`floor = 0`），与原文“减半”一致。
- 上限 1.0 对应原文 `min(..., 100)`。
- 决策顺序：用 `m_t` 交易第 `t` 日，按第 `t` 日结果更新得到 `m_{t+1}`；无未来函数。

### 2.3 基准与主统计量

```
mbar = mean_t(m_t)                       # 每个品种窗口内的平均敞口（事后 oracle）
d_t  = log(1 + m_t * r_t) - log(1 + mbar * r_t)
```

- 主统计量：池化 `mean(d_t)`（品种 × 日）。
- 若 `1 + m_t r_t <= 0` 或 `1 + mbar r_t <= 0`（爆仓）记该观测为 `-inf` 并单独报告；
  真实数据日收益不会触发，保留为边界规则。
- 方向：`mean(d_t) > 0` 表示 A 优于同平均敞口的恒定杠杆 B。

### 2.4 统计方法

| 项 | 取值 |
| --- | --- |
| 样本单位 | 品种 × 交易日；池化 |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取交易日；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(d) <= 0)` |
| 多重检验 | 族内仅 1 个主 spec，`M = max(1, 台账 distinct spec)` |
| 最小样本 | `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train `< 2026-01-01`，holdout `>= 2026-01-01`，各报 `mean(d_t)` |
| 分品种 | 每个品种的 `n`、`mean(d_t)`、`mean(m_t)`、最终倍数、最大回撤 |

### 2.5 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(d_t) <= 0` | `REJECTED`（进 kill list） |
| `mean(d_t) > 0` 且 `ci_low > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中 ≥ 2 个 `mean(d_t) > 0` | `A` |
| `mean(d_t) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行字段映射：`mean = mean(d_t)`、`baseline_mean = 0`、`lift = mean(d_t)`、
  `baseline_n = n`、`p_value = p`。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。

## 三、机制核对（只做解释，不参与判定）

- 乘数本身是 1.5 与 0.5 的乘积：`m_t = 1.5^W * 0.5^L`（未触顶前）。要让乘数
  不长期衰减，需要 `p * ln(1.5) + (1-p) * ln(0.5) > 0`，即 **胜率 p > ln2 / ln3 ≈ 63.1%**。
- 报告样本内 A 的实际胜率、最终乘数、乘数衰减到 < 0.25 的日占比。
  若胜率低于 63.1%，规则在数学上会持续缩仓直至接近空仓——这正好用来解释结果。
- 规则 A 与 C90“单笔亏损固定 = 本金 1%”互斥（X3）；本预注册只测 A 的原始形式，
  不做“A + 固定 1% 风险”的组合改造，避免在同一份数据上调参。

## 四、局限

- 标的收益取单倍多头日收益，不含方向择时；结论只关于资金管理规则本身，不外推到
  任意策略。若底层策略的胜率、序列相关性与 BTC 日收益不同，规则表现可能不同。
- 未计调仓成本与资金费；B 使用事后平均敞口，现实中无法精确预知，是给 A 设的强对照。
- 单品种乘数可能衰减到很小；此时收益差趋近 0，`mean(d_t)` 对“少交易”并不奖励。

## 五、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_sizing_report
```

输出 `.data/trade-review/NOTES_SIZING.md/.json`、`evidence/notes_sizing.json`，
并追加 `evidence/trials.jsonl`（family `notes-sizing`）。

## 六、冻结参数（指纹计算用）

```json
{
  "version": "notes-sizing-v1",
  "family": "notes-sizing",
  "arm": "adaptive_vs_matched_constant",
  "market": "usdm",
  "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
  "interval": "1d",
  "window_start": "2024-01-02T00:00:00+00:00",
  "window_end": "2026-12-17T23:59:59+00:00",
  "return_definition": "close_to_close_long_only",
  "initial_multiplier": 1.0,
  "loss_factor": 0.5,
  "win_factor": 1.5,
  "max_multiplier": 1.0,
  "floor_multiplier": 0.0,
  "benchmark": "constant_mean_multiplier_ex_post",
  "metric": "daily_log_growth_diff",
  "cost_round_trip": 0.0,
  "fee_side": 0.0005,
  "slippage_side": 0.0002,
  "split_date": "2026-01-01T00:00:00+00:00",
  "block_days": 30,
  "n_boot": 2000,
  "n_perm": 0,
  "seed": 0,
  "min_samples": 30
}
```

## 七、当前状态

- 2026-12-28：口径冻结，指纹已计算；尚未查看任何回测数字。
