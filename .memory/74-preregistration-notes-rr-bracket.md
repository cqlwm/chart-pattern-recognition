# 预注册：交易心得 C90 极值盈亏比 > 5 + 单笔风险 1%

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-RR-BRACKET-001`
**统计族**：`notes-rr-bracket`（预算 10，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C90（“极值盈亏比 > 5；亏损金额等于本金的 1%”）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：`ce5a3992ba01193f`

---

## 一、假设

原文（“编写计划 / 开仓理由 / 极值盈亏比 > 5 / 亏损金额等于本金的 1%”）：

**H1**：以 5m AlphaTrend 翻转为入场，把风险单位设为 1×ATR14、目标设为 5×ATR14
（盈亏比恰为 5，取“> 5”的下界），持有上限 24h，扣除 14bp 后每笔**以 R 计**的净期望 > 0。

- “极值”原文未给定义；本预注册用 **ATR 倍数极值**（TP = 5×ATR、SL = 1×ATR）作为冻结
  操作化，不采用结构高低点/斐波等替代定义；替代定义未检验，不得看结果后替换。
- “亏损金额 = 本金的 1%”是仓位规则：按 1 ATR 止损距离换算名义仓位，使每笔最大亏损
  = 1% 本金；它只把每笔 R 收益乘以 1% 缩放，不改变 R 期望本身。因此主检验在 R 维度进行，
  1% 风险的资金曲线作为描述性结果报告。

## 二、冻结口径（不得再改）

### 2.1 数据与入场

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按信号根时间） |
| 数据 | `.data/klines/usdm/{symbol}_5m.parquet`，2026-12-28 快照；指标用全量缓存计算后裁剪窗口 |
| 指标 | `alpha_trend_indicator(atr_multiple=1.0, period=8)`；ATR14 用 `atr.atr_series(high, low, close, 14)`（Wilder） |
| 入场 | 5m `is_breakout == True` 且 ATR14 非 NaN 的信号根；方向 `sign(trend)`；入场价 = 信号根收盘 |
| 仓位 | 单仓（每品种同时最多 1 笔），持仓期间信号忽略，出场当根不反手 |
| 数据末端 | 入场后不足 288 根的事件无法完成时间屏障 → 记 `UNRESOLVED`，排除统计 |

### 2.2 R 单位括号

```
R_price        = ATR14[signal_bar]
stop_dist      = 1.0 * R_price
target_dist    = 5.0 * R_price
多头：stop = entry - stop_dist；target = entry + target_dist
空头：stop = entry + stop_dist；target = entry - target_dist
```

- 从入场后第 1 根起逐根判定，按 `high/low` 触价成交；
- 同根同时触及 target 与 stop → **按 stop 成交**（保守）；
- 按屏障价成交（乐观假设）；
- 时间屏障：入场后第 288 根（24h）收盘价平仓；
- 毛 R：`r_gross = d * (exit - entry) / R_price`；
- 成本 R：`cost_r = (entry * 0.0014) / R_price`；
- 净 R：`r_net = r_gross - cost_r`；
- 资金费不计。

> R_price 为入场时已收盘信号的 ATR14，属因果可得。

### 2.3 统计方法

| 项 | 取值 |
| --- | --- |
| 样本单位 | 一笔已平仓交易；池化四品种（同品种不重叠，跨品种可重叠） |
| 主统计 | `mean(r_net)`（以 R 计） |
| 分布 | n、均值、中位数、胜率（`r_net > 0`）、target 命中率 / stop 率 / time 率 |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取入场根时间；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(r_net) <= 0)` |
| 多重检验 | 主 spec 1 个；`M = max(1, 台账 notes-rr-bracket distinct spec 数)` |
| 最小样本 | `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：入场时间 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每品种 n、`mean(r_net)`、胜率、exit 分布 |
| 辅助统计 | `cost_r` 中位数、`ATR14/price` 中位数、平均持有根数 |

### 2.4 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(r_net) <= 0` | `REJECTED`（进 kill list） |
| `mean(r_net) > 0` 且 `ci_low > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中 ≥ 2 个 `mean(r_net) > 0` | `A` |
| `mean(r_net) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(r_net)`、`baseline_mean = 0`、`lift = mean(r_net)`、`baseline_n = n`。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。

## 三、1% 风险资金曲线（描述性，不参与 Tier）

- 每个品种按时间顺序串行交易（单仓天然不重叠）；初始权益 1.0；
- 每笔权益变化：`equity *= (1 + 0.01 * r_net)`（风险 1% 本金、不含复利加仓之外的杠杆调整）；
- 报告每品种最终倍数、最大回撤、最差单笔 `r_net`；
- 说明：若 `mean(r_net) <= 0`，1% 规则只是减缓亏损速度，不会改变方向；
  不得把“最大回撤只有 x%”解读为规则有效。

## 四、局限

- “极值盈亏比 > 5”用固定 5×ATR 目标操作化，目标在 24h 内触及概率天然低；
  5:1 的盈亏比要求高胜率之外的极端赔率，本测试用屏障模型近似。
- “极值”未用结构高低点/前高前低定义；不同定义结果不同，属未检验替代假设。
- 5m `high/low` 判序、同根止损优先、屏障价成交；未模拟跳空与滑点超 2bp 的部分。
- 未计资金费；未测分批建仓或移动止损；单仓阻塞信号。
- ATR14 对 5m 很敏感；信号拥挤时样本量下降。

## 五、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_rr_bracket_report
```

输出 `.data/trade-review/NOTES_RR_BRACKET.md/.json`、`evidence/notes_rr_bracket.json`，
并追加 `evidence/trials.jsonl`（family `notes-rr-bracket`，1 行）。

## 六、冻结参数（指纹计算用）

```json
{
  "version": "notes-rr-bracket-v1",
  "family": "notes-rr-bracket",
  "arm": "rr5_atr_bracket_1pct_risk",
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
  "risk_atr": 1.0,
  "target_r": 5.0,
  "time_stop_bars": 288,
  "same_bar_rule": "stop_first",
  "single_position": true,
  "risk_per_trade": 0.01,
  "fee_side": 0.0005,
  "slippage_side": 0.0002,
  "cost_round_trip": 0.0014,
  "split_date": "2026-05-01T00:00:00+00:00",
  "block_days": 30,
  "n_boot": 2000,
  "seed": 0,
  "min_samples": 30
}
```

## 七、当前状态

- 2026-12-28：口径冻结，指纹已计算；尚未查看任何统计结果。
