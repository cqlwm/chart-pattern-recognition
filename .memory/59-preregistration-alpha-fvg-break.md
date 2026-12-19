# 预注册：AlphaTrend FVG 破线反转 v1

**冻结时间**：2026-12-19
**规则指纹**：`2948f9ddd61828f9`（冻结规则与参数集合的 SHA-256 前 16 位；任何规则或参数改动都会改变指纹，旧指纹作废）
**假设编号**：`H-ALPHA-FVG-BREAK-001`
**对应模块**：`strategy/contracts.py`（`SignalFrame.max_per_direction`）、`strategy/engine.py`（同方向并发上限）、`strategy/builtins/alpha_fvg_break.py`（新增）、`strategy/registry.py`（注册）
**状态**：v1.0.0 已被 v2.0.0 取代（新增 HTF 趋势过滤，见 `.memory/60-preregistration-alpha-fvg-break-htf-v2.md`）；本文件保留 v1 冻结规则历史，不再作为当前策略口径

---

## 一、假设

> AlphaTrend 看多段内出现看跌 FVG 且收盘跌破 `alpha_value`（看空段内出现看涨 FVG
> 且收盘升破 `alpha_value`），说明当前趋势的棘轮线被反向缺口破坏；逆当前趋势开仓、
> 止损放在当前趋势段极值、持有到 AlphaTrend 下一次反向翻转，净期望 > 0。

明确**不**检验：其他 FVG 定义（HTF FVG、不同失效规则）、其他指标过滤、移动止损、
固定止盈、时间屏障、加仓、分批出场。

## 二、冻结规则（不得再改）

### 2.1 指标与状态

- 指标：`alpha_trend_indicator(period=atr_period, atr_multiple=atr_multiple)`，
  默认 `atr_period=8`、`atr_multiple=1.0`。
- 看多段 `trend > 0`，看空段 `trend < 0`；翻转根 `is_breakout=True`：
  看多翻转 = `is_breakout & trend > 0`，看空翻转 = `is_breakout & trend < 0`。
- 段起点 = 最近一次同向翻转根（含）。

### 2.2 FVG（沿用项目设定）

- 三根 K 线无重叠缺口：看涨 `low[i] > high[i-2]`，区间 `[high[i-2], low[i]]`；
  看跌 `high[i] < low[i-2]`，区间 `[high[i], low[i-2]]`。
- 最小缺口：`height >= min_gap_atr × ATR(period=atr_period)[i]`，默认 `min_gap_atr=0.25`。
- 收盘失效：看涨 `close[k] < gap_low`、看跌 `close[k] > gap_high`，从第 k 根起失效。
- 年龄：缓冲窗口固定 ±1 根，FVG 只需在形成根与下一根有效（`max_age_bars=1`），
  年龄上限不构成额外过滤。
- 只使用当前周期 FVG，不使用 HTF/LTF。

### 2.3 破线事件（收盘突破）

- 做空：在 `trend[b] > 0` 的根 b，`close[b] < alpha_value[b]` 且上一根
  `close[b-1] >= alpha_value[b-1]`（自上方跌破，连续待在下方只算一次）。
- 做多：在 `trend[b] < 0` 的根 b，`close[b] > alpha_value[b]` 且上一根
  `close[b-1] <= alpha_value[b-1]`（自下方升破）。
- 要求 `alpha_value[b]`、`alpha_value[b-1]` 有限。

### 2.4 入场（1 根缓冲）

- 做空：存在看跌 FVG 形成于 `f ∈ {b-1, b, b+1}`，且在信号根 `s = max(b, f)` 仍有效
  （`f <= s < expires_index`）；在信号根 `s` 收盘入场。
- 做多：镜像，使用看涨 FVG。
- 缓冲的三种情况：破线根当根形成 FVG（`f = b`）、破线后下一根形成 FVG（`f = b+1`，
  在 FVG 根收盘入场）、FVG 形成后下一根破线（`f = b-1`，在破线根收盘入场）。
- 同根同时触发多空入场 → 整根放弃；同一信号根同方向多次匹配只算一次。

### 2.5 止损

- 做空：`stop = max(high[leg_start..s])`，`leg_start` = 不晚于破线根 b 的最近一次
  看多翻转根；要求 `stop > close[s]`，否则该笔入场跳过。
- 做多：`stop = min(low[leg_start..s])`，`leg_start` = 不晚于破线根 b 的最近一次
  看空翻转根；要求 `stop < close[s]`，否则跳过。
- 精确放在段极值，不加 ATR 缓冲、不移动。

### 2.6 离场

- 做空：`exit_short = is_breakout & trend > 0`（下一次看多翻转根收盘平仓）。
- 做多：`exit_long = is_breakout & trend < 0`（下一次看空翻转根收盘平仓）。
- 无固定止盈、无时间屏障、无移动止损。
- 离场类型 `hybrid`（价格止损 + 逻辑离场）；同根止损优先于逻辑离场。

### 2.7 持仓与并发

- `position = independent`，`frame_end = drop`。
- 最多同时持有 1 个多单 + 1 个空单：`max_concurrent=2`、`max_per_direction=1`；
  多空可同时存在。
- 同方向已有持仓时新信号忽略；平仓释放名额，同一根释放的名额可被该根收盘新入场使用。
- 每笔固定 1 单位名义。

### 2.8 参数与周期

- 参数：`atr_period=8`（2–50）、`atr_multiple=1.0`（0.2–5.0）、
  `min_gap_atr=0.25`（0–2.0）。
- 周期：项目全部官方周期 `SUPPORTED_INTERVALS`
  （1m/3m/5m/15m/30m/1h/2h/4h/6h/8h/12h/1d/3d/1w/1M）；`requires_htf=False`。

## 三、验证计划（首次运行前不得调参）

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 | Binance USDT 永续（`Market.USDM`）8 majors：BTC / ETH / SOL / BNB / XRP / DOGE / ADA / LINK |
| 周期 | 1h 与 4h 为主检验；1m/5m 仅作成本披露 |
| 成本 | 单边手续费 0.05% + 滑点 0.02%，往返 14bp |
| 窗口 | 缓存内全部可用历史，按时间 70% train / 30% holdout |
| 仓位 | 固定 1 单位名义，算术加总，不复利 |

判据（事先写死）：holdout `n ≥ 200`；净均值（全样本有止损统一用 R 口径）> 0；
块重采样 95% CI 下界 > 0；跨品种广度 ≥ 5/8 为正；train/holdout 同号。
任一不满足 → 否决，写研究日志，不调参重开。

## 四、禁止事项（改了即违规，需新版本号）

1. 看到结果后改 FVG 缓冲窗口（±1）、最小缺口、失效规则或方向匹配；
2. 改止损定义（段极值 → ATR/固定百分比/FVG 远端）或加缓冲、移动止损；
3. 改离场（下一次反向翻转 → 固定 R / 时间屏障 / 反向 FVG）；
4. 改并发约束（1 多 + 1 空）或改回多空互斥；
5. 改周期、品种池、窗口或成本后仍沿用同一指纹；
6. 在已有样本上调 `atr_period` / `atr_multiple` / `min_gap_atr`。

## 五、当前状态

- **2026-12-19**：策略已实现并注册（`alpha_fvg_break` v1.0.0），未运行回测。
