# 预注册：交易心得 C34 限价止盈 vs 收盘确认止盈

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-LIMIT-TP-001`
**统计族**：`notes-limit-tp`（预算 10，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C34（“一定要设置限价止盈，加密市场喜欢插针”）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：`97abe4dfe03e5c76`

---

## 一、假设

原文：“一定要设置限价止盈，加密市场喜欢插针”。字面含义：价格会瞬间插到止盈价
又回落，挂限价单能成交，而等确认/市价单会错过。

**H1**：在**同一入场信号、同一 3% 止盈/3% 止损/24h 时间屏障**下，限价止盈臂
（`high ≥ TP` 即成交）的每笔净收益均值 **高于** 收盘确认止盈臂（必须 5m 收盘
越过 TP 才成交）。即 `mean(limit_net - close_net) > 0`。

- 这是两条款式（limit / close）的配对比较，不是两个独立策略；
- 不比较“限价止盈 vs 完全不设止盈”：两者都有止损与时间平仓；
- 3% 止盈/止损沿用 C74 的原文数字，避免在本测试里另挑阈值。

## 二、冻结口径（不得再改）

### 2.1 数据与信号

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按信号根时间） |
| 指标 | `alpha_trend_indicator(df, atr_multiple=1.0, period=8)`，全量历史计算后裁剪窗口 |
| 信号 | 每一根 `is_breakout == True` 的 5m K；方向 `d = sign(trend)`；入场价 = 信号根收盘价 |
| 事件独立性 | **每个信号事件独立评估**，不做单仓阻塞（同一时刻多个信号分别配对）；因此事件在时间上重叠，推断按 2.3 的日聚合处理 |

### 2.2 两条出场路径（同一入场、同一价位）

对每个信号事件，从入场后第 1 根起逐根扫描至多 288 根（24h）：

```
entry = close[signal_bar]
tp_level = entry * (1 + d * 0.03)
sl_level = entry * (1 - d * 0.03)
```

| 路径 | 止损 | 止盈 | 同根冲突 | 时间屏障 |
| --- | --- | --- | --- | --- |
| **limit 臂** | `low ≤ SL`（多）/ `high ≥ SL`（空）触价成交 | `high ≥ TP`（多）/ `low ≤ TP`（空）触价成交 | 同根同时触 SL 与 TP → **按止损** | 第 288 根收盘平仓 |
| **close 臂** | 同 limit（触价成交） | 必须**收盘价**越过 TP：多头 `close ≥ TP`、空头 `close ≤ TP`，按该根收盘价成交 | 同根先判止损 | 第 288 根收盘平仓 |

- 两臂的 `net = d * (exit / entry - 1) - 0.0014`（14bp 往返）；
- 事件必须有完整的 288 根后续 K 线（`signal_idx + 288 < n`），否则整条事件丢弃（两臂同丢）；
- 同一事件在两臂的入场价、SL 价、TP 价、时间屏障完全相同，唯一差别是 **TP 的触发与成交方式**；
- 不模拟排队/部分成交；limit 臂假设 `high/low` 触价即按 `TP` 价全额成交（乐观假设），
  close 臂若跳空越过 TP 按收盘价成交（可能优于 TP 价）。

### 2.3 样本与统计方法

| 项 | 取值 |
| --- | --- |
| 配对单位 | 一个信号事件：`diff_event = limit_net - close_net` |
| 推断单位 | **symbol × UTC 日**：把该品种当日所有完整事件的 `diff` 与两臂净收益取均值，得到一行 `(limit_mean, close_mean, diff_mean)`；无事件的 symbol-day 不进入样本 |
| 主统计 | 池化 `mean(diff_mean)` |
| 辅助报告 | `mean(limit_mean)`、`mean(close_mean)`、两臂 TP/SL/time 出场占比、TP 触发率 |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取 UTC 日 00:00；`n_boot = 2000`，`seed = 0`，对 `diff_mean` 与两臂各给 CI |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(diff_mean) <= 0)` |
| 多重检验 | 主 spec 1 个；`M = max(1, 台账 notes-limit-tp distinct spec 数)` |
| 最小样本 | `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：UTC 日 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每品种 n、`mean(limit_mean)`、`mean(close_mean)`、`mean(diff_mean)` |

### 2.4 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(diff_mean) <= 0` | `REJECTED`（进 kill list） |
| `mean(diff_mean) > 0` 且 `ci_low(diff) > 0` 且 `p_adj < 0.05` 且 train/holdout 的 `mean(diff_mean)` 均 > 0 且 4 品种中 ≥ 2 个 `mean(diff_mean) > 0` | `A` |
| `mean(diff_mean) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(diff_mean)`、`baseline_mean = 0`、`lift = mean(diff_mean)`、
  `baseline_n = n`。
- 即使 `diff` 显著为正，只要 `limit` 臂自身的净均值仍为负，结论必须同时报告
  “限价止盈相对更好”与“整体仍不可交易”，不得用相对优势声称可盈利。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。

## 三、功效与局限声明

- 事件级重叠：同一品种同日可有多个信号事件，配对结果按日聚合后再做 30 日块 bootstrap，
  但日内事件重叠仍会低估不确定性；`n` 为 symbol-day 数，不是信号数。
- limit 臂的“触价即成交”是乐观假设（无排队、无部分成交、无滑点外溢）；若真实成交率
  低于 100%，limit 臂优势会被高估。成本 14bp 已含双边滑点，但不含未成交风险。
- close 臂在跳空越过 TP 时按收盘价成交，价格可能优于 TP，这会让 close 臂占便宜，
  属于对 limit 主张不利的设置。
- 只测 3%/3%/24h 这一组数字；C74/C75 的绝对水平已在 `R-NOTES-BRACKET-001` 判为
  `REJECTED`，本预注册只回答“限价止盈是否优于收盘确认止盈”的相对问题。
- 不测“完全不设止盈”“移动止盈”或其他百分比；不得看结果后改 TP/SL 再宣称通过。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_limit_tp_report
```

输出 `.data/trade-review/NOTES_LIMIT_TP.md/.json`、`evidence/notes_limit_tp.json`，
并追加 `evidence/trials.jsonl`（family `notes-limit-tp`，1 行）。

## 五、冻结参数（指纹计算用）

```json
{
  "version": "notes-limit-tp-v1",
  "family": "notes-limit-tp",
  "arm": "limit_vs_close_confirm_tp",
  "market": "usdm",
  "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
  "interval": "5m",
  "window_start": "2025-02-01T00:00:00+00:00",
  "window_end": "2026-12-18T23:59:59+00:00",
  "signal": "alpha_trend_is_breakout",
  "alpha_period": 8,
  "atr_multiple": 1.0,
  "tp_pct": 0.03,
  "sl_pct": 0.03,
  "time_stop_bars": 288,
  "limit_arm": "tp_fill_on_high_low_touch",
  "market_arm": "tp_fill_on_close_beyond_level",
  "same_bar_rule": "stop_first",
  "sample_unit": "symbol_day_mean_of_signal_diffs",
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
