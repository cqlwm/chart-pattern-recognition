# 预注册：交易心得 C99 / C56 EMA200 定方向与 5m 跌破离场

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-EMA200-001`
**统计族**：`notes-ema200`（预算 20，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C99（1d + 4h 200EMA 定方向）、C56（5m EMA200 逆势跌破离场）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | `spec_hash` |
| --- | --- |
| `daily_ema200_dual` | `4612da5898a1c27a` |
| `ema200_break_long` | `a3e5681801a7ef81` |
| `ema200_break_short` | `d1ca7e379d51d933` |

指纹为各自冻结 JSON 规范化后的 SHA-256 前 16 位；任一参数改动都会产生新指纹并计入新的 `M`。

---

## 一、假设

原文：

- C99：“交易系统构建：1d + 4h 200EMA 定方向”
- C56：“在日内交易中，5m 钟 EMA200 均线逆势跌破，应当及时离场，放弃当日机会。”

**H1（`daily_ema200_dual`）**：当最近一根已收盘 1d K 与最近一根已收盘 4h K 同时位于
各自 EMA200 上方时做多、同时位于下方时做空，在当日 `open → close` 上扣除 14bp 后的
净期望 > 0，且高于同换手随机方向的漂移基线。

**H2（`ema200_break_long`）**：日内 00:00 入场做多，若 5m 收盘价首次从上方向下击穿
EMA200，则在**该收盘价**离场并保持空仓到当日结束；否则持有到当日最后一根收盘。
该离场规则的净收益与“买入持有到日终”配对比较，`diff > 0` 才算离场规则有效。

**H3（`ema200_break_short`）**：H2 的镜像——00:00 入场做空，若 5m 收盘首次从下方向上
击穿 EMA200，则在该收盘价平空；否则持有到日终。

> H2/H3 检验的是“跌破后离场”相对“持有到日终”的增量，不是在做空/做多本身。
> 只覆盖**穿越事件**：若开盘价已在 EMA200 的逆势一侧，当日不会触发穿越，按原规则
> 持有到日终；这一点在第五节列为局限。

## 二、冻结口径（不得再改）

### 2.1 共同口径

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| EMA | `atr.ema_series(close, 200)`：SMA 种子，前 199 根为 NaN；只用已收盘 K 线 |
| 成本 | 单边手续费 5bp + 单边滑点 2bp，往返 14bp（0.0014） |
| 资金费 | 不计入；多空同口径 |
| 数据 | `.data/klines/usdm/{symbol}_{interval}.parquet`，2026-12-28 快照 |
| 仓位 | 每腿 1 单位名义本金；篮子四品种等权 |

### 2.2 `daily_ema200_dual`（C99）

| 项 | 取值 |
| --- | --- |
| 周期 | 1d 执行，1d 与 4h 各算一条 EMA200 |
| 窗口 | 2024-01-02 → 2026-12-17（UTC 交易日） |
| 1d 信号 | 在交易日 `D` 00:00，取最近一根已收盘日 K：`D - 86400`（前一日），要求 `EMA200_1d` 非 NaN |
| 4h 信号 | 在交易日 `D` 00:00，取最近一根已收盘 4h K：`time <= D - 14400`（前一日 20:00 那根），要求 `EMA200_4h` 非 NaN |
| 方向 | 两者 `close > EMA200` → `+1`；两者 `close < EMA200` → `-1`；其余（分歧或相等）跳过 |
| 预热 | 每品种用缓存内全部历史计算 EMA；样本不足 200 根的日期跳过，不补、不回填 |
| 交易 | 当日 `open` 入场，`close` 出场；`net = s * (close/open - 1) - 0.0014` |
| 样本单位 | 品种 × 交易日；池化；`n` 为有效交易日-品种数 |

统计：30 日历日块 bootstrap 95% CI（池化按交易日成块）；按品种循环平移信号 2000 次的
置换检验（双侧）；基线 `baseline_gross = mean(s) * mean(r)`，其中 `r = close/open - 1`；
`lift = mean(s*r) - baseline_gross`；证据行 `baseline_mean = baseline_gross - 0.0014`，
`baseline_n = n`，`lift = net_mean - baseline_mean`。时间切分 2026-01-01。

### 2.3 `ema200_break_long` / `ema200_break_short`（C56）

| 项 | 取值 |
| --- | --- |
| 循环 | 5m |
| 窗口 | 2025-02-01 → 2026-12-18（UTC 交易日） |
| EMA | 每品种 5m EMA200，用缓存内全部 5m 历史计算 |
| 单日可用 | 该 UTC 日 288 根 5m K 全部存在，且当日所有 5m 的 EMA200 非 NaN |
| 入场 | 当日第 0 根（00:00）开盘价 `open[0]` |
| 多头离场 | 从 `i = 1` 扫描到 `287`：若 `close[i] < ema[i]` 且 `close[i-1] >= ema[i-1]`，在 `close[i]` 离场；否则在 `close[287]` 离场 |
| 空头离场 | 从 `i = 1` 扫描到 `287`：若 `close[i] > ema[i]` 且 `close[i-1] <= ema[i-1]`，在 `close[i]` 离场；否则在 `close[287]` 出场 |
| 净收益 | 多头 `exit/entry - 1 - 0.0014`；空头 `-(exit/entry - 1) - 0.0014` |
| 基线 | 同入场、持有到 `close[287]`，同方向、同成本 |
| 样本单位 | 四品种齐全的 UTC 交易日合成等权篮子（日）；另报分品种腿 |

统计：主检验为篮子每日配对差 `diff = treat_net - baseline_net`；`mean_net` 为规则臂
净收益均值；7 日历日块 bootstrap（`n_boot = 2000`，`seed = 0`）分别给 `net` 与 `diff`
的 95% CI；`p` 为 `diff` 的单侧 block bootstrap（`P(mean <= 0)`）；
`baseline_mean = mean(baseline_net)`；`lift = mean(diff)`；`baseline_n = n`。
时间切分 2026-05-01。

### 2.4 多重检验与 Tier 判定

三个臂同族，BH-FDR 的 `M` 取台账 `notes-ema200` 的 distinct `spec_hash` 数（初始 3）。
`n < 30` → `INSUFFICIENT`。其余：

| 条件 | Tier |
| --- | --- |
| `mean_net <= 0` 或 `lift <= 0` | `REJECTED` |
| `mean_net > 0` 且 `ci_low(net) > 0` 且 `lift > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中 ≥ 2 个 `mean_net > 0`；对 5m 臂还要求 `ci_low(diff) > 0` | `A` |
| 满足 `mean_net > 0`、`lift > 0`、`p_adj < 0.10`，但未满足 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。
- 不得用 1d-only 或 4h-only 的事后最优组合替换 `daily_ema200_dual`；
  不得在看过结果后改 EMA 周期或改成“仅跌破不确认”。

## 三、功效与局限声明

- 日线臂：四品种日收益高度相关；EMA200 预热使 BTC/DOGE 前 ~200 个交易日无信号，
  ETH/SOL 从窗口起点即有信号；各品种有效 n 会不同，报告里单列。
  预计可检出的边际约 0.3%/日以上，更小差异以 CI 为准。
- 5m 臂：约 650 个交易日；规则只有在“当日出现逆势穿越”的少数日子才会改变收益，
  大部分日子 `diff = 0`。这会拉低检验功效；报告给出触发日数与触发率，避免把
  “规则很少触发”误读成“几乎无影响”。
- 5m 臂只测穿越事件；开盘已在均线逆势一侧的情形不触发，属于规则原文的未定义区。
- 未计资金费、冲击成本；均为均价成交假设。EMA200 的 SMA 种子口径固定在项目
  `atr.ema_series`，不采用其他平台的 EMA 口径。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_ema_report
```

输出 `.data/trade-review/NOTES_EMA200.md/.json`、`evidence/notes_ema200.json`，
并追加 `evidence/trials.jsonl`（family `notes-ema200`）。

## 五、冻结参数（指纹计算用）

```json
{
  "daily_ema200_dual": {
    "version": "notes-ema200-v1",
    "family": "notes-ema200",
    "arm": "daily_ema200_dual",
    "market": "usdm",
    "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
    "interval": "1d",
    "htf_interval": "4h",
    "ema_period": 200,
    "ema_seed": "sma",
    "window_start": "2024-01-02T00:00:00+00:00",
    "window_end": "2026-12-17T23:59:59+00:00",
    "entry": "open",
    "exit": "close",
    "signal": "previous_closed_1d_and_4h_close_vs_ema200_agree",
    "fee_side": 0.0005,
    "slippage_side": 0.0002,
    "cost_round_trip": 0.0014,
    "split_date": "2026-01-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "n_perm": 2000,
    "seed": 0,
    "min_samples": 30
  },
  "ema200_break_long": {
    "version": "notes-ema200-v1",
    "family": "notes-ema200",
    "arm": "ema200_break_long",
    "market": "usdm",
    "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
    "interval": "5m",
    "ema_period": 200,
    "ema_seed": "sma",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "entry": "first_bar_open",
    "baseline_exit": "last_bar_close",
    "exit_rule": "first_bar_close_crossing_ema200_against_position",
    "fee_side": 0.0005,
    "slippage_side": 0.0002,
    "cost_round_trip": 0.0014,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 7,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30
  },
  "ema200_break_short": {
    "version": "notes-ema200-v1",
    "family": "notes-ema200",
    "arm": "ema200_break_short",
    "market": "usdm",
    "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
    "interval": "5m",
    "ema_period": 200,
    "ema_seed": "sma",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "entry": "first_bar_open",
    "baseline_exit": "last_bar_close",
    "exit_rule": "first_bar_close_crossing_ema200_against_position",
    "fee_side": 0.0005,
    "slippage_side": 0.0002,
    "cost_round_trip": 0.0014,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 7,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30
  }
}
```

## 六、当前状态

- 2026-12-28：口径冻结，指纹已计算；尚未查看任何统计结果。
