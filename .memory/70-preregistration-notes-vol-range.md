# 预注册：交易心得 C70 / C92 日线波动率定日内边界

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-VOL-RANGE-001`
**统计族**：`notes-vol-range`（预算 15，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C70（按昨日波动率制定今日止盈率）、C92（日线 ATR 划定日内大致交易范围）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | `spec_hash` |
| --- | --- |
| `fixed_3_3`（同框架基线） | `3da55ccfdf6e2020` |
| `vol_rule_c70` | `33e115d6b8c4ce68` |
| `atr_rule_c92` | `44371a1e5cab89c6` |

指纹为各自冻结 JSON 规范化后的 SHA-256 前 16 位；任一参数改动都会产生新指纹并计入新的 `M`。

---

## 一、假设

原文：

- C70：“根据昨日波动率，制定今日止盈率；如果波动率衰竭，一般为昨日的 50%（越来越小的
  振幅，越来越小的止盈）；否则，3%～4% 固定止盈；选择止盈率范围内比较有代表性的点位作为止盈位置”
- C92：“日线 ATR 划定日内大致交易范围”（常见止盈止损限制）

**H1（C70）**：用“昨日振幅 + 波动率衰竭判断”决定当日对称止盈止损率，挂在 5m AlphaTrend
翻转入场上，扣除 14bp 后的每笔净期望 > 0。

**H2（C92）**：用“昨日日线 ATR14 占价格比”决定当日对称止盈止损率，同上入场与成本下
每笔净期望 > 0。

**H3（C92 描述性）**：前一交易日日线 ATR14 能“大致划定”次日日内高低范围——
当日 `(high-low) / ATR14_prev` 的中位数接近 1、且多数落在 [0.5, 1.5]。

> 透明声明：固定 3%/3% 已在 `R-NOTES-BRACKET-001`（`R-NOTES-BRACKET-001:bracket_3_3_24h`）
> 判为 `REJECTED`。本预注册仍保留它是为了在**同一入场、同一时段、同一成本框架**下做
> 同框架基线对照；它不是对 C74 的重新验证，本次 M 仍按 3 个新 spec 计。

## 二、冻结口径（不得再改）

### 2.1 共同数据与入场载体

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 5m 执行；日线特征取同品种 1d（缓存内全部历史算特征后再用于窗口） |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按信号根时间） |
| 指标 | `alpha_trend_indicator(df, atr_multiple=1.0, period=8)`，全量历史计算后裁剪窗口 |
| 入场 | 5m `is_breakout == True` 的那根 K，方向 `sign(trend)`，入场价 = 信号根收盘价 |
| 仓位 | 单仓（每品种同时最多 1 笔），持仓期间信号忽略，出场当根不反手 |
| 时间屏障 | 288 根（24h），到点按当根收盘平仓 |
| 成本 | 单边手续费 5bp + 单边滑点 2bp，往返 14bp（0.0014） |
| 资金费 | 不计入 |

### 2.2 日线特征（1d 缓存）

对交易日 `t`：

```
range_pct_t = (high_t - low_t) / close_t
ATR14_t     = atr.atr_series(high, low, close, 14)      # 项目已有 Wilder ATR
atr_pct_t   = ATR14_t / close_t
```

- 特征只用 `t` 及之前的已收盘日 K；对 UTC 日 `D` 的信号，只使用 `D-1` 及更早的日线；
- 日线缺失或特征为 NaN / `<= 0` 时，该信号**跳过**（不开仓、不计样本）。

### 2.3 三个臂的止盈止损率

对信号根所在 UTC 日 `D`，令 `prev = D-1`、`prev2 = D-2`：

| 臂 | `rate`（当日 TP=SL=rate） |
| --- | --- |
| `fixed_3_3` | `0.03` |
| `vol_rule_c70` | 若 `range_pct_prev < range_pct_prev2`（波动率衰竭）→ `0.5 * range_pct_prev`；否则 `0.03` |
| `atr_rule_c92` | `atr_pct_prev` = `ATR14_prev / close_prev` |

- **对称括号**：多头 `tp = entry*(1+rate)`、`sl = entry*(1-rate)`；空头镜像；
  *原文只给止盈率，止损同幅是本预注册的操作化选择*。
- **不设上下限**（不 clamp、不设 floor）：rate 过小或过大按原值执行，并在报告里给出
  每笔 rate 的分布（中位数 / IQR / min / max）；
- 同根同时触及 TP 与 SL → 按止损成交；按屏障价成交（乐观假设）；
- 信号当根不计出场，出场从下一根起判；
- 若信号日 `D` 之前的日线不足（缺 `D-1` 或 C70 缺 `D-2`）→ 跳过该信号；
- 时间屏障 288 根 → 若未触括号，在第 288 根收盘平仓；数据末端未平仓记 `UNRESOLVED`
  并排除统计，单独报告未平仓笔数。

### 2.4 统计方法

| 项 | 取值 |
| --- | --- |
| 样本单位 | 一笔已平仓交易；池化四品种（同品种不重叠，跨品种可重叠） |
| 主统计 | `mean_net`（每笔净收益，名义本金百分比） |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取入场根时间；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean_net <= 0)` |
| 多重检验 | 3 个臂同族；BH-FDR 的 `M` 取台账 `notes-vol-range` distinct `spec_hash` 数（初始 3） |
| 最小样本 | 每臂 `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：入场时间 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每品种 n、`mean_net`、胜率、rate 中位数 |
| 出场分布 | `tp / sl / time` 计数与占比 |
| 描述性 H3 | 窗口内每个 symbol-day 的 `today_range / ATR14_prev`：n、中位数、IQR、落在 [0.5,1.5] 的占比；按品种给出中位数；不参与 Tier |

### 2.5 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean_net <= 0` | `REJECTED`（进 kill list） |
| `mean_net > 0` 且 `ci_low > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中 ≥ 2 个 `mean_net > 0` | `A` |
| `mean_net > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean_net`、`baseline_mean = 0`、`lift = mean_net`、`baseline_n = n`。
- C70/C92 与同框架基线 `fixed_3_3` 的均值差作为**描述性对照**报告；即使相对更好，
  只要自身 `mean_net <= 0` 仍判 `REJECTED`，不得以“比固定 3% 少亏”宣称有效。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。

## 三、功效与局限声明

- C70 的“波动率衰竭”用单日振幅收缩（`range_pct_prev < range_pct_prev2`）操作化；
  “3%～4% 固定止盈”固定取下界 3%（与 C74 一致）；“昨日波动率”用昨日振幅占收盘比。
  其他读法（ATR 衰竭、连续 2 日收缩、固定取 4%）属未检验替代假设，不得看结果后替换。
- C92 用日线 ATR14（Wilder，项目 `atr.atr_series`）占前收盘比；无上下限，极端波动日
  可能给出很大括号，低波动日可能给出小于 14bp 成本的括号，这些都按规则原样执行并报告。
- 对称止损是本预注册的操作化；原文只提止盈率，未规定止损是否同幅。
- 5m `high/low` 判屏障顺序，同根双触发按止损；屏障价成交乐观，未计资金费与冲击成本。
- 单仓、忽略持仓期间信号，是对 C73 加仓的简化；不测分批加仓。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_vol_range_report
```

输出 `.data/trade-review/NOTES_VOL_RANGE.md/.json`、`evidence/notes_vol_range.json`，
并追加 `evidence/trials.jsonl`（family `notes-vol-range`，3 行）。

## 五、冻结参数（指纹计算用）

```json
{
  "version": "notes-vol-range-v1",
  "family": "notes-vol-range",
  "market": "usdm",
  "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
  "interval": "5m",
  "window_start": "2025-02-01T00:00:00+00:00",
  "window_end": "2026-12-18T23:59:59+00:00",
  "entry_signal": "alpha_trend_is_breakout",
  "entry_price": "signal_bar_close",
  "alpha_period": 8,
  "atr_multiple": 1.0,
  "atr_period": 14,
  "time_stop_bars": 288,
  "same_bar_rule": "stop_first",
  "single_position": true,
  "fee_side": 0.0005,
  "slippage_side": 0.0002,
  "cost_round_trip": 0.0014,
  "split_date": "2026-05-01T00:00:00+00:00",
  "block_days": 30,
  "n_boot": 2000,
  "seed": 0,
  "min_samples": 30,
  "arm": "<fixed_3_3 | vol_rule_c70 | atr_rule_c92>",
  "sizing_rule": "<fixed_0.03 | c70_vol_contraction_half_prev_range_else_fixed | c92_prev_atr14_pct>",
  "fallback_tp_pct": 0.03,
  "contraction_rule": "prev_day_range_pct < prev2_day_range_pct"
}
```

## 六、当前状态

- 2026-12-28：口径冻结，3 个指纹已计算；尚未查看任何统计结果。
