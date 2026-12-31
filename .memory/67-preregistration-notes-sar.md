# 预注册：交易心得 C07–C10 AlphaValue + SAR 进出场

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-SAR-001`
**统计族**：`notes-sar`（预算 20，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C07、C08、C09、C10
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | 入场 | 出场 | `spec_hash` |
| --- | --- | --- | --- |
| `alpha_break_plain` | C07 | 纯 SAR 反转离场 | `d8ac83270c703608` |
| `alpha_break_doc_exit` | C07 | C09+C10 规则 | `04f3df0b07f461d3` |
| `sar_break_plain` | C08 | 纯 SAR 反转离场 | `539ebb5570424448` |
| `sar_break_doc_exit` | C08 | C09+C10 规则 | `b722eaa3a27cf731` |

指纹为各自冻结 JSON 规范化后的 SHA-256 前 16 位；任一参数改动都会产生新指纹并计入新的 `M`。

---

## 一、假设

原文：

- C07：“AlphaValue 突破，SAR 在方向上支持” → 入场
- C08：“SAR 突破，AlphaValue 在方向上支持” → 入场
- C09：“SAR 反转，AlphaValue 平台相较于入场价处于盈利状态，那么不退出，使用 AlphaValue 作为止盈价格”
- C10：“SAR 反转，且符合入场时机[2]，退出”

冻结成 2×2 臂（入场规则 × 出场规则），各自独立判定：

**H1**：C07 入场规则在扣除 14bp 后每笔净期望 > 0。
**H2**：C08 入场规则在扣除 14bp 后每笔净期望 > 0。
**H3**：在相同入场下，C09+C10 组合出场规则的净期望高于“遇到 SAR 反转就离场”的朴素出场。

> C09/C10 的增量用同入场对的 `doc_exit - plain` 差值描述；Tier 仍按每个臂自身
> 的 `mean_net` 判定。不得因为某个臂 Tier 高就把另一个入场规则也说成有效。

## 二、冻结口径（不得再改）

### 2.1 共同口径

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按信号根时间） |
| 数据 | `.data/klines/usdm/{symbol}_5m.parquet`，2026-12-28 快照；用全量缓存算指标后裁剪窗口 |
| AlphaTrend | 项目 `alpha_trend_indicator(df, atr_multiple=1.0, period=8)`，输出 `alpha_value / trend / is_breakout` |
| SAR | 见 2.2 的自实现 Wilder Parabolic SAR |
| 成本 | 单边手续费 5bp + 单边滑点 2bp，往返 14bp（0.0014），每笔扣一次 |
| 资金费 | 不计入 |
| 仓位 | 单仓（每个品种同时最多 1 笔），持仓期间信号忽略 |
| 时间上限 | 所有臂最长持有 **288 根（24h）**；到点按当根收盘平仓（与 C75 一致，用于封顶和可比） |
| 入场价 | 信号根**收盘价**；信号当根不判出场，出场从下一根起判 |
| 同根冲突 | 出场判定顺序：AlphaValue 目标触达 → SAR 反转/C09/C10 → 时间平仓；同一根若目标触达，按目标价成交（见 2.4 成交价） |

### 2.2 Parabolic SAR（Wilder，自实现，参数冻结）

参数：`step = 0.02`，`max = 0.2`。输入 `high / low / close`。

```
初始（i=0）：
  trend = +1 if close[1] >= close[0] else -1
  sar = low[0] if trend == +1 else high[0]
  ep  = high[0] if trend == +1 else low[0]
  af  = 0.02
  sar_out[0] = sar；dir[0] = trend

对 i = 1 .. n-1：
  sar = sar_out[i-1] + af * (ep - sar_out[i-1])
  若 trend == +1：
      sar = min(sar, low[i-1])；若 i >= 2：sar = min(sar, low[i-2])
      若 low[i] < sar：trend = -1；sar = ep；ep = low[i]；af = 0.02
      否则：若 high[i] > ep：ep = high[i]；af = min(0.2, af + 0.02)
  否则（trend == -1）：
      sar = max(sar, high[i-1])；若 i >= 2：sar = max(sar, high[i-2])
      若 high[i] > sar：trend = +1；sar = ep；ep = high[i]；af = 0.02
      否则：若 low[i] < ep：ep = low[i]；af = min(0.2, af + 0.02)
  sar_out[i] = sar；dir[i] = trend
```

- `SAR 反转` 定义：`dir[i] != dir[i-1]`。
- “SAR 在方向上支持”：多头 `dir[i] == +1`，空头 `dir[i] == -1`。

### 2.3 两个入场规则

设 `alpha[i]` 为 AlphaTrend 的 `alpha_value`，要求 `alpha[i]` 与 `alpha[i-1]` 均非 NaN。

**C07 `alpha_break_sar_ok`**（AlphaValue 突破 + SAR 支持）：

```
多头：close[i] > alpha[i] 且 close[i-1] <= alpha[i-1] 且 dir[i] == +1 → 做多
空头：close[i] < alpha[i] 且 close[i-1] >= alpha[i-1] 且 dir[i] == -1 → 做空
```

**C08 `sar_break_alpha_ok`**（SAR 突破 + AlphaValue 支持）：

```
多头：dir[i] != dir[i-1] 且 dir[i] == +1 且 close[i] > alpha[i] → 做多
空头：dir[i] != dir[i-1] 且 dir[i] == -1 且 close[i] < alpha[i] → 做空
```

- 入场价 = `close[i]`；单仓，持仓期间不接新信号；同根若刚平仓不立即反手（当根不再入场）。

### 2.4 两种出场规则

**`plain_sar_flip`**（对照，C10 的简化版）：

- 持仓期间，当 `dir[i] != dir[i-1]` 且 `dir[i] == -direction`（SAR 反向反转）→
  在 `close[i]` 平仓；
- 或持有满 288 根 → 在 `close[i]` 平仓。

**`doc_c09_c10`**（原文规则，状态机）：

持仓期间每根 `i`：

1. 若处于 `alpha_target` 模式：设目标价 `target`（进入该模式时锁定当时的 `alpha_value`）：
   - 多头：若 `low[i] <= target` → 成交价 `min(open[i], target)` 平仓；
   - 空头：若 `high[i] >= target` → 成交价 `max(open[i], target)` 平仓；
   - 未触达则继续持有；到 288 根仍未触达 → `close[i]` 平仓。
2. 否则（普通模式），若 SAR 反向反转（`dir[i] != dir[i-1]` 且 `dir[i] == -direction`）：
   - **C10 条件**：当根同时满足新方向的 C08 条件（`close[i] > alpha[i]` 当 `dir[i]=+1`；
     `close[i] < alpha[i]` 当 `dir[i]=-1`）→ 在 `close[i]` 平仓；
   - **C09 条件**：否则若 `alpha[i]` 相对入场价处于盈利（多头 `alpha[i] > entry`；
     空头 `alpha[i] < entry`）→ **不退出**，进入 `alpha_target` 模式，`target = alpha[i]`
     （从下一根开始检查是否触达）；
   - 都不满足 → 在 `close[i]` 平仓。
3. 任何模式持有满 288 根 → 在 `close[i]` 平仓。

- `alpha_target` 模式下，目标价固定为进入该模式那根的 `alpha_value`，不随后续 `alpha`
  移动；若在目标触达前又出现 SAR 反向反转，仍按目标模式处理（不再重新评估 C10）。
- C09 的“AlphaValue 平台”按 `alpha_value` 水平解释（原文未给平台公式）；这是本预注册
  的冻结操作化，不改口径。

### 2.5 统计方法

| 项 | 取值 |
| --- | --- |
| 样本单位 | 一笔已平仓交易，池化四品种；同品种不重叠，跨品种可重叠 |
| 主统计 | 每笔净收益均值 `mean_net`（名义本金百分比） |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取入场根时间；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(net) <= 0)` |
| 多重检验 | 4 个臂同族；BH-FDR 的 `M` 取台账 `notes-sar` distinct `spec_hash` 数（初始 4） |
| 最小样本 | 每臂 `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：入场时间 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每品种 n、`mean_net`、胜率 |
| 出场分布 | `sar_flip / alpha_target / time` 计数与占比 |
| 增量检验 | 同入场下 `doc_exit` 与 `plain` 的 `mean_net` 差（描述性），不单独定 Tier |

### 2.6 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean_net <= 0` | `REJECTED`（进 kill list） |
| `mean_net > 0` 且 `ci_low > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中 ≥ 2 个 `mean_net > 0` | `A` |
| `mean_net > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean_net`、`baseline_mean = 0`、`lift = mean_net`、`baseline_n = n`。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。

## 三、功效与局限声明

- SAR 与 AlphaTrend 都是滞后指标：信号在收盘才确认，入场按信号根收盘价；若真实成交在
  下一根开盘，结果可能不同，本预注册不模拟开盘滑点。
- C09 的“AlphaValue 平台”原文没有给出数学定义，本预注册用 `alpha_value` 水平操作化；
  若其他读法（例如平台=一段时间的均值）结果不同，属于未检验的替代假设。
- 单一仓位、最长 24h 是为封顶与可比而作的设计选择，不代表原策略允许无限持有或加仓。
- 5m 全量数据每品种 20 万根（约 2025-01 起），窗口固定在 2025-02→2026-12；不外推。
- C09/C10 与 C07/C08 存在组合效应，2×2 四臂已覆盖主要读法；不得在看过结果后改 SAR
  参数（0.02/0.2）或改“平台”定义再宣称通过。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_sar_report
```

输出 `.data/trade-review/NOTES_SAR.md/.json`、`evidence/notes_sar.json`，
并追加 `evidence/trials.jsonl`（family `notes-sar`）。

## 五、冻结参数（指纹计算用）

```json
{
  "version": "notes-sar-v1",
  "family": "notes-sar",
  "market": "usdm",
  "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
  "interval": "5m",
  "window_start": "2025-02-01T00:00:00+00:00",
  "window_end": "2026-12-18T23:59:59+00:00",
  "alpha_period": 8,
  "atr_multiple": 1.0,
  "sar_step": 0.02,
  "sar_max": 0.2,
  "entry_price": "signal_bar_close",
  "single_position": true,
  "max_hold_bars": 288,
  "fee_side": 0.0005,
  "slippage_side": 0.0002,
  "cost_round_trip": 0.0014,
  "split_date": "2026-05-01T00:00:00+00:00",
  "block_days": 30,
  "n_boot": 2000,
  "seed": 0,
  "min_samples": 30,
  "arm": "<alpha_break_plain | alpha_break_doc_exit | sar_break_plain | sar_break_doc_exit>",
  "entry_rule": "<alpha_break_sar_ok | sar_break_alpha_ok>",
  "exit_rule": "<plain_sar_flip | doc_c09_c10>"
}
```

## 六、当前状态

- 2026-12-28：口径冻结，指纹已计算；尚未查看任何交易统计。
