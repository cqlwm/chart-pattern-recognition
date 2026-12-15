# 04 · 分析引擎

覆盖 `chart_pattern_recognition/` 根目录的分析模块与 `analysis/` 包。
这些模块共同遵守三条纪律：

1. **纯函数优先**：不触网、不读盘；ATR / EMA / 指标数组由调用方传入。
2. **as-of 因果**：只用 `<= as_of_index` 的数据；结构事实用 `confirm_index` / `known_at`。
3. **只描述事实**：不计算收益、不写证据、不产生交易建议（paper 卡与 monitor 除外，见 §9）。

---

## 1. 模块地图

| 模块 | 层级 | 职责 |
| --- | --- | --- |
| [indicators.py](../chart_pattern_recognition/indicators.py) | 叶子 | ATR / EMA / MFI 唯一算术实现 |
| [atr.py](../chart_pattern_recognition/atr.py) | 叶子 | `atr_series` / `ema_series` 出口与校验 |
| [oscillators.py](../chart_pattern_recognition/oscillators.py) | 叶子 | `mfi_series` 出口与校验 |
| [alpha_trend_indicator.py](../chart_pattern_recognition/alpha_trend_indicator.py) | L1 | AlphaTrend 指标与交易信号 |
| [zigzag.py](../chart_pattern_recognition/zigzag.py) | L3 | 趋势段 → 折点 / 段视图 |
| [trend_bars.py](../chart_pattern_recognition/trend_bars.py) | L3.7 | 方向段 → 趋势 K 线 |
| [patterns.py](../chart_pattern_recognition/patterns.py) | L4a | 经典形态识别 |
| [entries.py](../chart_pattern_recognition/entries.py) | L4c | 5 种入场变体 |
| [exits.py](../chart_pattern_recognition/exits.py) | L4c | 结构止损 / 分层止盈 / 跟踪退出 |
| [pipeline.py](../chart_pattern_recognition/pipeline.py) | 拼装 | L1–L4.0 一次调用 |
| [analysis/snapshot.py](../chart_pattern_recognition/analysis/snapshot.py) | L4.5a | as-of 市场快照 |
| [analysis/guidance.py](../chart_pattern_recognition/analysis/guidance.py) | L4.5d | 最小指导（恒 `no_trade`） |
| [analysis/setups.py](../chart_pattern_recognition/analysis/setups.py) | L4.5b | S1/S2/S3 触发 |
| [analysis/range.py](../chart_pattern_recognition/analysis/range.py) | L4.5a | 区间上下文 |
| [analysis/swings.py](../chart_pattern_recognition/analysis/swings.py) | L4.5b | 5 根分形摆动点 |
| [analysis/structure_events.py](../chart_pattern_recognition/analysis/structure_events.py) | L4.5b | 摆动点 BOS/CHoCH |
| [analysis/structure_breakout.py](../chart_pattern_recognition/analysis/structure_breakout.py) | L4.5b | 折点 BOS/CHoCH |
| [analysis/market_structure.py](../chart_pattern_recognition/analysis/market_structure.py) | L3.5b | MSF：原始笔/三笔结构/重叠/破坏 |
| [analysis/dealing_range.py](../chart_pattern_recognition/analysis/dealing_range.py) | L4.5b | 溢价/折价区间 |
| [analysis/liquidity.py](../chart_pattern_recognition/analysis/liquidity.py) | L4.5b | 流动性池 |
| [analysis/liquidity_sweep.py](../chart_pattern_recognition/analysis/liquidity_sweep.py) | L4.5b | 扫单事件 |
| [analysis/order_block.py](../chart_pattern_recognition/analysis/order_block.py) | L4.5b | 订单块回踩 |
| [analysis/fvg.py](../chart_pattern_recognition/analysis/fvg.py) | L4.5b | 公允价值缺口 |
| [analysis/divergence.py](../chart_pattern_recognition/analysis/divergence.py) | L4.5b | 价格/振荡器背离 |
| [analysis/fib_retrace_stats.py](../chart_pattern_recognition/analysis/fib_retrace_stats.py) | L4.5b | Fib 回撤统计 |
| [analysis/trendline.py](../chart_pattern_recognition/analysis/trendline.py) | L4.5b | 两点趋势线 |
| [analysis/trend_channel.py](../chart_pattern_recognition/analysis/trend_channel.py) | L4.5b | 两点趋势通道 |
| [analysis/trend_speed.py](../chart_pattern_recognition/analysis/trend_speed.py) | L4.5b | 趋势速度/通道宽度 |
| [analysis/compression.py](../chart_pattern_recognition/analysis/compression.py) | L4.5b | 破位前压缩比 |
| [analysis/retest.py](../chart_pattern_recognition/analysis/retest.py) | L4.5b | 破位回抽 |
| [analysis/structure_health.py](../chart_pattern_recognition/analysis/structure_health.py) | L4.5b | 结构健康度 SHI |
| [analysis/structure_stats.py](../chart_pattern_recognition/analysis/structure_stats.py) | L4.5b | 三笔结构分类/包含 |
| [analysis/structure_transition.py](../chart_pattern_recognition/analysis/structure_transition.py) | L4.5b | SHI v2 转移表 |
| [analysis/time_patterns.py](../chart_pattern_recognition/analysis/time_patterns.py) | L4.5b | 时段规律 |
| [analysis/zone_entry.py](../chart_pattern_recognition/analysis/zone_entry.py) | L4.5b | H3 区间入场 |
| [analysis/barriers.py](../chart_pattern_recognition/analysis/barriers.py) | 叶子 | 屏障模拟 |
| [analysis/hypotheses.py](../chart_pattern_recognition/analysis/hypotheses.py) | L4.5d | 假设注册表 |
| [analysis/trade_card.py](../chart_pattern_recognition/analysis/trade_card.py) | L4.5d | paper/live 交易卡 |
| [analysis/paper_monitor.py](../chart_pattern_recognition/analysis/paper_monitor.py) | L4.6 | paper 逐根监控 |
| [analysis/decision_log.py](../chart_pattern_recognition/analysis/decision_log.py) | L4.5e | 决策 JSONL |
| [analysis/invariance.py](../chart_pattern_recognition/analysis/invariance.py) | L4.6 | as-of 未来污染审计 |
| [analysis/labels.py](../chart_pattern_recognition/analysis/labels.py) | 叶子 | HH/HL/LH/LL/EQH/EQL/NA |
| [analysis/pools.py](../chart_pattern_recognition/analysis/pools.py) | 叶子 | 对侧摆动点池查询 |
| [analysis/cases.py](../chart_pattern_recognition/analysis/cases.py) | fixture | ETH case study 参数 |
| [analysis/event.py](../chart_pattern_recognition/analysis/event.py) | 叶子 | `PRIMARY` / `CONTROL` |

---

## 2. 指标算术

### 2.1 ATR / EMA / MFI

[indicators.py](../chart_pattern_recognition/indicators.py) 是唯一算术来源，
`atr.py` / `oscillators.py` 只做入参校验与 Series → ndarray 适配。

| 函数 | 口径 |
| --- | --- |
| `wilders_atr(high, low, close, period)` | TR = `max(H-L, \|prevC-H\|, \|prevC-L\|)`；种子为 `TR[1..period]` 简单平均，首个有效值在 `index=period`；之后 Wilder 递推 |
| `sma_seeded_ema(close, period)` | 种子为前 `period` 根简单平均，首个有效值在 `period-1`；递推 `ema = fma(price-ema, k, ema)` |
| `money_flow_index(high, low, close, volume, period)` | 典型价 `(H+L+C)/3`，资金流 `tp*volume`；方向由 `tp[i]-tp[i-1]` 符号决定，死区内计 0 |

为什么不用 TA-Lib：生产依赖只保留 pandas/numpy；TA-Lib 只在
`tests/test_indicators_conformance.py` 中作为参照标准。FMA 与求和顺序是为了与
TA-Lib 尾数一致，改动这四处会失去一致性。

`atr_series(high, low, close, period=8)` / `ema_series(close, period=200)` 是对外出口。

### 2.2 AlphaTrend

[alpha_trend_indicator.py:17](../chart_pattern_recognition/alpha_trend_indicator.py#L17-L34)

```python
alpha_trend_indicator(df, atr_multiple=1.0, period=8) -> DataFrame
```

内部三步：

1. **ATR 通道**：`atr = wilders_atr(...)`；`atr_range = atr * atr_multiple`；
   下轨 `low - atr_range`，上轨 `high + atr_range`；同时算 MFI(period)。
2. **棘轮**：前 `period` 根为 NaN；`alpha[period]` 按 MFI 选下轨或上轨；
   之后 MFI ≥ 50 时 `alpha = max(prev, 下轨)`，否则 `alpha = min(prev, 上轨)`。
3. **趋势计数**：`alpha[i]` 与 2 根前比较；更高则买入计数 +1，更低则卖出计数 -1；
   方向切换重置为 ±1 并标记 `is_breakout=True`；NaN 区计数为 0。

输出列：`alpha_value`、`trend`（带符号累积计数）、`is_breakout`。

---

## 3. Zigzag 与趋势 K 线

### 3.1 Zigzag

[zigzag.py:219](../chart_pattern_recognition/zigzag.py#L219-L261)

```python
zigzag_indicator(df, atr_multiple=1.0, period=8) -> ZigzagResult
```

- 调用 AlphaTrend，按 `trend` 的连续同号区间切段。
- 空头段取段内最低 `low`，多头段取段内最高 `high`；并列取最早。
- 段区间 `[start_k, start_{k+1}-1]`。
- 折点 `confirm_index = 下一段突破根`；最后一段 `confirmed=False`、`confirm_index=None`。
- 返回 `df` 副本（含 `zigzag` 折线列）、`pivots`、`segments`。

`build_zigzag(high, low, trend, is_breakout)` 是只返回折点的低层入口；
`build_zigzag_segments(...)` 返回段视图。

### 3.2 趋势 K 线

[trend_bars.py:48](../chart_pattern_recognition/trend_bars.py#L48-L56)

```python
build_trend_bars(high, low, close, volume, is_breakout, *, settled_index) -> tuple[TrendBar, ...]
```

- 翻转根归前一段；段区间 `(anchor, end]`。
- `open = 上一翻转根收盘`，`close = 本次翻转根收盘`。
- `high/low` 取段内极值并夹取 `open/close`，`volume` 求和。
- 只有 `<= settled_index` 的 `is_breakout` 才确认；最后一段未完成 `is_complete=False`。

---

## 4. 形态识别（L4a）

[patterns.py:228](../chart_pattern_recognition/patterns.py#L228-L298)

```python
detect_patterns(pivots, atr, close, *, settled_index=None, spec=DEFAULT_PATTERN_SPEC) -> list[PatternMatch]
```

### 4.1 流程

```text
折点序列
  └─ 按窗口大小（3/5/6 个折点）滑窗
       └─ matcher（几何谓词）→ _Candidate
            └─ _finalize：
                 ├─ 窗口是否全部 confirmed 且 confirm_index <= settled
                 ├─ 在 [last.index, last.index+max_breakout_bars] 找收盘突破触发线
                 ├─ 有突破 + 已确认 → CONFIRMED，score = 0.8*几何分 + 0.2*突破强度
                 └─ 否则 → FORMING（unconfirmed_vertex / no_breakout）
                      └─ score = 几何分
  └─ 过滤 score < min_score
  └─ dedupe_patterns（同类型重叠窗口去重）
  └─ 按 end_index 降序，截断 max_patterns
```

### 4.2 几何门槛

`PatternSpec` 默认值（[patterns.py:94](../chart_pattern_recognition/patterns.py#L94-L121)）：

| 参数 | 默认 | 用途 |
| --- | --- | --- |
| `min_leg_bars` | 2 | 相邻折点最小间隔 |
| `min_leg_atr` | 0.3 | 相邻折点最小幅度（ATR 归一） |
| `max_span_bars` | 300 | 形态最大跨度 |
| `max_breakout_bars` | 60 | 末点后等待突破的最大根数 |
| `max_forming_age_bars` | 60 | forming 形态最大年龄 |
| `max_patterns` | 100 | 输出上限 |
| `min_score` | 0.45 | 最低评分 |
| 头肩参数 | `hs_*` | 头高、肩等、颈线倾斜、肩差 |
| 双顶底参数 | `double_*` | 峰等、峰差、深度、前腿 |
| 三角/楔形参数 | `triangle_*` / `wedge_*` | 收敛步长、宽度比、最小宽度 |

### 4.3 状态与可见性

- `CONFIRMED`：所有窗口折点已确认，且收盘突破触发线；`confirmed_at_index = max(break_index, max_confirm)`。
- `FORMING`：折点未确认或尚未突破；`forming_reason` 说明原因。
- 只使用 `close <= settled_index` 的收盘价；突破只认收盘。
- 快照只收 `CONFIRMED` 且 `confirmed_at_index <= as_of` 的形态。

---

## 5. 快照与指导

### 5.1 prepare_inputs / build_snapshot / snapshot_from_frame

[analysis/snapshot.py](../chart_pattern_recognition/analysis/snapshot.py)

| 函数 | 作用 |
| --- | --- |
| `prepare_inputs(df, *, settled_index, ...)` | 跑 AlphaTrend/Zigzag/ATR/EMA/形态，返回 `SnapshotInputs` |
| `build_snapshot(inputs, *, symbol, interval, as_of_index, spec)` | 纯函数，按 as-of 过滤折点/形态/关键位/regime |
| `snapshot_from_frame(df, symbol, interval, *, as_of_index=None, ...)` | 截断 `<= as_of` 后调用上面两步；默认 `len-2` |
| `snapshot_to_dict(snapshot)` | 稳定序列化，枚举转字符串，不含 NaN |
| `snapshot_hash(snapshot)` | 规范 JSON 的 SHA-256 |
| `structure_state_from_facts` / `structure_state_series` | 由折点标签判定 `UPTREND/DOWNTREND/RANGE/UNKNOWN` |
| `pivot_facts_at` | 某 as-of 下标可见的折点事实 |

关键位来源：折点、AlphaTrend、区间边界；`KeyLevel.source` 记录来源。

### 5.2 结构状态

- 最近高点 `HH/HL` 与低点 `LH/LL` 的组合：
  - 高点抬高 + 低点抬高 → `UPTREND`
  - 高点降低 + 低点降低 → `DOWNTREND`
  - 其余/走平 → `RANGE` 或 `UNKNOWN`
- 区间再细分为 `RangeContext(shape, location, width_atr, touches)`。

### 5.3 指导

[analysis/guidance.py:85](../chart_pattern_recognition/analysis/guidance.py#L85-L163)

`build_guidance(snapshot) -> Guidance`：

- `action` **恒为 `NO_TRADE`**。
- 理由：`no_validated_setup` 恒有；数据不足时追加
  `warmup_incomplete`、`atr_not_ready`、`ema_not_ready`、`structure_unknown`、`no_key_levels`。
- 情景：由最近支撑/阻力生成 `up/down` 的描述性触发与失效价位。
- 不输出 entry/stop/target/size，不读证据库。

---

## 6. Setup 与区间

### 6.1 Setup（S1/S2/S3）

[analysis/setups.py:83](../chart_pattern_recognition/analysis/setups.py#L83-L255)

```python
detect_setups(bars, pivots, atr, ema, *, as_of_index, spec=DEFAULT_SETUP_SPEC, facts=None) -> list[SetupTrigger]
```

| ID | 规则 | 方向 |
| --- | --- | --- |
| `S1_TREND_PULLBACK` | 趋势中的已确认回撤折点，顺趋势 | `-pivot.kind` |
| `S2_RANGE_REVERSAL` | 区间边界附近的已确认折点，向区间内 | `-pivot.kind` |
| `S3_RANGE_BREAKOUT` | 收盘越过区间边界 0.25 ATR，顺突破 | 突破方向 |

约束：

- 一个折点最多触发一个同方向 setup。
- S2 要求最新低点不是 `LL`、最新高点不是 `HH`，否则区间边界被刷新，“贴近边界”退化。
- 所有 context 来自 `<= as_of_index` 的 confirmed 折点、ATR、收盘价。

### 6.2 RangeContext

[analysis/range.py](../chart_pattern_recognition/analysis/range.py)

- `shape`：`contracting/expanding/box/mixed/none`
- `location`：`inside/upper_edge/lower_edge/breakout_up/breakout_down/na`
- `width_atr`、边界触碰次数。
- 只描述 `state=range` 时的结构，不识别形态、不产生信号。

### 6.3 假设注册

[analysis/hypotheses.py](../chart_pattern_recognition/analysis/hypotheses.py)

`Hypothesis` 记录 `id/name/status/tier/paper_only/evidence_refs` 等；`H1_MTF_REVERSAL`
来自 ETH case study，状态 `INSUFFICIENT`、`paper_only=True`。注册不等于证据通过。

---

## 7. 结构事实层

### 7.1 摆动点与 BOS/CHoCH

- **Swing**（[swings.py](../chart_pattern_recognition/analysis/swings.py)）：5 根分形；
  `confirm_index = index + right_bars`；幅度 = 与上一个已确认反向摆动点的距离 / ATR。
- **StructureEvent**（[structure_events.py](../chart_pattern_recognition/analysis/structure_events.py)）：
  第 `i` 根只吸收 `confirm_index < i` 的 Swing；收盘突破最近未消费高低点；
  `NEUTRAL` 首次突破记 `BOS`，趋势已定时顺势 `BOS`、逆势 `CHoCH`。
- **ZigzagStructureBreak**（[structure_breakout.py](../chart_pattern_recognition/analysis/structure_breakout.py)）：
  level 来自已确认 Zigzag 折点；只保留最近一个已确认高/低点；每个 level 只消费一次；
  收盘突破并满足 `buffer_atr`；结构止损取最近反向折点。

### 7.2 MSF（市场结构框架）

[analysis/market_structure.py](../chart_pattern_recognition/analysis/market_structure.py)

```python
build_raw_legs(pivots, ...) -> list[Leg]
build_structures(legs, ...) -> list[Structure]
detect_structure_breakouts(structures, ...) -> list[StructureBreak]
```

- **原始笔**：相邻折点之间的价格段，不做腿长过滤/合并；与规划中的 `legs.py` 不同。
- **三笔结构**：复用 `structure_stats.classify_window` 的四折点分类。
- **重叠区**：三笔价格区间交集；`overlap_ratio = 宽度 / 结构高度`。
- **因果**：所有对象带 `known_at`；末笔/末结构 `provisional`，不参与突破扫描。
- **BOS/CHoCH**：按形状趋势 `Structure.bias` 判定（RISING=+1/FALLING=-1/收敛扩散=0）。

### 7.3 区间、流动性、订单块、FVG

| 模块 | 关键规则 |
| --- | --- |
| `dealing_range.py` | 最近确认高/低点构成区间；`zone` 由 as-of 收盘价判定，边界含端点 |
| `liquidity.py` | 未扫摆动点 + 等高等低聚类；簇代表价取极值；只做标注 |
| `liquidity_sweep.py` | 插针突破摆动点后收盘收回；一个点最多一个事件；同根多空双破记 `ambiguous` |
| `order_block.py` | 位移腿里最后一根反向 K 线；突破后 `max_retest_bars` 内首次回踩 |
| `fvg.py` | 三根无重叠缺口；形成后第一根收盘越过远端即失效；HTF/LTF 因果映射 |
| `pools.py` | 对侧摆动点池；要求 `confirm_index < trigger` 且 `break_index > trigger` |

### 7.4 趋势线 / 通道 / 速度 / 压缩

| 模块 | 关键规则 |
| --- | --- |
| `trendline.py` | 支撑=最近两个确认 LOW，压力=最近两个确认 HIGH；只保留顺势线；突破优先于回踩 |
| `trend_channel.py` | 上/下沿线性插值；`valid_from = second.confirm_index`；破线需 AlphaTrend 同向确认 |
| `trend_speed.py` | 对 `log(price)` 与下标做最小二乘；速度 `(exp(slope)-1)*100` %/根；宽度变化 |
| `compression.py` | `width(10 根) / width(40 根)`，窗口严格在破位根之前 |
| `retest.py` | 破位后影线触碰 level、收盘守住；首次收盘穿回即失败 |

### 7.5 背离 / Fib / SHI / 时段

| 模块 | 关键规则 |
| --- | --- |
| `divergence.py` | 只用价格-only 折点（`price_zigzag.py`）；比较相邻同类折点；振荡器取极值根；`P2.confirm_index` 才可知 |
| `fib_retrace_stats.py` | 三腿 `base + retrace`；比例用终点；后续第 k 根同向笔按 `i+2k`；右截尾 |
| `structure_health.py` | 比例阈值 0.5/0.786/1.0；笔幅度 < 4 ATR 判 `invalid`；输出状态不是信号 |
| `structure_transition.py` | 方向 × 幅度层 × 比例桶 × 后续第 k 根同向笔的破位率；Wilson 区间 |
| `structure_stats.py` | 三笔窗口分类（上升/下降/收敛/扩散/包含）；突破只看收盘 |
| `time_patterns.py` | 1h 北京时间小时桶；过去 5 天至少 4 天同向且均值 ≥ 2×成本；次日同小时候选 |

### 7.6 屏障模拟

[analysis/barriers.py](../chart_pattern_recognition/analysis/barriers.py)

- 从触发根**后一根**开始逐根判定。
- 同根双触 → 按止损（保守）。
- 按屏障价成交（乐观），用 MFE/MAE 观察偏差。
- `max_hold_bars` 到期按收盘；数据结束仍未判定 → `OPEN`，不进入统计。
- R 以入场到止损的真实距离归一，成本按价格比例折算成 R。

---

## 8. 入场与出场（L4c）

### 8.1 entries.py

[entries.py:80](../chart_pattern_recognition/entries.py#L80-L230)

| 模式 | 逻辑 |
| --- | --- |
| `breakout` | 形态确认根/触发线突破根收盘入场 |
| `retest_neckline` | 突破后回抽颈线附近，收盘仍在突破方向 |
| `retest_continuation` | 回抽后延续，越过回抽极值收盘入场 |
| `alpha_retest` | AlphaTrend 回抽到 alpha_value 附近 |
| `alpha_resumption` | AlphaTrend 重新顺势（`is_breakout` 同向） |

只返回已触发计划；未触发 `None`，由评估层计入 fill rate。

### 8.2 exits.py

[exits.py:186](../chart_pattern_recognition/exits.py#L186-L272)

```python
build_exit_plan(pattern, bars, atr, alpha_value, trend, is_breakout, *, mode, spec) -> ExitPlan | None
build_fixed_atr_plan(...) -> ExitPlan
simulate_exit(plan, bars, ...) -> TradeResult
```

- 结构止损：形态反向关键点 / AlphaTrend 线 / 颈线外侧，加 ATR 缓冲，受 `max_stop_atr` 截断。
- 分层止盈：TP1 / TP2 / runner；TP1 后可保本。
- 跟踪退出：`ALPHA_BREAKOUT` / `ALPHA_CLOSE` / `CHANDELIER`。
- `simulate_exit` 逐根处理成交，记录每笔 `ExitFill` 与 `MFE/MAE`。

---

## 9. 拼装与辅助

### 9.1 pipeline.py

[pipeline.py](../chart_pattern_recognition/pipeline.py)

```python
run_pipeline(df, symbol, interval, ...) -> PipelineResult
```

只做拼装：`zigzag_indicator` + `atr/ema` + `build_episodes`，持有全部中间结果，
让回测、报告、组合统计拿到一致输入。

### 9.2 paper 卡与监控

- `analysis/trade_card.py`：把已定义的 `TradeIntent` 翻译成可执行卡；
  `live` 分支由 `EvidenceTier.live_eligible` 硬门禁，`paper` 分支必须带 warning。
- `analysis/paper_monitor.py`：对 paper 卡逐根计算 target/stop/timeout、MFE/MAE；
  同根双触按 stop。
- `analysis/cases.py`：ETH 2026-10-27 的 H1 case fixture，只用于 demo，不参与统计。

### 9.3 决策日志与不变性审计

- `analysis/decision_log.py`：append-only JSONL，记录 `action/reason/snapshot_hash/evidence_refs`；
  `decision_id` 稳定但不去重。
- `analysis/invariance.py`：`poison_future` + `assert_asof_invariance`；
  在全历史上算指标/形态，把 `as_of` 之后替换成极端值，要求快照逐字段不变。

### 9.4 行情探测与迁移

- `data_probe.py`：只读探测 Binance funding/OI/basis/... 端点，输出可用性清单，不写行情库。
- `migrations/instruments.py`：旧裸 symbol 语料/证据补 `market`；默认 dry-run，`--apply` 才写盘。
- `paper_demo.py`：`python -m chart_pattern_recognition.paper_demo` 跑 P3 paper + P4 monitor demo。

---

## 10. 因果性检查清单

新增分析模块时，逐项确认：

- [ ] 输入是否只来自 `<= as_of_index` / `<= settled_index`？
- [ ] 结构事实是否用 `confirm_index` / `known_at` 而不是极值 `index`？
- [ ] 是否只使用收盘价做“突破/确认”，而不是当根 high/low？
- [ ] 是否把 `forming` 值当成了事实？
- [ ] 是否在窗口内使用了未来折点/未来形态？
- [ ] 是否把 ATR 当作外部输入，而不是在模块内部重新算？
- [ ] 是否只描述事实，没有顺手算收益或写证据？
- [ ] 是否补了 `tests/test_*` 的边界与空值用例？

下一章：[策略与回测](05-strategy-backtest.md)
