# 预注册：交易心得 C52 被套时持仓 24 小时后平仓

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-TIME-LOSS-CUT-001`
**统计族**：`notes-time-loss-cut`（预算 10，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C52（“被套时，持仓 24 小时后平仓”）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：`e1ccee8a29addd3a`

---

## 一、假设

原文：“被套时，持仓 24 小时后平仓。”

与 C75（“持仓不超过 24h，无论盈亏必须平仓”）的区别：C52 只处理**被套**（浮亏）的仓位，
盈利仓位允许继续持有。**H1**：在相同入场下，对 24h 仍浮亏的仓位强制平仓，相对
“一直持有到反向 AlphaTrend 翻转”的基准，能提高每笔净收益（`mean(diff) > 0`）。

> 本预注册把 C52 操作化为“24h 浮亏时间止损”覆盖层，基准为“反向翻转才离场”；
> 这是原文未给的基准选择，作为冻结操作化。若基准换法不同，结论可能不同，属未检验替代假设。

## 二、冻结口径（不得再改）

### 2.1 数据与信号

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按信号根时间） |
| 指标 | `alpha_trend_indicator(df, atr_multiple=1.0, period=8)`，全量历史计算后裁剪窗口 |
| 信号事件 | **每一根** `is_breakout == True` 的 5m K（独立事件，不做单仓阻塞，配对比较用同事件） |
| 方向 / 入场 | `d = sign(trend[signal_bar])`；入场价 = 信号根收盘价 |
| 成本 | 单边手续费 5bp + 单边滑点 2bp，往返 14bp（0.0014） |
| 数据末端 | 事件的评估上限 `end = min(i + 8640, n - 1)`（8640 根 ≈ 30 天） |

### 2.2 两条出场路径（同事件配对）

**基准 arm（`hold_to_opposite_flip`）**：

- 从 `j = i+1` 到 `end`，找第一根满足 `is_breakout[j] == True` 且 `sign(trend[j]) == -d`
  的 K（反向翻转），在 `close[j]` 离场；
- 若到 `end` 都没有反向翻转 → 在 `close[end]` 离场（30 天时间上限）；
- `net_base = d * (exit/entry - 1) - 0.0014`。

**C52 arm（`cut_losers_at_24h`）**：

- 先检查 24h 时点 `t = i + 288`（若 `t <= end`）：
  - 若当前**浮亏**：`d * (close[t] - entry) < 0` → 在 `close[t]` 平仓（`reason = time_loss`），结束；
  - 否则（浮盈或平）→ 继续按基准路径持有到反向翻转 / `end`；
- 若 `t > end`（数据末端不足 24h）→ 直接按基准路径；
- `net_cut = d * (exit/entry - 1) - 0.0014`。

- 配对差：`diff_event = net_cut - net_base`；
- 注意：若 24h 时浮亏但之后价格反弹，cut 会锁亏；若继续下跌，cut 避免更深亏损。
  净效果由数据决定，不做方向预判。

### 2.3 样本与统计方法

| 项 | 取值 |
| --- | --- |
| 推断单位 | **symbol × UTC 日**：把该品种当日所有事件的 `net_cut`、`net_base`、`diff_event` 取均值；无事件日不进入样本 |
| 主统计 | 池化 `mean(diff_day)`（C52 − 基准） |
| 辅助报告 | `mean(net_cut_day)`、`mean(net_base_day)`、触发比例（`time_loss` 事件占比）、两臂出场原因分布（flip / time_cap / time_loss） |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取 UTC 日 00:00；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(diff) <= 0)` |
| 多重检验 | 主 spec 1 个；`M = max(1, 台账 notes-time-loss-cut distinct spec 数)` |
| 最小样本 | `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：UTC 日 `< 2026-05-01`；holdout：`>= 2026-05-01`；各报 `mean(diff_day)` |
| 分品种 | 每品种 n 日、`mean(diff_day)`、`mean(net_cut)`、`mean(net_base)`、触发占比 |

### 2.4 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(diff) <= 0` | `REJECTED`（进 kill list） |
| `mean(diff) > 0` 且 `ci_low(diff) > 0` 且 `p_adj < 0.05` 且 train/holdout 的 `mean(diff)` 均 > 0 且 4 品种中 ≥ 2 个 `mean(diff) > 0` | `A` |
| `mean(diff) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(diff_day)`、`baseline_mean = 0`、`lift = mean(diff_day)`、
  `baseline_n = n`。
- **相对优势不等于可交易**：即使 `diff` 显著为正，若 C52 臂绝对净均值仍为负，
  只能说明“相对少亏”，不得写成可交易策略；报告必须同时给出两臂绝对均值。

## 三、功效与局限声明

- 基准“持有到反向翻转”是原文未指定的冻结选择；换成固定 24h 或 SAR 翻转结果会不同。
- 24h 时点按入场根起第 288 根收盘计；浮亏判定只用价格（不含成本）；成本对两臂相同。
- 事件独立评估、可重叠，按 symbol-day 聚合后做 30 日块 bootstrap，仍可能低估不确定性。
- 最长评估 30 天是人为上限，防止极端长持占用样本；绝大多数事件在数小时内反向翻转。
- 未计资金费；多空对称，成本按单笔扣；不做加仓。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_time_loss_cut_report
```

输出 `.data/trade-review/NOTES_TIME_LOSS_CUT.md/.json`、`evidence/notes_time_loss_cut.json`，
并追加 `evidence/trials.jsonl`（family `notes-time-loss-cut`，1 行）。

## 五、冻结参数（指纹计算用）

```json
{
  "version": "notes-time-loss-cut-v1",
  "family": "notes-time-loss-cut",
  "arm": "cut_losers_at_24h",
  "market": "usdm",
  "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
  "interval": "5m",
  "window_start": "2025-02-01T00:00:00+00:00",
  "window_end": "2026-12-18T23:59:59+00:00",
  "entry_signal": "alpha_trend_is_breakout",
  "entry_price": "signal_bar_close",
  "base_exit": "opposite_is_breakout_flip_at_close",
  "time_cut_bars": 288,
  "cut_condition": "mark_to_market_underwater_at_time_cut",
  "max_eval_bars": 8640,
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

## 六、当前状态

- 2026-12-28：口径冻结，指纹已计算；尚未查看任何统计结果。
