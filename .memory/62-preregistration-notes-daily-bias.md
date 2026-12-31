# 预注册：交易心得 C01/C65/C66 每日偏向延续（日线）

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-DAILY-BIAS-001`
**统计族**：`notes-daily-bias`（预算 20，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C01、C65、C66
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | `spec_hash` |
| --- | --- |
| `own_body` | `839c2d47bcb42760` |
| `own_close` | `103a535c6fe474dc` |
| `vote4_basket` | `078d5a932d49c423` |

指纹为下列冻结 JSON 规范化后的 SHA-256 前 16 位；任一参数改动都会产生新指纹，
旧指纹作废并计入新的 `M`。

---

## 一、假设

原文：

- C01：“确定每日偏向：通常使用前日涨跌来判断，默认延续前日”
- C66：“昨日整体下跌，今日做空；昨日整体上涨，今日做多”
- C65：“使用 BTC/ETH/SOL/DOGE 投票方式决定，选择多数方向跟随”

**H1**：前一完整 UTC 日 K 的方向，对次日（UTC 日）开盘到收盘的收益方向有正向预测力；
在扣除 14bp 往返成本后，按该方向交易的净期望 > 0，且高于同换手率的无条件漂移基线。

三个臂分别对应原文的三种具体读法，**分别判定，不合并宣称**：

1. `own_body`：昨日 K 线实体方向（`close - open`）定今日方向（C01 最直接读法）。
2. `own_close`：昨日收盘相对前日收盘的涨跌定今日方向（C66“整体下跌/上涨”读法）。
3. `vote4_basket`：BTC/ETH/SOL/DOGE 四品种昨日实体方向多数投票，等权篮子跟随（C65）。

## 二、冻结口径（不得再改）

### 2.1 市场与数据

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 1d |
| 数据源 | `.data/klines/usdm/{symbol}_1d.parquet`，2026-12-28 快照 |
| 交易日窗口 | 2024-01-02 00:00 UTC → 2026-12-17 23:59:59 UTC（以交易开始日计） |
| 日边界 | UTC 00:00；一根 1d K 覆盖 `[00:00, 次日 00:00)` |
| 价格 | `open` 入场、`close` 出场；不使用 `high/low` |
| 缺失处理 | 当日任一所需字段缺失或非有限 → 该品种当日跳过；不补、不插值 |
| 成本 | 单边手续费 5bp + 单边滑点 2bp，往返 14bp（0.0014），按名义本金线性扣减 |
| 资金费 | **不计入**。近年多数时段多头付资金费，忽略资金费会让多头偏向结果偏乐观，属保守方向 |
| 仓位 | 每笔 1 单位名义本金，不加杠杆、不复利、不做仓位管理 |

### 2.2 收益与方向定义

对品种 `i`、交易日 `t`：

```
body_{i,t}  = sign(close_{i,t} - open_{i,t})
close_ret_{i,t} = sign(close_{i,t} - close_{i,t-1})      # sign with close_{t-2}
r_{i,t}     = close_{i,t} / open_{i,t} - 1
```

- `sign(x)`：`x > 0 → +1`，`x < 0 → -1`，`x == 0 → 0`。
- 交易日的原型收益只来自 `open_{i,t}` 到 `close_{i,t}`，不使用隔夜跳空。

### 2.3 三个臂

| 臂 | 信号 `s_{i,t}` | 交易 | 跳过条件 |
| --- | --- | --- | --- |
| `own_body` | `body_{i,t-1}` | 品种 `i` 在 `t` 日 `open` 入场、`close` 出场，方向 `s` | `s == 0`；`close_{t-1}` 缺失 |
| `own_close` | `close_ret_{i,t-1}` | 同上 | `s == 0`；`t-2` 或 `t-1` 缺失 |
| `vote4_basket` | `majority(body_{BTC,t-1}, body_{ETH,t-1}, body_{SOL,t-1}, body_{DOGE,t-1})`，多数 ≥ 3 票 | 四个品种各 1/4 权重同向交易；篮子收益为四条腿净收益的等权均值 | 平票 2-2；任一品种当日或前日数据缺失 |

每个臂的净收益：

```
net_{i,t} = s_{i,t} * r_{i,t} - 0.0014
```

- `own_body` / `own_close` 的样本单位 = 品种 × 交易日；池化统计按观测计。
- `vote4_basket` 的样本单位 = 交易日（一个篮子 = 一行）；同时保留四条腿的分品种结果。

### 2.4 基线与 lift

用“同换手率的随机方向”作为方向信息基线，而不是拿 0 或买入持有当基线：

```
gross_mean     = mean_k(s_k * r_k)
share_long     = mean_k(1[s_k == +1])
baseline_gross = mean_k(s_k) * mean_k(r_k)   # 等价于 (full long share - short share) × 平均漂移
lift           = gross_mean - baseline_gross
```

- `baseline_gross` 的含义：保留相同多头占比但去掉择时，仅靠市场漂移应得的毛收益
  （空头腿在正漂移市场为负贡献）。
- 报告 `gross_mean`、`net_mean = gross_mean - 0.0014`、`baseline_gross`、`lift`。
- `lift` 的符号才是方向信息；`net_mean` 的符号决定是否可交易。
- 证据行口径：`mean = net_mean`；`baseline_mean = baseline_gross - 0.0014`（同口径净基线）；
  `lift = net_mean - baseline_mean = gross_mean - baseline_gross`；`baseline_n = n`。

### 2.5 统计方法

| 项 | 取值 |
| --- | --- |
| 主统计 | `net_mean`（每笔净收益，百分比形式） |
| 分布 | n、均值、中位数、胜率（`net > 0` 占比）、`direction_hit = mean(s * r > 0)` |
| 95% CI | block bootstrap，按**时间块**重采样，块长 30 个日历日（2,592,000 秒）；池化样本以“日期”为时间戳，同一天的跨品种观测同进同出 |
| p 值 | 循环移位置换检验：将信号序列相对收益序列循环平移 `k ∈ [1, n-1]`（每个品种独立平移），重算池化 `lift`；双侧 `p = (1 + #{|lift_shift| >= |lift_obs|}) / (n_perm + 1)`，`n_perm = 2000`，`seed = 0` |
| 多重检验 | 3 个臂同族；BH-FDR 的 `M` 取台账 `notes-daily-bias` 的 distinct `spec_hash` 数，初始为 3 |
| 最小样本 | 每个臂 `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：交易日 `< 2026-01-01`；holdout：`>= 2026-01-01`。两边各报 `net_mean`，不参与调参 |
| 分品种 | 每个品种的 n、`net_mean`、`lift`、胜率 |

### 2.6 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `net_mean <= 0` 或 `lift <= 0` | `REJECTED`（进 kill list） |
| `net_mean > 0` 且 `ci_low > 0` 且 `lift > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中至少 2 个 `net_mean > 0` | `A` |
| 满足 `net_mean > 0`、`lift > 0`、`p_adj < 0.10`，但未满足 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- `p_adj` 用 BH-FDR，`M` 由台账给出。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生任何 live 授权。
- **禁止**：看结果后改窗口、改阈值、删品种、把三个臂合并成一个更好看的数字。

## 三、功效与局限声明

- 日线窗口约 1,080 个交易日/品种，池化名义样本约 4,300 条；但四品种日收益高度相关，有效样本远小于名义值。
- 以日波动 3%–4% 估算，单品种 1,080 天的均值标准误约 0.10%–0.12%；池化后名义标准误约 0.05%–0.06%。本检验对小于约 0.3%/日的边际没有可靠把握，结论以 CI 与 p_adj 为准，不用点估计宣称“有效”。
- 未计资金费、未模拟限价成交与冲击成本；日线 `open` 成交假设精度为日频。
- BTCUSDT/DOGEUSDT 的 1d 缓存自 2024-01-01 起，2024 年之前不纳入；不得用其他市场数据拼补本样本。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_claims_report --study daily_bias
```

输出 `.data/trade-review/NOTES_DAILY_BIAS.md` 与 `NOTES_DAILY_BIAS.json`；
证据写入 `evidence/notes_daily_bias.json`，台账写入 `evidence/trials.jsonl`。

## 五、冻结参数（指纹计算用）

```json
{
  "version": "notes-daily-bias-v1",
  "family": "notes-daily-bias",
  "market": "usdm",
  "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
  "interval": "1d",
  "window_start": "2024-01-02T00:00:00+00:00",
  "window_end": "2026-12-17T23:59:59+00:00",
  "day_boundary": "UTC",
  "entry": "open",
  "exit": "close",
  "fee_side": 0.0005,
  "slippage_side": 0.0002,
  "cost_round_trip": 0.0014,
  "flat_sign": "skip",
  "vote_tie": "skip",
  "split_date": "2026-01-01T00:00:00+00:00",
  "block_days": 30,
  "n_boot": 2000,
  "n_perm": 2000,
  "seed": 0,
  "min_samples": 30,
  "arm": "<own_body | own_close | vote4_basket>"
}
```

## 六、当前状态

- 2026-12-28：口径冻结，指纹已计算；尚未查看任何收益统计。
