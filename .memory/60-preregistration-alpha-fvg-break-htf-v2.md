# 预注册：AlphaTrend FVG 破线反转 + HTF 趋势过滤 v2

**冻结时间**：2026-12-19
**规则指纹**：`27f5d4ee4c659729`（冻结规则与参数集合的 SHA-256 前 16 位；任何规则或参数改动都会改变指纹，旧指纹作废）
**假设编号**：`H-ALPHA-FVG-BREAK-001`
**对应模块**：`strategy/builtins/alpha_fvg_break.py`（升级至 v2.0.0：`align_htf_trend` + HTF 过滤）
**状态**：已实现，未运行回测
**前序版本**：`.memory/59-preregistration-alpha-fvg-break.md`（v1.0.0，无 HTF 过滤；规则冻结但已被本版本取代）

---

## 一、假设

> 在 v1（看多段内看跌 FVG + 收盘跌破 `alpha_value` 做空；看空段镜像做多）之上，
> 增加上位周期 AlphaTrend 趋势作为方向许可：HTF 看空只做空、HTF 看多只做多。
> 即顺 HTF 大势、逆 LTF 回调破线入场，净期望 > 0。

明确**不**检验：其他 HTF 指标/结构（EMA、Zigzag、SMC）、HTF 翻转离场、其他 FVG 定义、
其他止损/止盈、加仓、分批出场。

## 二、冻结规则（不得再改）

### 2.1 LTF 规则（继承 v1，不变）

- 指标：`alpha_trend_indicator(period=atr_period, atr_multiple=atr_multiple)`，默认
  `atr_period=8`、`atr_multiple=1.0`；看多段 `trend > 0`，看空段 `trend < 0`；
  翻转根 `is_breakout=True`。
- FVG（沿用项目设定）：三根 K 线无重叠缺口；看涨 `low[i] > high[i-2]`，看跌
  `high[i] < low[i-2]`；最小缺口 `height >= min_gap_atr × ATR[i]`，默认 `min_gap_atr=0.25`；
  收盘越过远端失效；年龄上限 `max_age_bars=1`（缓冲窗口 ±1 根）。
- 破线事件（收盘突破）：做空 = `trend[b] > 0` 且 `close[b] < alpha[b]` 且
  `close[b-1] >= alpha[b-1]`；做多 = `trend[b] < 0` 且 `close[b] > alpha[b]` 且
  `close[b-1] <= alpha[b-1]`；要求 alpha 有限。
- 入场（1 根缓冲）：反向 FVG 形成根 `f ∈ {b-1, b, b+1}`，且在信号根
  `s = max(b, f)` 仍有效（`f <= s < expires_index`）；在 `s` 收盘入场。
- 止损：做空 `max(high[leg_start..s])`，`leg_start` = 不晚于破线根 b 的最近一次
  看多翻转根；做多镜像 `min(low[leg_start..s])`；精确段极值、含入场根、无缓冲；
  不在入场价正确一侧则跳过。
- 离场：做空 `is_breakout & trend > 0` 收盘；做多 `is_breakout & trend < 0` 收盘；
  无固定止盈、无时间屏障、无移动止损；`exit_mode=hybrid`，同根止损优先。
- 持仓：`INDEPENDENT` + `DROP`，`max_concurrent=2`、`max_per_direction=1`
  （最多 1 多 + 1 空，可同时在场）；同方向已有持仓时新信号忽略。

### 2.2 HTF 趋势过滤（v2 新增，强制开启）

- HTF 指标：`alpha_trend_indicator(period=atr_period, atr_multiple=atr_multiple)`，
  与 LTF 共用同一套 `atr_period` / `atr_multiple`；只取 `trend` 的符号。
- 因果对齐：对 LTF 信号根 `s`，使用**收盘时刻严格早于** `s` 收盘时刻的最后一根已收盘
  HTF bar 的 `trend` 符号；与 `analysis/fvg.py::map_ltf_to_htf_bar` 同口径（HTF 与
  LTF 同刻收盘时该 HTF 不可用）。各 bar 收盘时刻 = 下一根 bar 开盘时刻（末根按最小
  时间间隔外推，保证日历周期也正确）。
- 方向许可（在信号根 `s` 判定）：
  - HTF `trend > 0`（HTF 看多）→ 只保留多单，屏蔽空单；
  - HTF `trend < 0`（HTF 看空）→ 只保留空单，屏蔽多单；
  - HTF `trend == 0`（预热/无方向/尚无已收盘 HTF bar）→ 多空都不允许。
- 被屏蔽的入场同时清空 `stop`（置 NaN）。
- 同根原始多空候选同时成立时，按 HTF 符号只保留允许方向；`trend == 0` 则整根无入场
  （v1 的「无过滤同根冲突整根放弃」规则在 v2 下由 HTF 单值方向自然取代）。
- **只过滤入场**：不改止损、离场、并发；持仓期间 HTF 翻转不提前平仓。
- HTF 周期选择：参数 `htf_minutes`，默认 `0`（自动上一级），可手动配置（5–1440，
  须大于执行周期）；自动映射沿用项目现有口径：1m→5m、5m→15m、15m→1h、1h→4h，
  其余执行周期需显式指定 `htf_minutes`。

### 2.3 参数与周期

- 参数：`atr_period=8`（2–50）、`atr_multiple=1.0`（0.2–5.0）、
  `min_gap_atr=0.25`（0–2.0）、`htf_minutes=0`（0–1440，0=自动）。
- 周期：项目全部官方周期 `SUPPORTED_INTERVALS`
  （1m/3m/5m/15m/30m/1h/2h/4h/6h/8h/12h/1d/3d/1w/1M）；`requires_htf=True`。

## 三、验证计划（首次运行前不得调参）

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 | Binance USDT 永续（`Market.USDM`）8 majors：BTC / ETH / SOL / BNB / XRP / DOGE / ADA / LINK |
| 周期 | 1h 与 4h 为主检验（1h 默认 HTF=4h；4h 显式 `htf_minutes=1440`）；1m/5m 仅作成本披露 |
| 成本 | 单边手续费 0.05% + 滑点 0.02%，往返 14bp |
| 窗口 | 缓存内全部可用历史，按时间 70% train / 30% holdout |
| 仓位 | 固定 1 单位名义，算术加总，不复利 |

判据（事先写死）：holdout `n ≥ 200`；净均值（全样本有止损统一用 R 口径）> 0；
块重采样 95% CI 下界 > 0；跨品种广度 ≥ 5/8 为正；train/holdout 同号。
任一不满足 → 否决，写研究日志，不调参重开。

## 四、禁止事项（改了即违规，需新版本号）

1. 看到结果后改 HTF 过滤方向（同向 → 反向）、HTF 周期、自动映射或 `trend == 0` 处理；
2. 改成 HTF 翻转提前平仓或加 HTF 止损/止盈；
3. 改 FVG 缓冲窗口（±1）、最小缺口、失效规则或方向匹配；
4. 改止损定义（段极值 → ATR/固定百分比/FVG 远端）或加缓冲、移动止损；
5. 改离场（下一次反向翻转 → 固定 R / 时间屏障 / 反向 FVG）；
6. 改并发约束（1 多 + 1 空）或改回多空互斥；
7. 改周期、品种池、窗口或成本后仍沿用同一指纹；
8. 在已有样本上调 `atr_period` / `atr_multiple` / `min_gap_atr` / `htf_minutes`。

## 五、当前状态

- **2026-12-19**：策略升级至 v2.0.0（`alpha_fvg_break`），已实现 HTF 趋势过滤。
- **2026-12-19**：按用户指定跑了 5m 执行 + 1d HTF 的**探索性**回测（8 主流 + 8 低
  市值、14bp、1 天块 bootstrap）：主流 −0.277R（n=23,333）、低市值 −0.171R
  （n=19,909），16/16 品种全负 → NO EDGE；报告
  `.data/trade-review/ALPHA_FVG_BREAK_5M_1D.md/.json`，研究日志
  `R-ALPHA-FVG-BREAK-5M1D-001`。该结果不替代本预注册的 1h/4h 主检验，
  **主检验仍未运行**，冻结规则未改。
