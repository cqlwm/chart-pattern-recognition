# 预注册：交易心得 C95 / C96 高时间框架 FVG / OB 与低时间框架 OB 共振

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-FVG-OB-001`
**统计族**：`notes-fvg-ob-resonance`（预算 15，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C95、C96
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | 过滤 | `spec_hash` |
| --- | --- | --- |
| `ltf_ob_all` | 无（基线：全部 LTF OB 触发） | `510550f9bb79dae6` |
| `c95_htf_fvg_ltf_ob` | 有效 4h FVG 同向且与 LTF OB 区间重叠 | `64689ff79f561282` |
| `c96_htf_ob_ltf_ob` | 有效 4h OB 同向且与 LTF OB 区间重叠 | `3f38e62970704851` |

---

## 一、假设与原文

- C95：“FVG 共振：高时间框架 FVG 与低时间框架 OB 共振”
- C96：“OB 共振：高时间框架 OB 与低时间框架 OB 共振”

**H1（C95）**：当 1h 的订单块（LTF OB）触发时，若该 OB 区间与一个**仍有效、同方向**
的 4h FVG 区间重叠（共振），按触发根收盘入场、1h 反向翻转或 24h 离场，扣除 14bp 后净期望 > 0。
**H2（C96）**：把 4h FVG 换为**仍有效、同方向**的 4h OB 区间，其余相同。

`ltf_ob_all` 为同入场、同出场、无 HTF 过滤的全量 LTF OB 基线，用于对照（不是新主张）。

## 二、冻结检测口径（不得再改）

### 2.1 数据

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 | USDM；BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | **HTF = 4h，LTF = 1h**（不使用 5m/15m；其他周期组合未检验） |
| 窗口 | LTF OB 触发时间 ∈ [2025-02-01 00:00, 2026-12-19 00:00) UTC |
| 数据 | `.data/klines/usdm/{symbol}_{1h,4h}.parquet`，2026-12-28 快照 |
| ATR | `atr.atr_series(high, low, close, 14)`（Wilder，全量缓存计算） |
| 成本 | 14bp 往返/笔；资金费不计 |

### 2.2 FVG 检测（HTF 4h）——冻结为项目已有实现

- 调用：`analysis.fvg.detect_fvgs(high4, low4, close4, atr4, min_gap_atr=0.25, max_age_bars=100)`
- 三根 K 线无重叠缺口；看涨 `low[i] > high[i-2]`、区间 `[high[i-2], low[i]]`；看跌
  `high[i] < low[i-2]`、区间 `[high[i], low[i-2]]`；最小高度 `0.25 × ATR14`；
  失效 = 形成后首个 4h 收盘越过缺口远端；最大年龄 100 根 4h。
- 一个 4h FVG 在 LTF 时刻 `t` **有效**当且仅当
  `t4[formed_index] + 14400 <= t < t4[expires_index] + 14400`（当 `expires_index == n4` 则无上界）；
  方向 = `FvgSide`（看涨 +1 / 看跌 −1）。

### 2.3 订单块检测（4h 与 1h）——冻结为项目已有实现

- 调用：`analysis.order_block.detect_order_block_events(frame, atr, symbol=..., interval=..., spec=DEFAULT_ORDER_BLOCK_SPEC)`
- 规格：`smc-ob-v1`（`DEFAULT_ORDER_BLOCK_SPEC` 的 `swing / min_leg_atr=1.0 / max_retest_bars=60 / min_rr=1.5 / target_rule=POOL / max_hold_bars=200` 等全部沿用，不改任何字段）；
- 只取 `event.block`（`control` 同色对照忽略）；每个 block 的区间 = `[zone_low, zone_high]`，方向 = `direction`（+1 看涨 / −1 看跌），触发根 = `trigger_index`、触发时间 = `trigger_time`。

**4h OB 在 LTF 时刻 `t` 的“有效”定义**（用于 C96）：

- 起点：`avail = t4[break_index] + 14400`（突破根收盘后可用）；
- 终点：`expiry = min(first_invalid_time, t4[min(break_index + 100, n4-1)] + 14400)`；
  其中 `first_invalid_time` = `break_index` 之后首个 4h 收盘跌破 `zone_low`（看涨）或
  升破 `zone_high`（看跌）的根 `j` 的 `t4[j] + 14400`；没有则取 +∞；
- 有效区间：`avail <= t < expiry`（若 `expiry <= avail` 则该 zone 不活跃）；
- 与 LTF OB 共振判定：方向相同且 `zone_low_h <= zone_high_l` 且 `zone_low_l <= zone_high_h`
  （闭区间重叠，允许边界接触）。

**1h OB 事件（LTF）**：

- 对 1h 全量缓存调用 `detect_order_block_events`；保留 `trigger_time ∈ 窗口` 的 `block`；
- 入场价 = 1h `trigger_index` 根的收盘价；方向 = `block.direction`；
- 共振判定时刻 `t = trigger_time`；C95 要求存在至少一个有效 4h FVG（同向、与 1h OB 区间闭区间重叠）；
  C96 要求存在至少一个有效 4h OB（同向、闭区间重叠）。

### 2.4 出场与单仓

- 单仓（每品种同时最多 1 笔）；1h OB 事件按 `trigger_index` 升序处理，持仓期间事件忽略；
  出场当根不反手（`free_idx = exit_idx + 1`）；
- 出场：从入场后下一根 1h K 起，首个 `sign(trend_1h[j]) != direction` 的根在 `close[j]` 平仓
  （`flip`）；若直到入场后第 24 根（24h）都无反向翻转 → 在第 24 根收盘平仓（`time_cap`）；
  数据末端不足 24 根且无翻转 → `UNRESOLVED`，排除并计数；
- `net = direction * (exit / entry - 1) - 0.0014`。

### 2.5 统计与判定

| 项 | 取值 |
| --- | --- |
| 样本单位 | 一笔已平仓交易；池化四品种（同品种不重叠，跨品种可重叠） |
| 主统计 | `mean(net)`（每个臂分别） |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取入场时间；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(net) <= 0)` |
| 多重检验 | 3 个臂同族；BH-FDR `M = max(3, 台账 notes-fvg-ob-resonance distinct spec 数)` |
| 最小样本 | 每臂 `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：入场时间 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每品种 n、`mean(net)`、胜率、exit 分布 |
| 漏斗 | 1h OB 事件总数（全量/窗口内）、各臂保留事件数、含共振/不含共振、按品种 |

Tier（对每个臂分别判定）：

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(net) <= 0` | `REJECTED`（进 kill list） |
| `mean(net) > 0` 且 `ci_low > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中 ≥ 2 个 `mean(net) > 0` | `A` |
| `mean(net) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(net)`、`baseline_mean = 0`、`lift = mean(net)`、`baseline_n = n`。
- C95/C96 的结论以共振臂自身的绝对净期望为准；`ltf_ob_all` 只作对照；
  共振臂即使 Tier 高，也不得在共振频率过低（n<30）时下结论。

## 三、局限

- FVG/OB 完全沿用项目已有实现（`fvg.py` / `order_block.py` `smc-ob-v1`），未新写检测器；
  其内部参数（如 swing 规格、`min_leg_atr`、`max_retest_bars` 等）随 `DEFAULT_ORDER_BLOCK_SPEC` 冻结；
- HTF=4h / LTF=1h 是选择的组合；4h+5m、1d+4h 等未检验；
- 1h OB 事件来自检测器的“触发根”（回踩），不是首次触及区间；不同 LTF OB 定义结果可能不同；
- HTF OB 的“可用时点”取突破根收盘、有效期 100 根或首次收盘失效；更保守/宽松口径未检验；
- 1h 数据 SOL/DOGE 自 2025-01 起、BTC 自 2024-08 起、ETH 自 2021 起；窗口 2025-02 起对均足够预热；
- 单仓、24h 上限、1h AlphaTrend 反向出场为冻结选择；未计资金费；样本期 2025–2026 不外推。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_fvg_ob_report
```

输出 `.data/trade-review/NOTES_FVG_OB.md/.json`、`evidence/notes_fvg_ob.json`，
并追加 `evidence/trials.jsonl`（family `notes-fvg-ob-resonance`，3 行）。

## 五、当前状态

- 2026-12-28：口径冻结，3 个指纹已计算；尚未查看任何收益统计。
