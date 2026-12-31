# 领域模型

> 市场结构的术语、原始笔 / 三笔结构 / 重叠 / 破坏的对象框架见
> `.memory/34-market-structure-framework.md`（MSF v1.1）。本文件只定义已落地或已冻结的
> 领域对象；MSF 的原始笔与三笔结构已落地于 `analysis/market_structure.py`。

## OHLCVBar

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| high | float | 是 | 最高价 |
| low | float | 是 | 最低价 |
| close | float | 是 | 收盘价 |
| volume | float | 是 | 成交量（AlphaTrend 的 MFI 需要） |
| datetime | Timestamp / str | 否 | 仅用于高周期对齐与折点时间戳 |

## ContractInfo（宇宙快照，落盘 JSON）

来自 `/fapi/v1/exchangeInfo` 的单条合约目录；只描述“有什么”，不描述收益。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| symbol | str | 官方 symbol |
| base_asset / quote_asset / margin_asset | str | 标的、报价、保证金资产 |
| underlying_type | UnderlyingType | `COIN` / `EQUITY` / `HK_EQUITY` / `KR_EQUITY` / `TW_EQUITY` / `CN_EQUITY` / `COMMODITY` / `PREMARKET` / `INDEX` / `FX` / `UNKNOWN` |
| underlying_sub_type | str | 原始列表用 `,` 连接；空字符串表示无 |
| contract_type | ContractType | `PERPETUAL` / `TRADIFI_PERPETUAL` / `CURRENT_QUARTER` / `NEXT_QUARTER` / `UNKNOWN` |
| status | ContractStatus | `TRADING` / `SETTLING` / `PENDING_TRADING` / `UNKNOWN` |
| onboard_ms / delivery_ms | int \| None | 上市/交割时间（UTC 毫秒） |
| tick_size / step_size / min_notional | float \| None | 来自 filters；缺失为 None |

不变式：

- `underlying_type` 未知记 `UNKNOWN`，不得静默并入 `COIN`。
- `status != TRADING` 不属于可交易池；`SETTLING` 只是**近期**退市代理。
- `onboard_ms` 是上市时间，不是首根 K 线；历史长度不得用 K 线首根冒充。

## Ticker24h（宇宙快照，落盘 JSON）

来自 `/fapi/v1/ticker/24hr` 的当前 24h 摘要。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| symbol | str | 官方 symbol |
| last_price / high / low | float | 最新价与 24h 高低 |
| change_pct | float | 24h 涨跌幅（百分数，3.5 = +3.5%） |
| quote_volume | float | 24h 报价资产成交额 |
| count | int | 24h 成交笔数 |

不变式：

- 端点**不返回 bid/ask**，因此不定义 spread；需要点差另取 bookTicker。
- 快照只代表抓取时刻，不能当历史截面；历史排序研究必须重建 as-of 截面。

## AlphaTrend 输出

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| alpha_value | float64 | 棘轮趋势线，warmup 区为 NaN |
| trend | int64 | 带符号累积计数，**符号即方向**，0 = 无方向（warmup） |
| is_breakout | bool | 方向段的第一根 K 线 |

不变式（由 `_compute_trend_counter` 保证）：

1. 同一段内 `trend` 同号，且绝对值逐根递增 1。
2. 方向翻转只发生在 `is_breakout=True` 的 K 线。
3. `trend == 0` 仅出现在 warmup 前段，不参与分段。

## SqueezeMomentum（辅助指标输出，派生对象，不落库）

`core/indicators.py` 原语 + `core/squeeze_momentum.py` 的逐 bar 输出，所有数组与输入等长。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| momentum | float64 | 去趋势动量（Pine `val`）：偏离混合中枢序列的 length 根线性回归当前值；首根有效值在 index = 2 × kc_length - 2，之前为 NaN |
| state | int8 | `SqueezeState` 编码：1 = ON（BB 完全在 KC 内）、-1 = OFF（BB 完全在 KC 外）、0 = NONE（部分重叠或 warmup） |
| bb_lower / bb_upper | float64 | 布林带上下轨：中轨 = SMA(close, bb_length)，偏移 = bb_mult × 总体标准差；首根有效值在 index = bb_length - 1 |
| kc_lower / kc_upper | float64 | 肯特纳通道上下轨：中轨 = SMA(close, kc_length)，半宽 = kc_mult × SMA(range, kc_length)；首根有效值在 index = kc_length - 1 |

不变式：

1. `state == ON` ⇔ `bb_lower > kc_lower` 且 `bb_upper < kc_upper`；`state == OFF` ⇔ 两个不等号同时反向。
2. 任一轨道为 NaN 的 bar 一律 `NONE`；`state != NONE` 时四条轨道值必须有限。
3. 所有输出严格因果：第 i 根只依赖 `<= i` 的输入；空输入返回等长空数组。
4. 默认参数下 `bb_length == kc_length == 20` 且两条中轨同为 SMA(close, 20)，`ON` / `OFF` 互为反条件，`NONE` 只在轨道恰相等时出现；长度不同才出现部分重叠的中间态。
5. 原始 Pine 脚本的 BB 偏移实际用了 `kc_mult`（`mult` 是死参数）；本实现默认 `bb_mult = kc_mult = 1.5` 逐值复现原脚本，同时保留 `bb_mult` 显式覆写（例如传 2.0 使用声明值）。

## TrendSegment（派生对象，不落库）

| 字段 | 说明 |
| --- | --- |
| start_index | 段首，满足 `is_breakout=True` 且 `trend != 0` |
| end_index | 下一段 `start_index - 1`；末段为 `n - 1` |
| direction | `trend` 的符号，+1 多头段，-1 空头段 |
| extreme_index | 空头段取 `low` 最低点，多头段取 `high` 最高点；并列取最早一根 |
| extreme_price | 极值 K 线对应的 `low` / `high` |

约束：

- 段首尾严格相接，方向严格交替（多 → 空 → 多 …）。
- 段区间**包含段首突破根，不包含下一段突破根**：`[start_k, start_{k+1} - 1]`。
- 段内极值可能落在突破根之前的价格转折处之后，这是 AlphaTrend 的固有滞后，不做补偿。

## TrendBar（L3.7 展示对象，不落库）

一根趋势 K 线 = 一次 AlphaTrend 方向段压缩后的 OHLCV。只用于图表展示，
不产生交易信号、不进入证据链。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| index | int | 趋势 K 线序号（0-based，等宽横轴） |
| anchor_index | int | 上一翻转根的原始下标；段区间为 `(anchor_index, end_index]` |
| end_index | int | 本次翻转根（完成段）或最新一根（未完成段） |
| bar_count | int | `end_index - anchor_index` |
| open | float | `close[anchor_index]`，即上一次翻转根的收盘价 |
| high / low | float | 段内原始 high/low，并用 open/close 夹取 |
| close | float | `close[end_index]` |
| volume | float | 段内原始 volume 之和 |
| is_complete | bool | 是否已被下一次确认翻转冻结 |

不变式：

1. 段区间左开右闭，翻转根归前一段；第一段从首个确认翻转根之后开始。
2. `settled_index` 之后的 `is_breakout` 不算确认；未完成段延伸到最新一根，
   `is_complete=False`，下一次确认翻转到来时冻结。
3. `low <= min(open, close) <= max(open, close) <= high`。
4. 相邻完成段首尾相接：`start_bar_index(k+1) = end_bar_index(k) + 1`；
   成交量从首个 anchor 之后严格守恒。
5. 未完成段只能用于实时展示，不得计入完成段统计或研究样本。
6. **与 `TrendSegment` 相差一根**：`TrendSegment` 区间为 `[f_k, f_{k+1}-1]`
   （突破根归新段，供 zigzag/策略）；`TrendBar` 区间为 `(f_{k-1}, f_k]`
   （翻转根归旧段，供展示）。两者语义不同，禁止互相替换。

## ZigzagPivot

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| index | int | 极值所在 K 线的位置（0-based，相对输入序列） |
| datetime | Timestamp \| None | 极值 K 线时间；输入无 datetime 列时为 None |
| price | float | 极值价格（空头段为 low，多头段为 high） |
| kind | PivotKind | `LOW = -1` / `HIGH = 1` |
| confirmed | bool | 该段是否已闭合（已出现下一段突破根） |
| confirm_index | int \| None | 该折点**可知**的 K 线位置，即下一段突破根；未确认时为 `None` |

不变式：

1. `index` 严格递增。
2. `kind` 严格交替，相邻折点构成一涨一跌的腿。API 载荷的 `Pivot` 额外携带
   `label`（HH/HL/LH/LL/EQH/EQL/NA），由前一个同类**已确认**折点按 ATR(8) +
   0.1 ATR 容差计算；该字段只用于展示/导出，不改变 `ZigzagPivot` 领域对象。
3. 最后一个折点必然 `confirmed=False`；只有它可能变化。
4. `confirmed=True` 的折点一经产出不再改变（无重绘）。
5. `confirmed=False` 当且仅当 `confirm_index is None`；已确认时 `index < confirm_index`。

> `confirm_index` 是**时点正确性**的唯一来源。任何历史类比（L4b）必须以它而非 `index`
> 作为"当时能知道什么"的锚，否则 kNN 的历史分布本身就偷看未来。

## MSF v1 对象（已落地，派生对象，不落库）

完整定义见 `.memory/34-market-structure-framework.md`；实现位于
`analysis/market_structure.py`，与 L3.5 的量化腿 `legs.py`、L3.6 的编码
`structure.py` 区分。入口：`build_raw_legs` / `build_structures` /
`detect_structure_breakouts`。

| 对象 | 定义 | 关键字段 |
| --- | --- | --- |
| 原始笔 `Leg` | 相邻两个 Zigzag 折点之间的价格段 | direction、start/end pivot、`known_at`、`amplitude_atr`、bars、slope、`end_label`、status、degree |
| 三笔结构 `Structure` | 包装 `structure_stats.StructureWindow`；分类逻辑复用不重写 | window、legs、direction（第一笔）、bias（形状趋势）、structure_high/low、overlap、`known_at`、status |
| 重叠区 `Overlap` | 三笔的共同价格区 | low、high、width、width_atr、ratio |
| 结构突破 `StructureBreak` | 收盘越过三笔结构的 high/low | kind（BOS/CHoCH）、direction、level_price/kind、break_distance_atr、bars_since_known、reclaim_within_bars |
| 级别代理 `LegDegree` | 笔幅度分层：<4 / 4–6 / 6–9 / 9–14 / >=14 ATR | MINOR/SMALL/MEDIUM/LARGE/MAJOR |

不变式：

1. 所有对象带 `known_at`（笔 = 终点折点 `confirm_index`，结构 = 末折点 `confirm_index`）；
   末笔/末结构为 provisional，`amplitude_atr` / `width_atr` 为空，不参与结构突破。
2. `direction` 是第一笔方向（U-D-U=+1、D-U-D=-1），只描述形状；BOS/CHoCH 按
   `bias`（RISING=+1、FALLING=-1、收敛扩散=0）判定，无趋势记 BOS。
3. 长度一律 ATR 归一化，锚点用 `confirm_index` 的 ATR；标签一律走 `pivot_label`
   （ATR(8) + 0.1 ATR），provisional 笔的 `end_label` 为 NA。
4. 每个结构只产生首个边界突破；扫描区间为 `[known_at, 下一个不重叠结构的 known_at)`。
5. 重叠滚动窗口按“起点不早于上一个保留窗口的终点折点”去重；部分窗口及其折点
   level 不进入结构突破层，单折点 level 突破仍由 `structure_breakout.py` 覆盖。

## ZigzagSegment（L4.7，派生对象，不落库）

`ZigzagPivot` 的段视图，供「段内首个 FVG」这类查询使用；不改变折点语义。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| start_index | int | 段首突破根（含） |
| end_index | int | 段尾（含）；下一段突破根的前一根 |
| pivot | ZigzagPivot | 该段极值折点；`pivot.confirm_index` 即段确认根 |

不变式：

1. `start_index <= pivot.index <= end_index`，`end_index = confirm_index - 1`（已确认段）；
   末段未确认时 `end_index = n - 1`。
2. 相邻段共享边界：`segments[k].end_index + 1 == segments[k+1].start_index`。
3. `segments` 与 `pivots` 一一对应、顺序相同；`pivots[k] is segments[k].pivot`。

## 缠论结构对象（L4.5b，派生对象，不落库）

实现位于 `analysis/chanlun/`，口径见 `.memory/55-chanlun-indicator-spec.md`。
笔不是 K 线分型笔，而是 `ZigzagPivot` 相邻折点之间的腿；线段、中枢、走势、背驰、
买卖点全部由 confirmed 笔/线段推导。

枚举：

| 枚举 | 取值 |
| --- | --- |
| `BiDirection` | `UP = "up"` / `DOWN = "down"` |
| `ZhongshuRelation` | `NONE` / `UP_TREND` / `DOWN_TREND` / `EXPANSION` |
| `TrendKind` | `UP` / `DOWN` / `CONSOLIDATION` |
| `DivergenceKind` | `TREND` / `CONSOLIDATION` |
| `SignalKind` | `BUY1` / `SELL1` / `BUY2` / `SELL2` / `BUY3` / `SELL3` |

### Bi

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| start_index | int | 起点折点所在 K 线位置 |
| end_index | int | 终点折点所在 K 线位置 |
| start_price | float | 起点折点价格 |
| end_price | float | 终点折点价格 |
| direction | BiDirection | `LOW → HIGH = up`；`HIGH → LOW = down` |
| confirmed | bool | 终点折点是否已确认 |
| known_index | int \| None | 该笔可知的 K 线位置 = 终点折点 `confirm_index`；未确认时为 `None` |

### Segment

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| start_index / end_index | int | 首笔起点折点 / 末笔终点折点位置 |
| start_price / end_price | float | 首笔起点价 / 末笔终点价 |
| direction | BiDirection | 线段方向 |
| bi_start / bi_end | int | 包含的笔在 `bis` 中的起止下标（闭区间） |
| bi_count | int | 包含笔数，必须为奇数且 ≥3 |
| confirmed | bool | 是否已完成 |
| known_index | int \| None | 确认分型第三元素所在笔的 `known_index` |

### Zhongshu

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| start_index / end_index | int | 首条成员线段起点 / 末条成员线段终点 |
| zg / zd | float | 中枢区间上/下沿：`min(high_i)` / `max(low_i)`，形成后不变 |
| gg / dd | float | 中枢内最高/最低：延伸时更新 |
| segment_start / segment_end | int | 成员线段在 `segments` 中的起止下标 |
| segment_count | int | 成员线段数，≥3 |
| relation | ZhongshuRelation | 相对前一个中枢，按 `[ZD, ZG]` 区间判定：`up_trend` / `down_trend` / `expansion` / `none` |
| confirmed | bool | 第 3 条成员线段是否已确认 |
| known_index | int \| None | 第 3 条成员线段的 `known_index` |

### TrendSpan

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| kind | TrendKind | `up` / `down` / `consolidation` |
| start_index / end_index | int | 走势起止 K 线位置 |
| zhongshu_start / zhongshu_end | int | 包含的中枢在 `zhongshus` 中的起止下标 |
| zhongshu_count | int | 中枢数量，≥1 |
| confirmed | bool | 最后一个中枢是否已确认 |
| known_index | int \| None | 最后一个中枢的 `known_index` |

### Divergence

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| index / price | int / float | 背驰点 K 线位置与价格 |
| kind | DivergenceKind | `trend` / `consolidation` |
| direction | BiDirection | 背驰段方向 |
| area_a / area_c | float | A/C 段 MACD 柱面积 |
| ratio | float | `area_c / area_a` |
| known_index | int \| None | C 段 `known_index` |

### ChanlunSignal

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| index / price | int / float | 信号 K 线位置与价格 |
| kind | SignalKind | `buy1/sell1/buy2/sell2/buy3/sell3` |
| source | str | `divergence` / `zhongshu` / `bi` |
| confirmed | bool | 是否已确认 |
| known_index | int \| None | 触发对象确认的 K 线位置 |

### ChanlunResult

`bis`、`segments`、`zhongshus`、`trends`、`divergences`、`signals` 六个元组 +
`version`（`chanlun-v1`）。不持有 DataFrame，不落库。

不变式：

1. `Bi` 的 `start_index < end_index`；相邻笔方向严格交替；线段包含笔数为奇数。
2. `confirmed=True` 蕴含 `known_index is not None`。笔/线段/背驰/信号要求
   `known_index >= end_index`；中枢与走势段的 `known_index` 是首次可知时点，
   延伸后允许 `known_index < end_index`。
3. 只有 confirmed 笔进入 `build_segments`；只有 confirmed 线段进入中枢/走势/背驰/信号。
4. `Zhongshu` 满足 `segment_count >= 3`、`gg >= zg > zd >= dd`；`ZG/ZD/start_index`
   形成后不变，延伸只改 `end_index`/`GG/DD`。中枢关系按 `[ZD, ZG]` 判定：
   后 `ZD > 前 ZG` 为 `up_trend`，后 `ZG < 前 ZD` 为 `down_trend`，其余为 `expansion`。
5. `TrendSpan` 只描述 `up`/`down`/`consolidation`，不递归构建更高级别中枢。
6. 信号只来自 confirmed 对象；未确认对象不得产生信号。
7. 扩展未来 K 线不改变已确认对象；中枢只允许 end 变长与 GG/DD 更新。线段例外：
   反向段尚未确认时，终点与 `known_index` 可继续刷新；结构（起止/方向/笔数）在反向段
   确认后不再变化。
8. API 层把 `index`/`known_index` 映射为 UTC epoch 秒，不改变领域对象语义。
9. `build_bis` 对 high≤low 的异常腿抛 `ValueError`，不做静默修复；实测 24 个缓存品种
   1h/4h、1400 条腿未出现。
10. 线段终点在反向段确认前保持该方向的最后一个极值：下降段的低点、上升段的高点持续刷新；
    失败反弹后的新低/新高使候选终点失效并延伸；合并特征元素的终点取元素内实际极值笔；
    `known_index` 取当前候选确认与反向段候选确认的较晚者。

## FibRetraceEvent（派生对象，不落库，诊断研究）

以三根连续已确认 zigzag 腿 `(s_prev, s_base, s_retrace)` 定义一个回撤事件：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| direction | int | `-1` 下降笔（度量反弹）/ `+1` 上升笔（度量回调） |
| base_start_price | float | 前一笔起点：下降笔取前高 `H`，上升笔取前低 `L` |
| base_end_price | float | 前一笔终点：下降笔取 `L`，上升笔取 `H` |
| retrace_end_price | float | 反弹笔终点（高点）或回调笔终点（低点） |
| ratio | float | `(retrace_end - base_end) / (base_start - base_end)`，可 <0 或 ≥1 |
| bucket | str | 按 `FibRetraceSpec.levels` 分桶，左闭右开 |
| confirm_index | int | 反弹/回调笔的 `confirm_index`，即事件可知时点 |
| strokes | tuple[StrokePierce, ...] | 后续第 1/2/3 根同向笔的刺破结果 |

不变式：

1. 事件只使用 `confirmed=True` 且 `confirm_index <= as_of_index` 的三根腿。
2. `ratio` 的分母是前一笔幅度 `|base_start - base_end|`，恒正。
3. 分桶边界固定 `0.236 / 0.382 / 0.5 / 0.618 / 0.786 / 1.0`；
   `<0` 与 `>=1` 单列，不并入相邻桶。
4. "刺破" = 该腿 `[start_index, end_index]` 内逐根 `low`（下降笔）或
   `high`（上升笔）越过前一笔端点。腿内极值即腿 `pivot.price`，因此与端点比较等价。
5. 后续同向笔未确认或 `confirm_index > as_of_index` 时，该笔及其后各笔
   记 `observed=False`（右截尾），不计入分母。
6. 相邻事件观察窗口重叠：同一根同向笔既是事件 A 的第 k 根，也是事件 B 的前一笔；
   描述性概率可直接看，但样本不独立，不得按二项分布做显著性检验。

## Swing（L4.5b，派生对象，不落库）

SMC 结构事实层：5 根分形（`left_bars=2`、`right_bars=2`）识别的高低点。
与 `ZigzagPivot` 的区别：折点由 AlphaTrend 趋势段给出、必然交替；摆动点由局部极值给出，
**可以连续同类**，且不依赖指标层。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| index | int | 极值 K 线位置 |
| confirm_index | int | 可知时刻 = `index + right_bars` |
| kind | PivotKind | `LOW = -1` / `HIGH = 1`，与 zigzag 共用同一枚举 |
| price | float | 高点取 `high[index]`，低点取 `low[index]` |
| amplitude_atr | float | 与之前最近一个已确认反向摆动点的距离 / `ATR[confirm_index]` |

不变式：

1. `index + right_bars <= len(df) - 1`；右侧不足 `right_bars` 的极值不产出。
2. 判定为两侧严格比较（`>`），因此等高点在 `smc-v1` 不成点，也不构成流动性池。
3. `confirmed=True` 的摆动点一经产出不再改变；不因后续出现更极端同类点而删除历史点。
4. `amplitude_atr` 只与**已确认且 `index` 更早**的反向点比较；没有反向点时整点丢弃。
5. 价格 ZigZag（LTH 折点，`analysis/price_zigzag.py`）复用 `Swing`：`confirm_index` 可以等于 `index`（同根触发）；首个折点的 `amplitude_atr` 取极值之前的反侧运行极值，后续折点取前一个折点；严格交替由构造保证。

## StructureEvent（SMC 结构事实，派生对象，不落库）

BOS / CHoCH = 已确认摆动点被**收盘价**突破。只描述结构状态变化，不产生交易信号。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| kind | StructureEventKind | `bos` 顺势延续 / `choch` 逆势反转 |
| index | int | 突破根下标 |
| close | float | 突破根收盘价 |
| level_price | float | 被破摆动点的价格 |
| level_kind | PivotKind | `HIGH` / `LOW` |
| level_index | int | 被破摆动点的极值根 |
| level_confirm_index | int | 被破摆动点的可知时刻 |
| trend_before | TrendBias | 突破前的结构方向 |
| trend_after | TrendBias | 突破后的结构方向（即事件方向） |

不变式：

1. `level_confirm_index < index`；事件只使用 `<= index` 的数据。
2. 第 `i` 根只吸收 `confirm_index < i` 的 Swing，与 `first_pierce_map` 同时点口径。
3. 上破要求 `close > level_price`；下破要求 `close < level_price`。影线刺破不算。
4. 趋势未确定（`NEUTRAL`）时首次突破记为 `BOS`；趋势已确定时顺势为 `BOS`、逆势为 `CHoCH`。
5. 摆动点在确认时若已被收盘穿越（高点 `close[confirm_index] > price`，低点镜像），属于陈旧 level，直接丢弃，不参与后续突破。
6. 同一根最多一个事件；被破一侧所有低于（高于）突破收盘的未消费 level 一并消费，避免陈旧 level 再次触发。收盘突破 + 因果确认下，同一根同时突破上下两个有效 level 不可能发生；代码保留防脏数据的双向分支，但不作为有效场景。

## VolumeBreakoutEvent（放量突破 zigzag 折点，派生对象，不落库）

`analysis/volume_breakout.py` 的事件：已确认 AlphaTrend Zigzag 折点被**收盘价**突破，
并度量突破后第 k 个同向折点的离开幅度。与 `ZigzagStructureBreak` 的区别是：
每侧只保留最近一个未消费 level 且显式丢弃陈旧 level，事件带量能倍数与后续折线观测。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| direction | int | `+1` 上破 / `-1` 下破 |
| index / close | int / float | 突破根与收盘价（研究起点） |
| level_price / level_kind | float / PivotKind | 被破折点价格与类型 |
| level_index / level_confirm_index | int / int | 折点极值根与可知时刻 |
| bars_to_breakout | int | 突破根 − level 可知时刻 |
| volume_ratio | float | 突破根成交量 / 前 `lookback` 根均量 |
| is_volume_surge | bool | `volume_ratio >= volume_multiple` |
| legs | tuple[ForwardLeg, ...] | 后续第 1..k 个同向折点的离开幅度 |

`ForwardLeg`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| horizon | int | 第几根同向折线（1 起） |
| observed | bool | 折点是否已确认且不晚于 as-of |
| pivot_index / pivot_price | int \| None / float \| None | 同向折点极值根与价格 |
| bars | int \| None | 突破根到折点极值根的 K 线数 |
| excursion_pct | float \| None | 方向化离开比例：向上 `(price - close) / close`，向下镜像 |
| confirm_index / confirm_price | int \| None / float \| None | 折点确认根与该根收盘价 |
| confirm_excursion_pct | float \| None | 确认时价格相对突破起点的方向化离开比例，可能为负 |

不变式：

1. 事件只使用 `confirmed=True` 且 `confirm_index <= as_of_index` 的折点。
2. 每侧只保留最近一个未消费折点；同侧新折点直接替换旧 level，避免一次连续行情重复计数。
3. 折点确认当根收盘已在另一侧（高点 `close > price`，低点镜像）时视为陈旧，直接丢弃并计数。
4. 突破要求收盘价严格越过 level，影线不算；突破根当根消费该侧 level。
5. 均量窗口为 `[index - lookback, index)`，不含突破根；均量非正或数据不足时跳过事件并计数，但 level 已被消费。
6. 后续同向折点必须 `index > 突破根`；不足 k 个时该 horizon 记 `observed=False`（右截尾），不计入分母。
7. 确认时口径使用折点 `confirm_index` 的收盘价，与极值口径的差值即"折点确认滞后"的成本；该值可为负。
8. 相邻事件共享折点与后续腿，样本不独立；描述性统计不得按二项分布做显著性检验。

## ZigzagStructureBreak（Zigzag 结构突破，派生对象，不落库）

`analysis/structure_breakout.py` 的 BOS/CHoCH 事件：已确认 AlphaTrend Zigzag 折点被
**收盘价**突破。与 `StructureEvent` 的区别是 level 来源为 Zigzag，且只保留最近一个
已确认高点/低点，不做全历史 level 消费。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| kind | StructureEventKind | `bos` 顺势延续 / `choch` 逆势反转 |
| direction | int | `+1` 上破 / `-1` 下破 |
| index / close | int / float | 突破根与收盘价 |
| level_price / level_kind | float / PivotKind | 被破折点价格与类型 |
| level_index / level_confirm_index | int / int | 折点极值根与可知时刻 |
| level_label | PivotLabel | 相对前一个同类已确认折点：HH/HL/LH/LL/EQH/EQL/NA |
| level_delta_atr | float \| None | 与前一个同类折点的价格差 / ATR |
| break_distance_atr | float | 收盘越过 level 的距离 / ATR |
| bars_since_confirm | int | 突破根 − level 可知时刻 |
| trend_before / trend_after | TrendBias | 突破前后的结构方向 |
| structure_stop | float \| None | 最近反向折点；做多取 LOW，做空取 HIGH |
| stop_distance_atr | float \| None | 入场到结构止损 / ATR |
| reclaim_within_bars | bool \| None | 事后标签：`reclaim_bars` 根内收盘是否回到 level 内 |

不变式：

1. 第 `i` 根只吸收 `confirm_index < i` 的已确认折点；未确认折点不参与。
2. 同侧只保留最新折点；新折点替换旧折点，旧 level 不再触发。
3. 每个 level 只消费一次；消费后要等同侧新折点确认才能再次触发。
4. 收盘突破，影线不算；`buffer_atr` 要求越过 level 至少该 ATR 倍数。
5. `structure_stop` 不是被破 level 本身；若止损落在入场价错误一侧则置空。
6. `reclaim_within_bars` 是事后标签，不参与信号，只用于研究分层。

## RetestEvent（破位后回抽守住，派生对象，不落库）

`analysis/retest.py` 的派生事件：`ZigzagStructureBreak` 之后，价格在窗口内
**影线触碰被破 level、收盘仍守住**，于该根收盘入场。与 `ZigzagStructureBreak`
的区别是它不产生新方向，只给已有破位事件一个更晚的入场根。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| source | StructureBreakEvent | 触发本次回抽的 level 破位事件 |
| index | int | fill 根（回抽守住根） |
| lag | int | fill 根 − 破位根，恒 >= 1 |
| entry | float | fill 根收盘价 |
| level_price | float | 被破 level |
| direction | int | 与破位方向一致：`+1` 上破 / `-1` 下破 |
| entry_diff_atr | float \| None | `direction × (entry − source.close) / ATR[fill]`；正=更差，负=更优 |
| kind | StructureEventKind | 沿用 source 的 BOS / CHoCH，只读属性 |

不变式：

1. 从破位根后一根开始扫描；只使用 `j` 根及之前的 OHLC，无前视。
2. 上破：`low[j] <= level` 且 `close[j] > level`；下破镜像。必须同一根。
3. 首次收盘穿回 level（上破 `close < level`，下破 `close > level`）即取消，
   后续回抽不再计入。
4. 窗口内出现任何新的 level 破位事件（BOS 或 CHoCH）即取消。
5. 窗口结束仍未 fill 则作废；窗口长度由研究口径固定（当前 1h 20 / 4h 10）。
6. `entry_diff_atr` 只是描述量；ATR 无效时为 None，不影响 fill 判定。
7. 每个 `RetestEvent` 只对应一个 source；source 的 level 不会被本事件再次消费。

## CompressionSpec / 压缩比（派生对象，不落库）

`analysis/compression.py` 的破位前区间压缩度量：

```text
compression[i] = width(high/low, [i−short, i−1]) / width(high/low, [i−long, i−1])
width = max(high) − min(low)
```

| 字段 / 参数 | 类型 | 说明 |
| --- | --- | --- |
| short_window | int | 短窗口根数，默认 10，必须 >= 1 |
| long_window | int | 长窗口根数，默认 40，必须 > short_window |
| compression_ratio(...) | float \| None | 历史不足、宽度非有限或长窗口宽度 <= 0 时为 None |

不变式：

1. 两个窗口都严格在 `index` 之前，不含破位根；`index == long_window` 时
   恰好用满长窗口。
2. 压缩比是宽度比，不是拟合线斜率/R²；与 `RangeShape` 的标签口径不是一回事。
3. 该对象只描述破位前状态，不含方向；tight/loose 阈值属于研究 spec，不写进对象。

## FundingSeries（永续资金费序列，派生对象，不落库）

`evaluation/smc_ob_v2.py` 的资金费序列；`evaluation/perp_bos_funding_report.py`
复用它做永续成本核算。缓存位于 `.data/funding/{symbol}.parquet`，来源为
Binance Vision 月度 `fundingRate` 归档；前向 paper 用 `fapi` REST 增量补齐
最新结算点。时间戳与行情 `time` 同为秒。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| symbol | str | 交易对 |
| times | int64[] | 资金费结算时间（秒） |
| rates | float64[] | 每次结算的费率（小数，不是百分比） |

| 方法 | 语义 |
| --- | --- |
| `cost(entry_time, exit_time, direction, notional)` | `direction × Σrate × notional`，结算点严格在 `(entry_time, exit_time]`；正数=支出，负数=收入 |
| `coverage(start, end)` | 序列首尾覆盖 `[start,end]` 的比例，用于剔除数据缺口事件 |

不变式：

1. 结算点落在入场之前或出场之后都不计入；出场当根不持有到下一次结算。
2. 方向 `+1` 为多、`-1` 为空；正费率对空头是收入，对多头是支出。
3. 覆盖不足时调用方应剔除事件，不得把缺失结算当成 0。
4. 永续与 spot 共用价格历史，但资金费只属于永续；spot 结果不得复用该成本。

## ForwardRecord（前向 paper 记录，落盘 JSONL）

`research/perp_bos_forward.py` 的前向台账记录；每行一个 JSON 对象，
按 `key` 去重，已结算记录不重写。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| key | str | `symbol:signal_time:direction` |
| symbol | str | 交易对 |
| signal_time | int | 信号根的开盘时间（秒），同时是入场根 |
| direction | int | 固定 `-1`（空头） |
| entry / atr | float | 信号根收盘价与 ATR(8) |
| stop / target | float | `entry + 1 ATR` / `entry − 2 ATR` |
| status | str | `open` / `stop` / `target` / `timeout` |
| exit_time / exit_price / bars | int/float/int | 出场时间、价格、持有根数 |
| gross_r / fee_r | float | 毛利 R 与往返成本 R |
| funding_r | float \| None | 资金费 R；正数=支出，负数=收入 |
| funding_status | str | `pending` / `settled` |
| net_r | float \| None | `gross_r − fee_r − funding_r`；资金费未结算时为 None |

不变式：

1. 只有 `signal_time ≥ spec.registered_at` 的信号才允许进入台账。
2. 只有已收盘 bar 才能被扫描或结算；未收盘 bar 先截断。
3. `funding_status != settled` 的记录不参与收益统计。
4. 已结算记录只读；重复运行不得改写 `net_r` 或状态。
5. 改任何 `Spec` 参数即新 spec、新台账，不能沿用旧记录。

## Quote / StopFill / GapStats（L4 执行成本，派生对象，不落库）

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| Quote | symbol / bid / ask / time | 一次 bookTicker 快照；落盘 `.data/execution/book_*.json` |
| StopFill | gap_bp / overshoot_bp | 止损出场的成交区间：开盘穿价（下界）与盘中极值（上界） |
| GapStats | symbol / n / gap_p50 / gap_p90 / gap_share / over_p50 / over_p90 | 一个品种的穿价分布 |
| ScenarioRow | name / extra_bp / net_r / note | 一种执行假设下的重定价结果 |

不变式：`gap_share` 是 gap>0 的比例；`overshoot_bp ≥ gap_bp`；重定价只扣
`extra_bp / stop_pct`，不改信号与出场。

## PortfolioSpec / PortfolioTrade / EquityPoint（L5 paper，派生对象，不落库）

`evaluation/portfolio_paper.py` 把“信号流”翻译成“账户曲线”，只做纸面组合，
不接 live、不进台账。

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| PortfolioTrade | symbol / entry_time / exit_time / r_net / stop_pct / direction | 输入的一笔已结算交易；`stop_pct` 是止损占价格 |
| PortfolioSpec | initial_equity / risk_pct / max_positions / max_total_risk / max_side_risk / max_notional_pct / throttle | 冻结的组合规则 |
| Position | trade / risk_amount / notional / effective_risk_pct | 已开仓，按 `exit_time` 释放 |
| EquityPoint | time / equity / drawdown | 每次结算后的已实现权益与回撤 |
| PaperResult | spec / taken / skipped / equity / final_equity / max_drawdown / skips_by_reason | 一次运行的结果 |

不变式：

1. **按 `exit_time` 释放仓位**，不使用盘中标记市值；回撤是已实现回撤，会低估真实回撤。
2. 单笔风险 = 当前权益 × `risk_pct` × 节流系数；名义 = 风险 / `stop_pct`。
3. 名义超过 `max_notional_pct × 权益` 时**缩减风险**，不改止损。
4. 同向合计风险 ≤ `max_side_risk`；全组合 ≤ `max_total_risk`；并发 ≤ `max_positions`。
5. 节流只影响新仓：回撤 ≥ 10% 半仓、≥ 20% 停新仓；不影响已开仓。
6. 权益只在结算时复利；同一时刻多笔结算按 `exit_time`、`symbol` 排序。

## DealingRange（SMC 成交区间，派生对象，不落库）

由最近一个已确认摆动高点与最近一个已确认摆动低点构成的区间，用于标注溢价/折价位置。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| high / low | float | 最近确认高点 / 低点价格 |
| high_index / low_index | int | 两个摆动点的极值根 |
| high_confirm_index / low_confirm_index | int | 两个摆动点的可知时刻 |
| equilibrium | float | `(high + low) / 2` |
| premium_low | float | `low + (0.5 + band) × width` |
| discount_high | float | `low + (0.5 - band) × width` |
| zone | DealingZone | `premium` / `equilibrium` / `discount` |
| start_index | int | `min(high_index, low_index)`，绘制左端 |
| confirm_index | int | `max(high_confirm_index, low_confirm_index)`，区间可知时刻 |
| as_of_index | int | 判定 zone 的收盘下标 |
| width_atr | float \| None | 区间宽度 / ATR；ATR 无效时为 None |

不变式：

1. 两个摆动点都必须 `confirm_index <= as_of_index`，否则返回 None。
2. `high > low`；单边或反向区间返回 None。
3. `zone` 边界含端点：`close >= premium_low` → premium；`close <= discount_high` → discount；其余 equilibrium。
4. `start_index <= confirm_index <= as_of_index`。

## LiquidityPool（SMC 流动性事实，派生对象，不落库）

未扫的摆动点流动性，以及等高等低聚类。只用于图表标注；目标选择仍走 `analysis/pools.py`，两者不得混用。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| kind | LiquidityKind | `swing_high` / `swing_low` / `equal_highs` / `equal_lows` |
| price | float | 代表价：单点为摆动点价格；高点簇取最大 high，低点簇取最小 low |
| price_low / price_high | float | 簇的价格范围；单点时二者相等 |
| index | int | 代表摆动点下标 |
| confirm_index | int | 可知时刻；簇取成员最大 `confirm_index` |
| member_count | int | 成员数；单点 = 1 |
| member_indices | tuple[int, ...] | 簇成员下标；单点 = `(index,)` |
| swept_index | int \| None | 首次被刺破的 K 线；None 表示未扫 |

不变式：

1. 只使用 `confirm_index <= as_of_index` 的摆动点。
2. 单点池的 `swept_index` 来自 `first_pierce_map`；刺破判定要求 `confirm_index < index`。
3. 等高等低聚类按同类 Swing 的 `(price, index)` 排序，以簇内首个成员价格为锚，价格差 `<= equal_tolerance_atr × ATR[anchor.confirm_index]`。
4. 簇的 `swept_index` 从 `confirm_index + 1` 起逐根扫描；高点簇要求 `high > price`，低点簇要求 `low < price`。
5. 已入簇的成员不再输出单点池；输出按 `(confirm_index, price, kind)` 排序。
6. 该对象不参与 `nearest_pool` / `resolve_target`，不进入 `evaluation/`。

## LiquiditySweep（H4 的触发对象，派生对象，不落库）

扫单 = 价格插针突破一个已确认摆动点后收盘收回。入场在收回根收盘，止损在扫针外侧，
因此风险单位天然宽于 1 ATR。规则见 `.memory/04-evaluation.md` 第二十五节
（`smc-sweep-v1`）。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| role | EventRole | `primary` 本体 / `control` 对照；对照组是"回踩未破"的同几何样本 |
| pair_id | str | `{symbol}:{interval}:{swing_index}`，sweep 与 control 共用 |
| direction | int | 多头扫单 +1（扫掉卖方流动性），空头 -1 |
| trigger_index / trigger_time | int | 首次刺破且收盘收回的那根 |
| swing_index / swing_confirm_index / swing_price | int / int / float | 被扫的摆动点 |
| sweep_extreme | float | 扫针极值：多头为 `low[trigger]`，空头为 `high[trigger]` |
| entry_price / stop_price / target_price | float | 入场 = `close[trigger]` |
| risk / risk_atr / rr | float | 风险以入场到止损的真实距离计，R 用它归一 |
| target_swing_index | int \| None | `target_rule=pool` 时的目标摆动点；固定 R 档为 None |

不变式：

1. 一个摆动点最多产生一个事件；首次刺破即消费，之后无论收回与否都不再判定。
2. `direction * (entry_price - swing_price) > 0`；多头止损 `< entry < target`，空头镜像。
3. `risk > 0`、`risk_atr ∈ [min_risk_atr, max_risk_atr]`、`rr >= min_rr`，否则不进事件。
4. 目标摆动点必须 `confirm_index < trigger_index`，且 `max(high[confirm+1..trigger]) < target`。
5. 对照组与 sweep 同 `pair_id`、同方向、同止损/目标公式，且 `low[control] >= swing_price`。
6. `OPEN`（数据结束仍未触发屏障）不进入统计。

`ExclusionCounts` 记录 `candidates / close_through / ambiguous / min_risk / risk_cap /
no_target_pool / rr_below_min / no_control`，用于 fill-rate 口径：被过滤的事件必须进入分母。

## OrderBlock（SMC2 的触发对象，派生对象，不落库）

订单块 = 位移腿里最后一根反向 K 线，价格回踩该 K 线区间时入场。规则见
`.memory/04-evaluation.md` 第二十六节（`smc-ob-v1`）。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| side | OrderBlockSide | `bullish` / `bearish` |
| role | EventRole | `primary` 本体 / `control` 同色对照（与 SMC1 共用同一枚举） |
| pair_id | str | `{symbol}:{interval}:{ob_index}:{side}`，本体与对照共用 |
| swing_index / swing_confirm_index | int | 位移腿起点（已确认摆动低/高点） |
| prior_swing_index / prior_swing_price | int / float | 被突破的前一个反向摆动点 |
| break_index | int | 收盘突破 `prior_swing_price` 的那根 |
| ob_index | int | 订单块 K 线位置 |
| zone_low / zone_high | float | 订单块区间（该 K 线的 low/high） |
| trigger_index / trigger_time | int | 首次回踩且收盘未击穿区间的那根 |
| entry_price / stop_price / target_price | float | 入场 = `close[trigger]`；止损在区间外侧 0.25 ATR |
| risk / risk_atr / rr | float | R 以入场到止损的真实距离归一 |
| target_swing_index | int \| None | `target_rule=pool` 时的目标摆动点 |

不变式：

1. `swing_index <= ob_index < break_index <= trigger_index`。
2. 多头 `zone_low < zone_high < entry`，止损 `< zone_low`；空头镜像。
3. `break_index` 之前（含）没有任何一根收盘击穿区间远端；一旦击穿即 `invalidated`。
4. 同一个 `ob_index + side` 只产生一个事件；重复丢弃。
5. 对照与本体同 `pair_id`、同方向、同止损/目标公式，区间来自同一腿的最后一根同色 K 线。
6. `OPEN` 不进入统计。

`OrderBlockExclusions` 记录 `candidates / no_prior_swing / short_leg / no_break / no_ob /
invalidated / expired / duplicate / min_risk / risk_cap / no_target_pool / rr_below_min /
no_control`。

## Fvg（HTF 位置事实，派生对象，不落库）

FVG = 三根 K 线的无重叠缺口。看涨 `low[i] > high[i-2]`，区间
`[high[i-2], low[i]]`；看跌 `high[i] < low[i-2]`，区间 `[high[i], low[i-2]]`。
规则见 `.memory/18-preregistration-alpha-double-break-fvg.md`。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| side | FvgSide | `BULLISH` / `BEARISH` |
| formed_index | int | 第三根（位移根）的 HTF 下标 |
| expires_index | int | 开区间上界；`formed_index <= b < expires_index` 才有效 |
| gap_low / gap_high | float | 缺口区间；`gap_low < gap_high` |
| height_atr | float | `(gap_high - gap_low) / ATR[formed_index]` |

不变式：

1. `expires_index = min(length, formed_index + max_age_bars + 1, 首次失效根)`。
2. 失效 = 形成后第一根收盘越过远端：看涨 `close < gap_low`，看跌 `close > gap_high`；
   影线穿越不算。
3. 最小缺口 `height_atr >= min_gap_atr`（默认 0.25）；不足直接丢弃。
4. LTF 信号只能使用**严格早于**其收盘的 HTF：同一时刻收盘的 HTF 返回前一根，
   避免同刻前视。
5. 同一信号有多个同向、有效、包含收盘价的 FVG 时，取 `formed_index` 最大的那个。
6. 该对象不计算收益，不参与 P2 Tier；只作为策略入场过滤的事实输入。

## Leg（L3.5，派生对象，不落库）

一条腿 = 两个已确认折点之间的量化线段。**腿是相似性编码（L4b）的原子单位**，
`ZigzagPivot` 只描述"在哪里转折"，不描述"这一腿有多重"。规则形态（L4a）直接消费折点
窗口，不经过该合并流程，原因见 `PatternMatch` 一节。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| start_index | int | 起点折点 `index` |
| start_price | float | 起点折点 `price` |
| end_index | int | 终点折点 `index` |
| end_price | float | 终点折点 `price` |
| confirm_index | int | 终点折点的 `confirm_index`；即该腿**可知**的 K 线位置 |
| direction | LegDirection | `UP = 1` / `DOWN = -1`，由价格大小关系决定 |
| amplitude | float | `abs(end_price - start_price)`，价格绝对幅度 |
| amplitude_atr | float | `amplitude / atr[end_index]`，跨品种可比的归一化幅度 |
| duration_bars | int | `end_index - start_index`，至少 1 |
| retrace_ratio | float \| None | `amplitude / 前腿.amplitude`；无前腿或前腿幅度为 0 时 `None` |

`LegDirection` 与 `PivotKind` 是两个枚举，不互相复用：前者描述线段方向，后者描述折点类型，
数值恰好同号属于巧合，不得依赖。

不变式：

1. `start_index < end_index < confirm_index`。
2. `direction` 严格交替（UP → DOWN → UP …）。
3. 相邻腿首尾相接：`legs[k].end_index == legs[k+1].start_index` 且价格相等。
4. 每条输出腿都满足 `LegSpec` 门槛：`amplitude_atr >= min_amplitude_atr` 且
   `duration_bars >= min_duration_bars`。
5. **输出腿一经产出不再改变**：其两端折点均已确认，ATR 与幅度取值已固定。

### 噪声处理：合并而非丢弃

不达门槛的腿如果直接删除，会破坏方向交替（出现两条同向腿）。正确做法是**与后继腿合并**：
丢掉中间的折点，由 `legs[k].start` 直接连到 `legs[k+1].end`，方向取后继腿方向，门槛重新评估。

- 合并只消耗已确认折点，因此**不引入未来函数**。
- 末腿没有后继可合并，故**挂起不输出**，等下一折点到来再判。代价是编码比折点再滞后一条腿，
  这是保证"所有输出腿都达标"必须付的代价。

### `retrace_ratio` 与原文 `z` 的对应

原文的 `z = (L₂ − L₀) / (H₁ − L₀)` 与 `retrace_ratio = (H₁ − L₂) / (H₁ − L₀)` 满足
`z = 1 − retrace_ratio`，二者是同一个量。**只保留 `retrace_ratio`**：0 = 完全回撤到前一起点，
1 = 未回撤（新高/新低），与斐波那契口径一致，避免两个语义并存。

## StructureWindow（L3.6，派生对象，不落库）

一个可比较、可检索的"当前结构"。它是 L4a 与 L4b 的**唯一共享契约**：规则形态与相似性引擎
必须消费同一份编码，不得各自实现归一化。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| as_of_index | int | 决策时点 = 锚腿（末腿）的 `confirm_index` |
| legs | tuple[Leg, ...] | 定长 `spec.leg_count`，时间升序 |
| features | tuple[float, ...] | 定长连续特征向量，L4b 的匹配主键 |
| symbols | tuple[Symbol, ...] | 与 legs 等长的离散符号，**仅供过滤与展示** |
| encoder_version | str | 编码器版本；语料库必须按版本分区 |

### Symbol

高点的符号集是 `HH / EH / LH`，低点是 `HL / EL / LL`：`kind` 已经决定前后缀，
所以并不是四个互斥字母，而是 6 个取值。

| 符号 | 判定（与**前一个同类折点**比较，`Δ = (price_k − price_{k−2}) / atr[index_k]`） |
| --- | --- |
| `HH` / `HL` | `Δ > +epsilon_atr`（高点更高 / 低点更高） |
| `EH` / `EL` | `abs(Δ) <= epsilon_atr`（等高 / 等低，支撑阻力的精确测试） |
| `LH` / `LL` | `Δ < -epsilon_atr`（高点更低 / 低点更低） |

容差以 ATR 归一化：绝对价格容差跨品种、跨周期不可比。

### 特征布局（`leg_count = 3` 的默认布局，共 6 维）

| 下标 | 含义 |
| --- | --- |
| 0 | 末腿方向 `+1 / -1`（方向严格交替，一个符号即可还原全序列） |
| 1–3 | 三条腿的 `amplitude_atr`（时间升序） |
| 4–5 | 第 2、3 条腿的 `retrace_ratio`（第 1 条腿无窗口内前腿，不取） |

维度上界 **6**，是硬约束：更高维度会使距离集中、最近邻失去意义。增删特征必须提升
`encoder_version` 并重建语料库；不同版本的特征严禁混用。

### 生成前提

- 输入腿数不足 `spec.leg_count`，返回 `None`（历史不够，不产出窗口）。
- `symbols` 需要窗口外**再前一个同类折点**，因此 `encode_window` 接收完整 `pivots`
  而不只是窗口内的腿；无法计算符号时同样返回 `None`，不产出半成品窗口。

## PatternMatch（L4a，派生对象，不落库）

规则形态的一次命中。**L4a 直接消费折点窗口，不经过 Leg / StructureWindow**：

- `build_legs` 会合并小腿并挂起末腿，拿不到「形成中」的末折点，也会丢掉小回撤的
  右肩与颈线第二触点。
- 头肩 4 腿、三角/楔形 5 腿，固定 3 腿的 `StructureWindow` 表达不了。
- 前端 zigzag 由原始折点连线，形态顶点必须来自同一批折点，否则骨架与画面不一致。

### 枚举

| 枚举 | 取值 |
| --- | --- |
| `PatternKind` | `head_shoulders_top / head_shoulders_bottom / double_top / double_bottom / symmetric_triangle / rising_wedge / falling_wedge` |
| `PatternDirection` | `bullish / bearish / neutral` |
| `PatternStatus` | `confirmed / forming` |
| `FormingReason` | `unconfirmed_vertex / no_breakout` |
| `VertexRole` | `left_shoulder / head / right_shoulder / neckline / first_peak / second_peak / first_trough / second_trough / high / low` |
| `GuideRole` | `neckline / upper / lower` |

### 字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | str | `{kind}-{first_index}-{last_index}`，前端保持选中态 |
| kind | PatternKind | 形态类型 |
| direction | PatternDirection | 看涨/看跌/中性；三角 forming 时为中性 |
| status | PatternStatus | `confirmed` / `forming` |
| forming_reason | FormingReason \| None | 仅 forming 有值 |
| score | float | 0..1，仅排序与展示，不设门槛 |
| start_index / end_index | int | 窗口首/末折点的 `index` |
| confirmed_at_index | int \| None | 形态可知时点；forming 为 None |
| points | tuple[PatternVertex, ...] | 关键点，按时间升序 |
| guides | tuple[PatternGuide, ...] | 颈线/上轨/下轨，端点可延伸到确认或当前 K 线 |

`PatternVertex(index, price, role, kind)`；`PatternGuide(role, start_index, start_price,
end_index, end_price)`。

### 识别规则

记 `a = atr[window[-1].index]`。腿 `p→q` 有效 = `q.index-p.index >= min_leg_bars`
且 `abs(q.price-p.price)/a >= min_leg_atr`。窗口跨度不超过 `max_span_bars`。

每个候选先过**结构硬条件**（折点序列、腿有效、跨度），
再按连续评分过滤；`min_score` 是唯一对外暴露的形态严格度（默认 0.45，前端滑杆 0–100%）。

| 形态 | 折点窗口 | 结构硬条件 + 软评分 | 触发 / 方向 |
| --- | --- | --- | --- |
| 头肩顶 | `H L H L H` | 硬：头高于两肩 `>=0.5a`；肩差 `<=2.0a`；颈差 `<=3.0a`。软：头高、肩差、颈线倾斜、左右对称性 | 收盘跌破颈线 p1→p3，看跌 |
| 头肩底 | `L H L H L` | 镜像 | 收盘突破颈线，看涨 |
| 双顶 | `H L H` | 硬：双峰差 `<=2.0a`；中间谷低于双峰；前置上涨腿存在。软：峰差、谷深、前腿幅度、对称性 | 收盘跌破水平颈线，看跌 |
| 双底 | `L H L` | 镜像 | 收盘突破水平颈线，看涨 |
| 对称三角形 | `H L H L H L` / `L H L H L H` | 硬：三高点严格递减、三低点严格递增；`width_end < width_start` 且 `>=0.3a`；末顶点仍在轨道内。软：步长、收敛度、对称性 | 突破上轨看涨、跌破下轨看跌；forming 中性 |
| 上升楔形 | 同上 6 点 | 硬：高低点均严格递增；宽度收敛 `width_end < width_start`。软：步长、收敛度、上下轨斜率差、对称性 | 跌破下轨，看跌 |
| 下降楔形 | 同上 6 点 | 硬：高低点均严格递减；宽度收敛。软：同上 | 突破上轨，看涨 |

互斥性由轨道方向保证：三角要求高点降、低点升；楔形要求两线同向。
跨类型**严格包含**时保留较大结构；仅当小结构已确认、大结构仍在形成时才保留小结构，
避免头肩顶被其内部的左半双顶或右半双顶替代。非包含的部分重叠允许共存。

### 状态机

| 状态 | 条件 |
| --- | --- |
| `confirmed` | 窗口全部顶点已确认（`confirmed=True` 且 `confirm_index <= settled`），且末顶点后 `max_breakout_bars`（默认 60）内收盘价越过触发线 |
| `forming` | 结构完成但未突破（`no_breakout`），或末顶点未确认（`unconfirmed_vertex`），且 `last.index >= settled - max_forming_age_bars`（默认 60） |
| 丢弃 | 老结构且从未突破；不进入列表 |

- `settled = len(bars) - 2`，最后一根未收盘 K 线不参与任何判断。
- 只看收盘价，影线穿刺不算突破。
- `confirmed_at_index = max(突破根, 窗口内最大 confirm_index)`，不得早于任何顶点的确认时点。
- `score`：forming 取几何分；confirmed 取 `0.8*几何分 + 0.2*突破强度`，均 clamp 到 `[0,1]`。

### 不变式

1. `start_index` / `end_index` 等于窗口首/末折点下标，所有顶点下标严格递增。
2. `status == confirmed` 当且仅当 `confirmed_at_index is not None`；且
   `confirmed_at_index > end_index`、`<= settled`、`>= 所有 confirm_index`。
3. `status == forming` 当且仅当 `forming_reason is not None` 且 `confirmed_at_index is None`。
4. guide 端点下标落在 `[start_index, max(end_index, settled)]`；forming 的末折点可能晚于 `settled`。
5. 同类型两条命中不共享 `>=2` 个折点（贪心按 `score desc, end_index desc` 去重）。
6. 任何状态判断只使用 `<= settled` 的收盘价与 `confirm_index`，不读取未来；
   末折点位于 `settled` 之后时只能输出 forming，不能输出 confirmed。

## EntryPlan（L4c，派生对象，不落库）

同一形态可以挂多种入场；入场只返回**已触发**的计划，未触发返回 `None`，由评估层计入
fill rate。所有入场必须晚于 `pattern.confirmed_at_index`，且只用已收盘 K 线。

| 模式 | 触发 | 入场价 |
| --- | --- | --- |
| `breakout` | 形态确认根收盘越过颈线/趋势线 | 确认根收盘 |
| `retest_neckline` | 确认后在 `max_retest_bars` 内触及颈线（容差 `retest_tolerance_atr`），并收盘回到突破方向 | 回抽确认根收盘 |
| `retest_continuation` | 有效回抽后，收盘跌破回抽低点（做空）/突破回抽高点（做多） | 二次突破收盘 |
| `alpha_retest` | 确认后出现**反向** `is_breakout`（回抽），随后收盘跌破/突破 `alpha_value` | AlphaTrend 失守根收盘 |
| `alpha_resumption` | `alpha_retest` 之后出现**同向** `is_breakout` | 同向翻转根收盘 |

字段：`mode / pattern_id / kind / direction / entry_index / entry_price / neckline_price /
retest_index / retest_extreme / pullback_index / alpha_loss_index / resumption_index`。

`EntrySpec`：`max_retest_bars=30`、`max_alpha_wait_bars=60`、
`retest_tolerance_atr=0.25`。回抽/AlphaTrend 等待窗口从确认点起算，超时即无入场。

不变式：

1. `entry_index >= pattern.confirmed_at_index`，且 `< len(bars)`。
2. 回抽/延续只用 `<= entry_index` 的已收盘 K 线；不读取未来。
3. `retest_continuation` 的触发位来自有效回抽窗口的极值，不是回抽之前的低点/高点。
4. `alpha_resumption` 必须先有反向 `is_breakout` 与 AlphaTrend 失守，不能跳过回抽直接入场。
5. 未触发返回 `None`；不返回“等待中”的半成品计划。

## ExitPlan / TradeResult（L4c，派生对象，不落库）

形态只提供结构；交易计划负责**结构止损、分层止盈、跟踪退出与成交模拟**。入场锚点默认是
`pattern.confirmed_at_index` 的收盘价，也可由 `EntryPlan.entry_index` 覆盖（回抽/延续入场），
方向由形态给出；forming 形态不生成计划。

### ExitSpec

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| stop_atr_floor | 1.0 | 结构止损之外的最小 ATR 距离 |
| stop_buffer_atr | 0.1 | AlphaTrend 止损线的缓冲 |
| max_stop_atr | 2.0 | 结构止损的最大风险距离；超过时按该 ATR 距离截断 |
| min_tp1_atr | 1.0 | TP1 的最小 ATR 距离，避免目标被成本吃掉 |
| tp2_atr | 1.8 | TP2 的 ATR 目标 |
| tp1_fraction / tp2_fraction / runner_fraction | 0.5 / 0.3 / 0.2 | 分层仓位；无 TP2 时 runner 合并 TP2 份额 |
| move_stop_to_breakeven | True | TP1 成交后止损移到入场价 |
| trail_mode | `alpha_breakout` | runner 的退出方式：反向 is_breakout / 收盘穿越 alpha / Chandelier |
| chandelier_atr | 3.0 | Chandelier 跟踪距离 |
| max_hold_bars | 60 | 最长持仓，和下一个折点确认取较早者 |
| fee / slippage | 0.0005 / 0.0002 | 与 Episode 同一成本口径 |

### 结构止损

- 做空：`stop = max(颈线 + stop_atr_floor*ATR, alpha_value[entry] + stop_buffer_atr*ATR)`
- 做多：`stop = min(颈线 - stop_atr_floor*ATR, alpha_value[entry] - stop_buffer_atr*ATR)`
- 最后用 `max_stop_atr` 截断：做空 `stop = min(stop, entry + max_stop_atr*ATR)`，
  做多 `stop = max(stop, entry - max_stop_atr*ATR)`。这是风险上限，允许止损落在结构位内侧。

颈线优先取形态的 `GuideRole.NECKLINE`；没有颈线时用形态极值。要求 stop 在入场价的正确一侧，
否则退回 `entry ± stop_atr_floor*ATR`。

使用 AlphaTrend 线的理由：颈线 + 1 ATR 在急回抽中很容易被扫掉；`alpha_value` 是同一时刻
已知的动态阻力/支撑，能把止损放在形态噪音之外。首版**不把回抽高低点作为动态止损**：
回抽高点若低于初始止损，等回抽收盘再收紧时价格可能已经打掉初始止损；若高于初始止损，
收紧反而扩大风险。回抽高低点仅作诊断，后续若要动态止损，必须单独验证成交顺序。

### 结构止盈

- **TP1**：入场前已确认的最近反向折点（做空找下方 LOW，做多找上方 HIGH），再与
  `entry ± min_tp1_atr*ATR` 比较：
  - 做空 `tp1 = min(最近前低, entry - min_tp1_atr*ATR)`
  - 做多 `tp1 = max(最近前高, entry + min_tp1_atr*ATR)`
  - 取较远者，保证 TP1 至少覆盖最小 ATR 距离。
- **TP2**：TP1 之外的下一个已确认结构位，或 `entry ± tp2_atr*ATR`，取**较近者**：
  - 做空 `tp2 = max(候选)`（价格较高 = 较近）
  - 做多 `tp2 = min(候选)`（价格较低 = 较近）
  - 没有候选时不设 TP2，其份额并入 runner。
- **runner**：TP1/TP2 后剩余仓位按 `trail_mode` 退出；TP1 后止损移到保本。

### 成交模拟

- 从 `entry_index + 1` 开始逐根判定；时间边界 =
  `min(下一个折点 confirm_index, entry_index + max_hold_bars)`。
- **同一根同时触及止损与止盈时，按止损成交**（与 Episode 的保守假设一致）。
- TP1 与 TP2 可以同根成交；成交后更新剩余仓位与保本止损。
- 超时按边界收盘价退出；所有成交价按屏障价，不做乐观滑点补偿。
- `r_gross = Σ fraction × direction × (fill_price - entry) / ATR`；
  `r_net = r_gross - entry_price*(2*fee + 2*slippage)/ATR`。
- `mfe_atr / mae_atr` 取入场到最后一笔成交之间的最大有利/不利偏移。

### 字段

`ExitPlan`：pattern_id、kind、direction、entry_index、entry_price、atr、stop_price、
tp1_price、tp2_price、neckline_price、有效 tp1/tp2/runner 份额、trail_mode、boundary_index。

`ExitFill`：fraction、index、price、reason（stop / breakeven / tp1 / tp2 / trail / timeout）。

`TradeResult`：plan、fills、r_gross、r_net、mfe_atr、mae_atr、exit_index、final_reason。

### 不变式

1. 只有 `status == confirmed` 且 `confirmed_at_index is not None` 的形态生成计划。
2. TP1 在入场方向的正确一侧且至少 `min_tp1_atr*ATR`；TP2 在 TP1 之外。
3. 所有结构位只来自 `confirm_index <= entry_index` 的折点或入场时已知的 AlphaTrend 值。
4. 各层成交份额之和为 1；无 TP2 时 runner 份额吸收 TP2 份额。
5. 止损优先于止盈；成交顺序确定、可复现。
6. `r_net` 使用全仓位成本；不因分层成交而重复计费。




| 决策 | 结论 | 理由 |
| --- | --- | --- |
| 折点价格 | 极值 K 线的 `low` / `high` | 真实结构极值，与 AlphaTrend 硬止损口径一致 |
| 折点位置 | 极值 K 线，而非突破根 | 突破根只代表方向确认，不代表价格极值 |
| 末段 | 输出临时折点并标记 `confirmed=False` | 实时可用，同时让下游能区分是否可能重绘 |
| 退化腿 | 原样保留，不强制 `high > low` 单调 | 忠实 AlphaTrend 段结构；暂未观察到该情况，出现再处理 |
| 极值并列 | 取最早一根 | 确定性优先，减少末段重绘 |
| `trend == 0` | 忽略，不产生折点 | warmup 无方向，不构成趋势段 |
| 确认时点 | `confirm_index` 放在 `ZigzagPivot` 上，不在腿里反推 | "何时可知"是折点的固有属性；腿只是消费者 |
| 小腿处理 | 与后继腿合并；末腿挂起不输出 | 保持方向严格交替，同时保证所有输出腿达标 |
| ATR 来源 | 由调用方传入 `atr` 数组，L3.5 不 import 指标层 | 纯函数核心；换指标时归一化逻辑不变 |
| 回撤口径 | 只存 `retrace_ratio`，废弃 `z` | `z = 1 − retrace_ratio`，冗余语义会分叉 |
| 符号容差 | 以 ATR 归一化（`epsilon_atr`） | 绝对容差跨品种不可比 |
| 特征维度 | 硬上限 6 维 | 高维下距离集中，最近邻失去区分度 |
| L4a 输入 | 原始折点窗口 + ATR + 收盘价 | 腿合并会丢肩/颈细节；固定 3 腿窗口表达不了 4/5 腿形态 |
| 形态确认 | 结构完成 + 收盘突破触发线 | 仅结构完成会把未突破的失败形态当成既成事实 |
| 形态可知时点 | `max(突破根, 窗口内最大 confirm_index)` | 颈线可能早于右肩确认就破了，只记突破根等于偷看未来 |
| 形态去重 | 同类型共享 `>=2` 个折点抑制；跨类型严格包含时保留较大结构，仅 confirmed 小结构可替代 forming 大结构 | 减少同一结构的重复展示；避免头肩顶被内部双顶替代 |
| 形态评分 | 结构硬条件不合格直接丢弃；通过后按 `score >= min_score` 过滤，`min_score` 是唯一严格度参数 | 次级几何差异只降低评分，不再让形态突然消失 |
| 未收盘 K 线 | `settled = n - 2` | 避免 confirmed 状态随最后一根 K 线抖动 |

## 行情输入（Binance K 线）

Binance `GET /api/v3/klines` 每行字段映射（只取前 6 个）：

| 下标 | Binance 字段 | 内部列 | 转换 |
| --- | --- | --- | --- |
| 0 | open time（毫秒） | `time` | `int(ms) // 1000`，UTC 秒 |
| 1 | open | `open` | `float` |
| 2 | high | `high` | `float` |
| 3 | low | `low` | `float` |
| 4 | close | `close` | `float` |
| 5 | volume | `volume` | `float` |

约束：

- 行数少于 6 个字段视为非法响应，抛 `BinanceError`。
- 空数组视为非法响应（无法计算指标）。
- 最后一根通常是尚未收盘的 K 线，接口原样返回，不做剔除。
- 时间戳全程 UTC+0；前端只做展示，不做时区换算。

## StrategySpec / SignalFrame / StrategyTrade / BacktestRun（L4.7，派生对象，不落库）

一份策略 = 一个稳定的 `id + version + 参数集合`。策略本身是代码，**规格**必须可序列化、可哈希。

### StrategySpec

| 字段 | 说明 |
| --- | --- |
| `strategy_id` | 注册表键，如 `alpha_breakout_flip` |
| `version` | 语义版本；参数含义变化必须升版本 |
| `params` | 数值参数（bool 用 0/1）；用于 `spec_hash` 与台账 `params` |
| `family` | `strategy-{strategy_id}`，台账预算按 family 计 |
| `hypothesis_id` | `{family}:{strategy_id}:{spec_hash[:8]}` |

### SignalFrame / Barriers

四个等长布尔数组：`entry_long / entry_short / exit_long / exit_short`。
信号在**当根收盘**可知，不含未来信息；空信号的策略输出全 False。

可选 `Barriers(stop, target, deadline, trail, trail_stop)` 按入场根给出止损/止盈/到期根
（`NaN`/`-1` 表示没有）；`trail_stop[i]` 是第 i 根收盘可知的结构止损下限，从 i+1 根起
生效且只收紧，`NaN` 表示该根不更新。`SignalFrame` 另带 `position`（`single` /
`independent`）、`frame_end`（`drop` / `mark_open`）、`cooldown_bars`（某方向平仓后
多少根内忽略该方向的新入场；0 表示不冷却）、`max_concurrent`（`INDEPENDENT` 下最多
同时持有的总笔数；0 表示不限；屏障先于入场处理，当根释放的名额可在同一根收盘复用）
与 `max_per_direction`（`INDEPENDENT` 下同一方向最多同时持有的笔数；0 表示不限；
与 `max_concurrent` 同时生效，任一达到上限即丢弃新入场）。`INDEPENDENT` 允许多空
同时在场；`PyramidPlan` 与 `max_concurrent` / `max_per_direction` 互斥；
`SignalFrame.sizing`（`RiskSizingPlan`）与 `PyramidPlan` 互斥。

`Strategy.exit_mode: ExitMode` 声明策略的离场类型，不是可选注释：

| 值 | 含义 | 契约 |
| --- | --- | --- |
| `dynamic` | 入场时不预设价格止损/止盈，行情条件失效才离场 | 必须输出 `exit_*`；不得有价格止损/止盈/移动止损或 `PyramidPlan` |
| `static` | 入场时定好止损/止盈，只等价格触发 | 不得输出 `exit_*`；每个入场根（含限价成交根）必须有价格止损或止盈 |
| `hybrid` | 预设止损/止盈 + 持仓中按行情条件动态离场 | 两类机制并存，不额外限制 |

无入场根时跳过存在性检查（静态的屏障、动态的 `exit_*`），避免空数据误报；
「静态不得输出 `exit_*`」「动态不得声明价格屏障」始终校验。同一根内的离场优先级见
`.memory/04-evaluation.md` 第二十七节。


可选 `PyramidPlan(first_notional, add_notional, max_layers, slot_mode, price_mode,
stop_pct, take_profit_pct, target_net, max_loss_net)` 是逐层加仓的组合规则：首层与
后续层名义、单轮层数上限、层数计数方式（`total` 累计开仓 / `concurrent` 同时持有，
后者在层离场后释放名额）、同向加仓的价格模式（`any` / `better` / `worse`）、可选的
每层相对入场价固定止损与止盈、以及「本轮已实现 + 在场合计扣成本净盈亏收盘 ≥
`target_net` 或 ≤ -`max_loss_net` 时全平」的组合目标。`SignalFrame.pyramid` 非空时，
引擎独占层数、最后成交价与组合盈亏状态；策略只输出候选 `entry_*`。与 `barriers` /
`limits` / `cooldown_bars` 互斥，并要求 `position=independent`。反向候选信号在一轮内
忽略；全部层离场后本轮结束，下一次候选信号重新按首层名义开仓。

可选 `RiskSizingPlan(initial_capital, risk, reward_multiple=None)` 按可用资金风险比例
反推每笔名义与固定 R 目标，风险口径**包含往返成本**：
可用资金 = `initial_capital` + 已实现平仓盈亏（U，已扣往返成本，不含浮盈亏与在仓
保证金占用）；含成本风险距离 `d = |入场价 − 止损价| + 入场价 × round_trip`；
每笔风险金额 = 可用资金 × `risk`（小数，`risk_pct / 100`），名义价值 =
风险金额 × 入场价 ÷ d，使触发止损时净亏损**恰为**可用资金的 `risk`。
`reward_multiple` 非空时目标价距离 = `reward_multiple × d + 入场价 × round_trip`
（引擎取代 `Barriers.target`），使触发止盈时净利润恰为 `reward_multiple × 风险金额`；
交易 R 口径以 d 为单位、成本已并入，止损 -1R、止盈 +`reward_multiple` R。引擎在入场
当根计算（同根出场先结算，新入场可见当根已实现盈亏）；可用资金 ≤ 0 时返回名义 0
并由引擎跳过该次入场，已有持仓不受影响。`risk` 必须在 (0, 1) 内、`initial_capital > 0`、
`reward_multiple`（若给出）必须 > 0；与 `PyramidPlan` 互斥，启用时每个入场根必须有
有效价格止损。`StrategyTrade.notional` 记录该笔实际名义（U），`StrategyTrade.pnl =
notional × net`，`StrategyTrade.risk` 为含成本风险距离 d。`Barriers.trail`
（`TrailingStop`）启用时，浮盈进度与回撤追踪的 R 在 `risk_basis` 非空时同样以 d 计。

可选 `LimitFills(long, short, long_price, short_price)` 是**首触成交事件**，不是挂单簿：
`long[i] = True` 表示第 i 根是某笔买单第一次触及限价的根，成交价 = `long_price[i]`；
`short` 镜像。不变式：

1. 四个数组与信号等长；非成交根价格为 `NaN`。
2. 成交根价格有限且 > 0；同一根不得同时有 long/short 成交。
3. 成交根不得同时有 `entry_*` 或 `exit_*`（OHLC 无法验证同根先平后开）。
4. 引擎在该根要求空仓，且 `low[i] <= long_price[i]`（多）/ `high[i] >= short_price[i]`
   （空）；成交价按限价记账，不模拟跳空改善。
5. 成交根的 `barriers` 仍按该根索引读取；引擎跳过入场根本身，因此成交根不判止盈。

### ZigZag 扫流动性 × CHoCH × FVG/OB 回踩策略（`smc_zigzag_sweep_choch`）

纯策略层派生对象，不落库；`family = strategy-smc-zigzag-sweep-choch`，默认全区间/训练段回测不写台账。

- `SweepChochSpec`：不可变参数快照，字段与 `ParamSpec` 一一对应（`direction_mode` 0 双向 / 1 仅多 / 2 仅空；
  `atr_period`、`zigzag_k`、`inner_k`、`eq_tolerance_atr`、`min_separation_bars`、`min_pullback_atr`、
  `max_choch_bars`、`min_drop_atr`、`fvg_bars`、`min_gap_atr`、`require_ob_overlap`、`sr_retest`、`max_retest_bars`、
  `rsi_divergence`、`rsi_mid_filter`、`rsi_period`、`stop_buffer_atr`、`target_rule`（0 pool / 1 2R / 2 3R）、
  `min_rr`、`max_hold`、`cooldown_bars`）。
- `SetupStage`：`IDLE → SWEPT → RETEST → IDLE`（每次完成入场信号、超时或失效即回到 `IDLE`；
  同一对外层折点对只武装一次）。多空各一个独立跟踪器，策略内不维护持仓或撮合状态。
- 折点与缺口可见性：外层/内层折点分别来自 `analysis/price_zigzag.py`（外层 `zigzag_k`、内层 `inner_k`），
  在 bar `t` 只消费 `confirm_index <= t` 的折点；CHoCH 参考位要求 `confirm_index < t` 且折点形成于扫盘极值之前，
  不用扫盘后新形成的低点冒充 Higher Low；FVG 区回踩必须发生在 `t > zone_ready_index`（区域已完全确认之后）。
- 两个并行回踩区（任一区首次被触碰即在当根收盘评估入场，随后消耗 setup）：`sr_retest=1`（默认）时破位点区
  就是 CHoCH 参考位 `level`（支撑阻力转换），从 `t > choch_index` 起可触碰，`t - choch_index > max_retest_bars`
  或收盘回到 `level` 另一侧即失效；FVG 区只取扫盘极值之后形成、在当根仍有效（未收盘击穿远端）的同向 FVG，
  OB 为 FVG 首根之前、不早于扫盘极值根的最后一根异色 K 线（无则取扫盘极值根），区间取 `[low, high]`；
  `require_ob_overlap`（默认 0）为 1 时 FVG 区为 FVG ∩ OB 非空交集，否则（默认）为 FVG 本身，收盘击穿 FVG 远端
  或 `t - zone_ready_index > max_retest_bars` 即失效。收盘击穿扫盘极值或两区都失效即整体作废。
- 屏障与方向：入场价为信号根收盘；止损 = 扫盘极值 ± `stop_buffer_atr`×ATR；目标按 `target_rule`（pool 为入场价
  外侧最近且截至入场根未被刺破的已确认外层对侧折点）；pool 无可用目标或盈亏比 < `min_rr` 跳过。同根多空同时
  触发则整根放弃，绝不同时输出 `entry_long` 与 `entry_short`。
- RSI 口径：`oscillators.rsi_series`（Wilder RSI，首个有效值在 `index = period`，全平种子按 TA-Lib 口径为 0，
  纯涨为 100）；背离比较扫盘极值根与第二个池折点根的已收盘 RSI；50 中轴过滤为入场根 RSI < 50（空）/ > 50（多）。

### 研究台状态（DeskStatus）

`draft / pending / failed / passed / retired`，由证据行与台账推导，不重算统计。
`passed` 表示「holdout 样本 ≥30、均值 >0、CI 下界 >0」，是研究台晋级，**不等同 Tier A/B**。

### StrategyTrade

| 字段 | 说明 |
| --- | --- |
| `symbol / direction` | direction 为 +1 多 / −1 空 |
| `entry_index / exit_index` | K 线下标 |
| `entry_time / exit_time` | UTC 秒 |
| `entry_price / exit_price` | 收盘价成交 |
| `bars` | `exit_index - entry_index` |
| `gross / net` | 小数收益；`net = gross - 2*(fee+slippage)` |
| `notional / pnl` | 该笔名义（U）；`pnl = notional * net`。普通策略固定 1 单位名义，逐层加仓策略按层名义记账，风险定仓策略按入场时可用资金反推名义 |
| `mfe / mae` | 行情偏移：按 `entry..exit` 的 high/low 相对入场价的小数；`mfe ≥ 0`、`mae ≤ 0`，含入场根 |
| `mfe_pct / mae_pct` | 持仓偏移百分比：从入场根**下一根**起算，与 `mfe_r/mae_r` 同一窗口与屏障截断，除以入场价；无止损时也可用 |
| `mfe_r / mae_r` | 持仓偏移：从入场根**下一根**到出场根的 high/low，按初始止损风险单位 R 归一（`RiskSizingPlan` 下为含成本距离 d）；`mfe_r ≥ 0`、`mae_r ≤ 0`；止损/止盈触发侧截断到出场价；无止损时为 `None` |
| `bars_to_mfe / bars_to_mae` | 极值相对入场根的下标差；持仓偏移窗口为空时为 0 |
| `path_shape` | `favorable_first / adverse_first / same_bar / favorable_only / adverse_only / flat` |
| `risk / r_gross / r_net` | 风险单位（默认 `direction*(entry-stop)`；启用 `RiskSizingPlan` 时为含成本风险距离 `d = 价差 + 入场价 × round_trip`）与 R 倍数；无止损时全为 `None` |
| `exit_kind` | `signal / reverse / stop / target / timeout / open` |

### OpenPosition

| 字段 | 说明 |
| --- | --- |
| `symbol / direction` | direction 为 +1 多 / −1 空 |
| `entry_index / entry_time / entry_price` | 入场 K 线下标、UTC 秒与收盘价 |
| `last_index / last_time / last_price` | 帧末最后一根 K 线的下标、UTC 秒与收盘价 |
| `bars` | `last_index - entry_index`，入场当根为 0 |
| `mfe / mae` | 入场到帧末的最大有利/不利波动（相对入场价的小数），口径与 `StrategyTrade` 一致 |
| `net` | 按帧末收盘估值的浮动净回报（已扣往返成本），口径与 `StrategyTrade.net` 一致 |

`OpenPosition` 只描述「帧末仍未平仓」，不参与已实现统计与权益曲线。
`MARK_OPEN` 策略会同时产出 `exit_kind=open` 的估值成交与 `OpenPosition`；
`DROP` 策略只产出 `OpenPosition`。

### BacktestRun

统计结果与展示窗口分离：`stats_start/stats_end` 是回测区间，`chart_start/chart_end`
是图表已加载的 K 线范围，只用于筛选要画的买卖点。

不变式：

1. **持仓方向**：`SINGLE` 任一时刻最多一个方向，反向信号在同根收盘平旧开新；
   `INDEPENDENT` 允许逐笔并发与多空同时在场，`max_concurrent > 0` 时同时持仓总数
   不超过该值，`max_per_direction > 0` 时同一方向同时持仓数不超过该值；
   `PyramidPlan` 一轮内只持一个方向，层与层独立止损，反向候选信号忽略。
2. **帧末未平仓**：`DROP` 不计入已实现统计，`MARK_OPEN` 按最后收盘估值并标
   `ExitKind.OPEN`；两种策略都通过 `open_positions` 暴露帧末持仓供图表显示。
3. 默认收益是**固定 1 单位名义的小数收益**，统计用算术加总，不复利，不做美元换算；
   `PyramidPlan` 按层名义、`RiskSizingPlan` 按可用资金反推名义，`StrategyTrade.notional/pnl`
   记录实际 U 口径。
4. 同根同时触发多空入场属于策略 bug，引擎必须抛错而不是二选一。
5. `trades` 只返回最近 2000 条；`truncated=True` 表示被截断，统计仍按全量计算。
6. `account: AccountCurve` 是账户口径展示派生（见下节），只由已平仓成交计算，
   不进入 `spec_hash`、台账与证据；`open_positions` 不进入账户曲线。
7. `analytics: BacktestAnalytics` 是展示派生分析（见下节），同样只吃全量已平仓成交，
   在 `trades` 截断前计算，不进入 `spec_hash`、台账与证据。
8. `trade_offset` 与 `trade_cumulative_net` 让截断后的 `trades` 仍保留全量序号与累计净收益；
   普通回测 `trade_offset = 0`。

### BacktestStats（路径分布）

| 字段 | 说明 |
| --- | --- |
| `path_unit` | `r`（全部成交有止损）/ `pct`（无止损或混合样本） |
| `n_path` | 进入路径统计的成交数，等于全部已平仓成交数 |
| `mean/median/p90_mae` | 对应口径 `abs(mae_r)` 或 `abs(mae_pct)` 的正热度分布，单位由 `path_unit` 决定 |
| `mean/median/p90_mfe` | 正 MFE 分布 |
| `mean/median_capture` | `最终结果 / mfe`，仅 `mfe > 0` |
| `mean/median_giveback` | `mfe - 最终结果` |
| `winner_* / loser_*` | 按最终结果正负分组的 MAE 热度均值与 p90 |
| `mean_bars_to_mfe / mean_bars_to_mae` | 极值出现位置 |
| `n_favorable_first / n_adverse_first / n_same_bar / n_favorable_only / n_adverse_only / n_flat_path` | 路径形态计数 |

`n_path < 30` 时只展示散点与原始分布，不画平滑线，也不据此下结论。

## AccountConfig / AccountCurve（L4.7 展示派生，不落库）

账户模拟只做展示：把已平仓成交从研究口径（1 单位名义小数收益）换算成 USDT 金额、
权益/回撤曲线与保证金占用；不参与 `spec_hash`、台账、证据与 tier 判定。

### AccountConfig

| 字段 | 默认 | 约束 | 说明 |
| --- | --- | --- | --- |
| `initial_capital` | `100000.0` | > 0 | 初始资金（U） |
| `sizing` | `fixed_notional` | `fixed_notional` / `strategy_notional` | 每笔名义来源 |
| `order_notional` | `100000.0` | > 0 | `fixed_notional` 时每笔名义（U） |
| `leverage_long` | `1.0` | `[1, 100]` | 多头杠杆 |
| `leverage_short` | `1.0` | `[1, 100]` | 空头杠杆 |

### AccountCurve

| 字段 | 说明 |
| --- | --- |
| `final_equity / total_pnl / total_return` | `total_pnl = Σ pnl_u`；`final_equity = initial_capital + total_pnl`；`total_return = total_pnl / initial_capital` |
| `equity_curve / drawdown_curve` | 逐根已实现权益 `equity_i = initial + Σ_{exit_index <= i} pnl_u` 与 `drawdown_i = equity_i - peak_i`（`peak` 含初始资金）；按 K 线时间采样 ≤300 点，保留首尾 |
| `margin_curve / margin_utilization_curve` | 第 i 根在场成交 `entry_index <= i < exit_index` 的 `notional_u / leverage` 之和；利用率 = 已用保证金 / 权益（权益 ≤ 0 时为 `None`） |
| `avg_margin_used / margin_efficiency` | 全部 K 线均值（空仓为 0）；效率 = `total_pnl / avg_margin_used`（均值为 0 时 `None`） |
| `margin_calls / margin_call_bars` | `margin_used > 0 且 equity < margin_used` 的连续段个数 / 根数 |
| `total_liquidations` | 不模拟强制平仓，恒 0 |

`CurvePoint(time, value)` 中 `value=None` 表示该点无定义（仅保证金利用率在权益非正时出现）。
`pnl_u`：`fixed_notional` 为 `order_notional × net`；`strategy_notional` 为 `trade.pnl`。
`AccountConfig` 与 `all_history` 都是请求级展示/窗口参数，不进入 `spec_hash`。

## BacktestAnalytics（L4.7 展示派生分析，不落库）

`strategy/analytics.py` 的 `build_analytics(trades, frame, stats, account, config)` 产出；
成交先按 `(exit_time, entry_time, exit_index)` 排序并给 1-based 全量序号 `number`。

| 子结构 | 字段 / 口径 |
| --- | --- |
| `BenchmarkStats` | `strategy_return`（= `account.total_return`）、`buy_hold_return`（窗口首末收盘比 − 1）、`excess_return`、`correlation`（日/周/季/年周期收益 Pearson，<3 或零方差为 `None`）、`curves`（与权益曲线同采样点的策略/基准 U 损益）、`periods`（有成交周期） |
| `PeriodicalStats` | `cagr`（`(final/initial)^(365/days)−1`，`days=max(1,窗口天数)`，final≤0 为 `None`）、`total_return`、`sharpe`（日收益均值/样本标准差 × √365，<2 或零方差为 `None`）、`sortino`（下行偏差为 0 为 `None`）、`periods`（日/周/季/年，只含有成交周期） |
| `PeriodStats` | `period`、`pnl_u`、`period_return`（= 周期盈亏 / 期初权益）、`realized_profit_u`、`realized_loss_u`、`favorable_excursion_u`（Σ `mfe_pct × notional_u`）、`adverse_excursion_u`（Σ `mae_pct × notional_u`） |
| `GrowthDeclineStats` | `avg_growth/decline_duration_seconds`、`max_drawdown/max_drawdown_pct`（同账户层）、`current_kind/current_amplitude_pct`、`growth_max/avg/current_pct`、`decline_max/avg_pct`、`segments`（涨势/回撤分段，幅度相对初始资金，采样 ≤300） |
| `TradeAnalysis` | `distribution`（直方图 `bins[{lower,upper,all_count,long_count,short_count}]`、`bin_width`、`expectancy_pct/u`、`outlier_pnl_pct/u`、`break_even/break_even_share`）、`streaks`（最长/平均连胜连败、`runs`、`best/worst_trades` 前 5/后 5）、`time_patterns`（UTC 小时 0–23/星期 0=周一/月份 1–12 桶、最佳项、平均持仓秒数）、`excursions`（`unit`、最大/平均 MFE 与 MAE 热度、`ratio`、`points`） |

边界：空帧返回空分析（曲线/周期/分段为空、比率为 `None`、分布桶为空）；空成交返回零值与空桶。
`period_return` 在 DTO 中序列化为 JSON 字段 `return`；直方图箱序列化为 `all` / `long` / `short`。

## ReplayFrame / ReplayAccount（L4.10 逐根回放，派生对象，不落库）

### ReplayFrame

| 字段 | 说明 |
| --- | --- |
| `index` | 回放游标（K 线下标），范围 `[0, length)` |
| `time` | 该根开盘时间，UTC 秒 |
| `snapshot` | 该根收盘时的 `MarketSnapshot`（`as_of_index == index`） |

不变式：`snapshot` 必须与 `snapshot_from_frame(df, as_of_index=index)` 逐位一致（`snapshot_hash` 相等），
即预计算不得引入任何未来信息。

### ReplayMode

`manual`（只接受手动动作）/ `strategy`（只按策略信号推进）；一个 `ReplayTrader` 只能是一种模式。

### ReplayPosition（在场持仓，U 口径）

| 字段 | 说明 |
| --- | --- |
| `direction` | +1 多 / −1 空 |
| `entry_index / entry_time / entry_price` | 入场根、UTC 秒与成交价 |
| `notional` | 名义（U） |
| `stop / target` | 当前止损/止盈价，未设置为 `None` |
| `pnl / pnl_pct` | 按游标收盘估值、已扣往返成本的浮动盈亏（U / 小数） |

### ReplayFill（已平仓成交，U 口径）

`direction, entry_index, exit_index, entry_price, exit_price, pnl（U）, exit_kind`；
`exit_kind` 沿用 `ExitKind`，手动平仓为 `manual`。

### ReplayAccount（一根结束后的账户状态）

| 字段 | 说明 |
| --- | --- |
| `index` | 游标；-1 表示尚未推进 |
| `realized / unrealized / equity` | 累计已实现、在场浮动、权益（U）；`equity = realized + unrealized`，期初为 0 |
| `positions` | 游标收盘时仍在场的持仓 |
| `opened / closed` | 本次推进（一根或跨多根）期间的开仓 / 平仓 |

换算：引擎内部以「单位名义」记账（策略成交固定 1 单位），`U = 单位 × unit_notional`；
手动模式下 `ManualAction.notional` 本身就是 U，`unit_notional` 应为 1。不模拟保证金、不复利。

## 行情身份（Instrument）

所有行情/回测/证据的规范身份是 `Instrument(market, symbol)`，定义在叶子模块
`src/chart_pattern_recognition/core/instruments.py`：

| 字段/枚举 | 取值 | 说明 |
| --- | --- | --- |
| `Market` | `spot` / `usdm` / `coinm` | 本版本只支持 spot、usdm；coinm 仅保留解析 |
| `symbol` | Binance 官方 symbol | 现货/本位用 `BTCUSDT`；币本位用 `BTCUSD_PERP`，不是 `BTCUSD` |
| canonical key | `binance:{market}:{symbol}` | 缓存、spec、台账、日志统一使用 |
| 展示别名 | `BTCUSDT` / `BTCUSDT.P` / `BTCUSD.P` | 只在前端/CLI 输入边界解析，不进入后端 |

`BTCUSD` 在 Binance 币本位 `exchangeInfo` 中是 `pair`，不是可交易 `symbol`；币本位永续
的官方 symbol 是 `BTCUSD_PERP`。`.P` 是 TradingView 展示约定，不是 Binance 标识，
也无法表达交割合约（`BTCUSDT_261225`）。本版本拒绝交割合约与 COIN-M。

## API 传输对象

| DTO | 字段 | 说明 |
| --- | --- | --- |
| Bar | time, open, high, low, close, volume | time 为 UTC 秒 |
| AlphaPoint | time, value | AlphaTrend 的 `alpha_value`，已剔除 NaN |
| Pivot | time, value, kind, confirmed | kind 为 `"high"` / `"low"` |
| PatternPoint | time, value, role, kind | 形态关键点；kind 为 `"high"` / `"low"`，供 marker 定位 |
| PatternLine | role, start_time, start_value, end_time, end_value | 颈线/上轨/下轨，端点已延伸 |
| Pattern | id, kind, name, direction, status, forming_reason, score, start_time, end_time, confirmed_at_time, points, lines | 一次形态命中 |
| TrendSpeedLine | role, start_time, start_value, end_time, end_value | 高点/低点的拟合轨道线；role 为 `"high"` / `"low"` |
| TrendSpeedDTO | version, shape, high_speed_pct, low_speed_pct, high_change_pct, low_change_pct, width_speed_pct, width_change_pct, high_r2, low_r2, high_count, low_count, span_bars, start_time, end_time, lines | 最近一段高低点速度；百分比字段以 100 表示 100% |
| MarketOverviewResponse | version, symbol, market, generated_at, reference_price, key_levels, timeframes | `/api/overview`；symbol 级固定 1d/4h/1h/15m/5m，无 interval 参数；`key_levels` 为跨周期平铺关键位表 |
| TimeframeOverview | interval, status, error, as_of_index, as_of_time, last_price, bar, alpha_trend, ema200, zigzag, patterns, levels, key_levels, quality, stale, data_age_seconds, warning | 一行=一个周期；`status="error"` 时 `error` 非空、其余事实字段为空 |
| KeyLevelRowDTO | price, interval, kind, source, distance_atr, distance_pct, formed_time, break_time | 关键位表行；`kind` 为 `support / resistance / potential_support / potential_resistance`，`source` 为 `pivot / alpha / ema` |
| BarFact / AlphaTrendFact / EmaFact / ZigzagFact / OverviewLevel / KeyLevelFact | 见「MarketOverview」章节 | 概览事实子对象；百分比字段为小数 |
| ChartResponse | symbol, interval, market, bars, pivots, patterns, smc, trend_speed, stale, last_bar_time, data_age_seconds, warning | 图表一次请求拿全量；`market` 为 `spot` / `usdm`；`trend_speed` 可为 null；`alpha_trend` / `trend_channel` 已移出，改由 `POST /api/studies` 按指标实例返回；尾部行情拉取失败且缓存滞后 >2 个周期时 `stale=true`，`warning` 给出最后一根已收盘 K 线与滞后时长 |
| StudyComputeSpec | kind, period, atr_multiple, bb_length, bb_multiple, kc_length, kc_multiple, use_true_range | kind 为 `alpha_trend` / `zigzag` / `trend_channel` / `structure_health` / `chanlun` / `daily_ohlc` / `squeeze_momentum`；period 2..200，atr_multiple 0.1..10；`daily_ohlc` 与 `squeeze_momentum` 使用默认 (8, 1)、不参与 zigzag 计算；挤压参数默认 20 / 1.5 / 20 / 1.5 / true，bounds：长度 2..200、倍数 (0, 10]；`squeeze_momentum` 的 dataset key 为 `squeeze_momentum:bb_length:bb_multiple(6位):kc_length:kc_multiple(6位):use_true_range(0或1)`，其余 kind 仍为 `kind:period:atr_multiple(6位)` |
| StudiesRequest | market, symbol, interval, limit, start, end, studies | 窗口语义与 `/api/chart` 完全一致；一次最多 32 个 spec |
| StudyWindow | first_time, last_time, bars, settled_time | 实际计算的同一帧；前端必须与 chart bars 逐项一致才接受 |
| StudyChannelLine | role, first_time, first_value, second_time, second_value, valid_from_time, valid_until_time, draw_end_time, draw_end_value | `valid_until_time=null` 表示当前线；历史线画到 valid_until，当前线画到窗口末根 |
| StudyDataset | key, kind, period, atr_multiple, version, 按 kind 变体字段 | 按 `StudySpec.key` 去重；trend_channel 带自己的 alpha_trend 与 pivots 骨架；structure_health 带逐根 points；chanlun 带 bis/segments/zhongshus/trends/divergences/signals；daily_ohlc 带 bars；squeeze_momentum 带 points |
| ChanlunStudyDataset | key, kind, period, atr_multiple, version, bis, segments, zhongshus, trends, divergences, signals | 时间均为 UTC 秒；`known_time` 是首次可知时点，中枢延伸后可能早于 `end_time`；子对象字段见「缠论结构对象」 |
| DailyOhlcStudyDataset | key, kind, period, atr_multiple, version, bars | `kind="daily_ohlc"`；`bars` 为与窗口首尾 UTC 自然日相交的日线（time 为当日 00:00 UTC，含 open/high/low/close）；非日内周期为空数组 |
| SqueezeMomentumStudyDataset | key, kind, period, atr_multiple, version, points | `kind="squeeze_momentum"`；`points` 为动量已脱离 warmup（首个有效下标 = 2×kc_length−2）的逐根 `{time, momentum, state}`，`state` 为 −1 已释放 / 0 无挤压 / 1 挤压中；`period` / `atr_multiple` 仅为与其他 dataset 对齐的占位字段 |
| StudiesResponse | symbol, interval, market, window, datasets | `/api/studies`；数据集按首次出现顺序返回 |
| StrategyParamDTO | name, label, kind, default, min, max, step | 策略参数元数据 |
| StrategyRowDTO | id, name, description, version, family, intervals, params | `/api/strategies` 的一项 |
| BacktestRequest | strategy_id, symbol, interval, market, params, bars, segment, start, end, all_history, marker_start, marker_end, acknowledge_holdout, fee, slippage, account | `market` 必填；`bars` 默认 5000；给出 `start/end` 时按闭区间读取并忽略 `bars`；`all_history=true` 只读本地缓存连续语料，与 `start/end` 互斥（422）；`fee/slippage` 为单边比例，默认 0.0005/0.0002，填 0 即不计成本；`account` 为展示参数，不进入 `spec_hash` |
| BacktestWindowDTO | stats_start, stats_end, bars, split, split_time, chart_start, chart_end | 统计窗口与图表窗口分离 |
| BacktestTradeDTO | number, entry_time, exit_time, direction, entry, exit, bars, net, pnl_u, cumulative_net, duration_seconds, mfe, mae, mfe_pct, mae_pct, mfe_r, mae_r, capture, giveback_r, bars_to_mfe, bars_to_mae, path_shape, exit_kind | 图上买卖点与交易清单用；`number` 为按平仓排序的 1-based 全量序号（截断后仍保留）；`pnl_u` 为账户口径单笔 U 盈亏；`cumulative_net` 为研究口径累计净收益；`duration_seconds = exit_time - entry_time`；MFE/MAE 为行情偏移小数，mfe_pct/mae_pct 为持仓偏移百分比；R 字段无止损时为 null；`exit_kind=open` 表示按帧末收盘估值 |
| BacktestStatsDTO | ...（原有指标）, path_unit, n_path, mean/median/p90_mae, mean/median/p90_mfe, mean/median_capture, mean/median_giveback, winner/loser MAE, bars_to_*, 形态计数 | 路径单位由 `path_unit` 决定：全部有止损为 `r`，否则为 `pct` |
| BacktestOpenPositionDTO | entry_time, last_time, direction, entry, last, bars, mfe, mae, net, pnl_u | 帧末未平仓持仓，图上画「持」标记，交易清单追加一行；`net` 为扣除往返成本后的浮动回报，`pnl_u` 为账户口径浮动净盈亏（`fixed_notional` 用 `order_notional × net`，`strategy_notional` 用 `notional × net`） |
| PnlBreakdownDTO | realized_pnl, unrealized_pnl, total_pnl, realized_count, open_count | 账户口径损益拆分（U）：`realized_pnl` 只算真平仓成交（排除 `exit_kind=open`），`unrealized_pnl` 只按 `open_positions` 计一次，`total_pnl = realized + unrealized`；`MARK_OPEN` 下等于全部成交账户盈亏 |
| BacktestResponse | strategy_id, symbol, interval, market, segment, window, metrics, equity, trades, open_positions, pnl_breakdown, trades_truncated, ledger, analytics | `metrics` 含总损益/回撤/盈亏比/毛利毛损/平均与最大单笔/手续费与滑点/多空分项；`trades` 取最近 2000 笔；`pnl_breakdown` 为账户口径已实现/浮动/总损益拆分；`analytics.account` 为账户模拟派生结果 |
| AccountConfigDTO | initial_capital, sizing, order_notional, leverage_long, leverage_short | 账户模拟展示参数；默认 100000 U / fixed_notional / 100000 U / 1x / 1x |
| CurvePointDTO | time, value | `value=None` 表示该点无定义（权益非正时的保证金利用率） |
| AccountAnalyticsDTO | initial_capital, sizing, order_notional, leverage_long, leverage_short, final_equity, total_pnl, total_return, max_drawdown, max_drawdown_pct, avg_margin_used, margin_efficiency, margin_calls, margin_call_bars, total_liquidations, equity_curve, drawdown_curve, margin_curve, margin_utilization_curve | 账户口径派生结果；`max_drawdown` / `max_drawdown_pct` 为负值，百分比相对初始资金 |
| BacktestAnalyticsDTO | account, benchmark, periodical, growth_decline, trade_analysis | 回测展示派生分析；各子结构字段见「BacktestAnalytics」一节 |
| BenchmarkDTO | strategy_return, buy_hold_return, excess_return, correlation, curves, periods | `correlation` 为 `{daily, weekly, quarterly, yearly}`；`curves` 为 `{time, strategy_pnl_u, benchmark_pnl_u}`；`periods` 为各粒度 `{period, strategy_return, benchmark_return, strategy_pnl_u, benchmark_pnl_u}` |
| PeriodicalDTO | cagr, total_return, sharpe, sortino, periods | `periods` 为各粒度 `{period, pnl_u, return, realized_profit_u, realized_loss_u, favorable_excursion_u, adverse_excursion_u}`（JSON 字段名 `return`） |
| GrowthDeclineDTO | avg_growth_duration_seconds, avg_decline_duration_seconds, max_drawdown, max_drawdown_pct, current_kind, current_amplitude_pct, growth_max_pct, growth_avg_pct, growth_current_pct, decline_max_pct, decline_avg_pct, segments | `segments` 为 `{kind, start_time, end_time, duration_seconds, amplitude_u, amplitude_pct}` |
| TradeAnalysisDTO | distribution, streaks, time_patterns, excursions | 分布箱 JSON 字段 `lower/upper/all/long/short`；时间桶 `{key, n, net, wins, losses, win_rate}`；波动点 `{number, net, mfe, mae}` |

- `pivots`、`patterns[].points`、`patterns[].lines` 的 `time` 都由 `index` 映射到对应
  K 线的 `time`，不使用 DataFrame 标签，避免索引类型差异。
- `MarketOverviewResponse.timeframes` 与 `TimeframeOverview` 一一对应；pivot 的 `kind` 用
  `"high" / "low"`，其余枚举用值字符串。每行的事实对象直接映射领域 dataclass。
- `BarFact/AlphaTrendFact/EmaFact/OverviewLevel` 的 `*_pct` 为**小数**（`0.0123 = 1.23%`），
  不是百分数；`level.distance_atr` 为 `(price-close)/atr`，`ema200.distance_atr` 为
  `(close-ema)/atr`。
- zigzag 折线由前端用 `pivots` 直接连线，服务端不重复输出折线列。
- `patterns` 必填（可以是空数组），不做缺省兼容。
- 概览不包含 action / entry / stop / target / size / 概率；`status="error"` 行只表示取数或计算失败。

## MarketSnapshot（L4.5a，派生对象，不落库）

一次 as-of 市场状态快照。它只描述**事实**：结构、regime、关键位、形态状态与数据质量；
不包含 setup、入场、收益或概率。所有字段必须能由 `as_of_index`（最后一根已收盘 K 线）
及之前的数据算出。

### 枚举

| 枚举 | 取值 |
| --- | --- |
| `StructureState` | `uptrend / downtrend / range / unknown` |
| `VolBand` | `low / mid / high / na` |
| `TrendSide` | `above / below / na` |
| `PivotLabel` | `HH / HL / LH / LL / EQH / EQL / NA` |
| `RangeShape` | `expanding / contracting / box / mixed / none` |
| `RangeLocation` | `na / inside / upper_edge / lower_edge / breakout_up / breakout_down` |
| `LevelKind` | `support / resistance` |
| `LevelSource` | `pivot / alpha` |

### 字段

P0 只收 **confirmed** 折点与 **confirmed** 形态：未确认折点的价格是“整段极值”，
可能被未来 K 线改写，不是 as-of 事实；`forming` 字段保留给后续“按 as-of 因果重算
当前段”的实现，P0 恒为 None。

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `RegimeSnapshot` | `vol, trend, atr_pct, ema_distance_atr` | `atr_pct = atr/close`；`ema_distance_atr = (close-ema)/atr`；不可算时为 None |
| `PivotFact` | `index, time, price, kind, confirmed, confirm_index, label, amplitude_atr` | P0 全部 `confirmed=True`；`label` 只在有同类前值时计算 |
| `StructureSnapshot` | `state, pivots, last_confirmed, forming, last_high_label, last_low_label, range` | `pivots` 为最近 N 个 confirmed 折点；`forming` 在 P0 恒为 None；`range` 只在 `state=range` 时非空 |
| `RangeContext` | `shape, location, high, low, width_atr, upper_touches, lower_touches, label_sequence` | 区间形状/位置/宽度/边界触碰；只读 as-of confirmed 折点 |
| `KeyLevel` | `price, kind, source, index, time, distance_atr` | `distance_atr` 有符号：`(price - last_price)/atr` |
| `PatternFact` | `id, kind, direction, status, forming_reason, score, start_index, end_index, confirmed_at_index` | P0 只保留 confirmed 且 `confirmed_at_index <= as_of_index` |
| `DataQuality` | `bars, first_time, last_time, warmup_ok, atr_ready, ema_ready` | 缺失数据显式暴露，不用默认值伪装 |
| `MarketSnapshot` | `version, symbol, interval, as_of_index, as_of_time, last_price, alpha_value, regime, structure, levels, patterns, quality` | 一次决策时点的完整事实 |

### 不变式

1. `0 <= as_of_index < len(bars)`；`last_price = close[as_of_index]` 且有限。
2. `structure.pivots` 按 `index` 升序，只含 confirmed 折点；每个折点必须
   `confirmed=True`、`confirm_index is not None` 且 `confirm_index <= as_of_index`。
3. `last_confirmed` 是最后一个 confirmed 折点；`forming` 在 P0 恒为 None。
4. 标签只比较**同类**前一个 confirmed 折点，`Δ = (price - prev.price)/atr[index]`：
   `abs(Δ) <= epsilon_atr` 为 `EQH` / `EQL`，否则按 `kind` 与符号给 `HH/HL/LH/LL`。
   第一个同类折点或 ATR 不可算时为 `NA`。
5. `structure.state`：最近同类标签为 `HH + HL` → `uptrend`；`LH + LL` → `downtrend`；
   两者都不可得 → `unknown`；其余 → `range`。`EQ*` 不构成趋势。
6. `structure.range` 只在 `state=range` 时存在；`shape` 由最近 2 个同类标签判定：
   `EQH×2 + EQL×2` → `box`；`HH/EQH + LL/EQL` → `expanding`；
   `LH/EQH + HL/EQL` → `contracting`；其余 → `mixed`。`range=None` 于
   `uptrend/downtrend/unknown`。
7. `RangeContext.high/low` 取最近 `range.lookback`（默认 8）个 confirmed 折点的
   最高 high / 最低 low；`width_atr = (high-low)/atr[as_of]`；`location` 用
   `close[as_of]` 与 `boundary_tolerance_atr` / `breakout_buffer_atr` 判定；
   `upper_touches/lower_touches` 用同一容差统计边界触碰。
8. `levels` 只来自 `confirm_index <= as_of_index` 的折点与 `as_of_index` 的 AlphaTrend
   值；支撑价 `<= last_price`，阻力价 `>= last_price`；`distance_atr` 不可算时为 None。
9. `patterns` 只含 `status == confirmed` 且 `confirmed_at_index <= as_of_index` 的形态；
   且 `end_index >= as_of_index - pattern_max_age_bars`。过老或 forming 形态不进入 P0
   快照；按 `end_index` 升序、`id` 次序稳定。
10. `version` 是快照契约版本；`range` 字段加入后升为 `snapshot-v2`，旧 hash 不再复用；
   字段增删必须提升版本，禁止同版本改变语义。
11. `snapshot_to_dict` 是稳定序列化，不得含 NaN；`snapshot_hash` 是对规范化 JSON
   （`sort_keys=True`、紧凑分隔符）取 SHA-256。

## TrendSpeed（L4.5e，派生对象，不落库）

最近一段已确认 zigzag 高低点的速度事实。只用于图表展示，不产生交易信号，
不进入 setup / 证据 / 策略判定。

### 枚举

| 枚举 | 取值 |
| --- | --- |
| `TrendShape` | `uptrend / downtrend / converging / expanding / mixed` |

### 字段

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `TrendSpeed` | shape, high_speed_pct, low_speed_pct, high_change_pct, low_change_pct, width_speed_pct, width_change_pct, high_r2, low_r2, high_count, low_count, start_index, end_index, upper_start, upper_end, lower_start, lower_end | 一段高低点的速度事实；百分比字段以 100 表示 100% |
| `TrendSpeedLine` | role, start_time, start_value, end_time, end_value | `role` 为 `high` / `low`，供前端画两条拟合轨道 |

### 不变式

1. 只使用 `confirmed=True` 且 `confirm_index <= as_of_index` 的折点；
   未确认折点与 as-of 之后才可知的折点不得进入统计。
2. 从最近 `min_pivots`（默认 6）个折点开始测量；若 `shape=mixed`，向历史扩展一个折点重试，
   最多 `max_lookback`（默认 12）个。优先回答“当前这一段是什么结构”。
3. 高点和低点分别对 `log(price)` 与 K 线下标做 OLS 回归；
   `speed_pct = (exp(slope) - 1) * 100`，单位 `%/根`，正值为抬升、负值为下降。
4. 累计幅度取窗口内首末同类折点的实际价格变化百分比，不取拟合值。
5. 通道宽度 = 高点拟合线 − 低点拟合线；`width_change_pct = (width_end/width_start - 1) * 100`，
   `width_speed_pct` 为按根的几何平均变化率；任一宽度非正时两者为 None。
6. 分类使用 `flat_speed_pct`（默认 0.001%/根）作为走平阈值：
   高低均 ≤ −阈值 → `downtrend`；均 ≥ 阈值 → `uptrend`；
   高 ≤ −阈值且低 ≥ 阈值 → `converging`；高 ≥ 阈值且低 ≤ −阈值 → `expanding`；其余 → `mixed`。
7. `high_r2` / `low_r2` 为对应 OLS 的拟合优度；所有同类价格完全相同时无定义，为 None。
8. 有效折点不足 `min_pivots`、价格非正或无法拟合时，整体返回 None，API 字段为 null。

## StructureContainment（L4.5b，研究对象，不落库）

基于 zigzag 三笔窗口的结构分类与扩散 / 包含事件。只做结构事实与诊断统计，
不产生交易信号、不计算收益、不写 evidence。

### 枚举

| 枚举 | 取值 |
| --- | --- |
| `WindowShape` | `rising / falling / converging / expanding` |
| `ForwardShape` | `rising / falling / converging / expanding / range_up / range_down / range_flat` |
| `BreakoutSide` | `up / down` |

### 对象

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `StructureStatsSpec` | `version, horizons, flat_atr` | 默认 `structure-containment-v1`、`(3,5,7,9)`、`0.25` |
| `StructureWindow` | `pivots, shape, high_first, high_second, low_first, low_second` | 四个折点构成的三笔窗口；`confirm_index` 取末折点 |
| `ContainmentEvent` | `window, direction, upper, lower, upper_index, lower_index, confirm_index, end_index` | 扩散窗口；`direction=+1` 上升笔包含，`-1` 下降笔包含 |
| `ForwardOutcome` | `strokes, shape, first_high, last_high, first_low, last_low, first_mid, last_mid, net_change_atr, end_index, end_confirm_index` | 未来 N 笔结构；区间方向由高低点中点位移判定 |
| `BreakoutOutcome` | `first_side, first_index, first_stroke, bars_to_first, up, down` | 收盘突破；`up/down` 为窗口内是否曾发生，不互斥 |

### 不变式

1. 窗口固定为 4 个折点，必须严格交替（LOW→HIGH→LOW→HIGH 或镜像），
   `index` 严格递增；任一价格非有限则返回 None。
2. 结构分类只比较两个高点与两个低点的先后变化；任一侧持平、折点不交替或长度
   不是 4 时返回 None，不归入四类。
3. 扩散窗口 = 高点抬高 + 低点降低；首尾两笔同向，后一笔高点更高且低点更低，
   即后一笔完全覆盖前一笔。`upper` 取第二个高点，`lower` 取第二个低点。
4. 事件可知时点 = 末折点的 `confirm_index`，不是极值 `index`；扫描只使用
   `confirmed=True` 且 `confirm_index <= as_of_index` 的折点。
5. 相邻窗口共享折点时，只保留首个不重叠事件：下一个事件的首折点 `index`
   必须 ≥ 上一个事件的末折点 `index`；被跳过的窗口计入 `overlapping_skipped`。
6. 未来窗口从事件末折点开始，长度 = N + 1；所有折点必须已确认且
   `confirm_index <= settled_index`。N 必须是 ≥3 的奇数（默认 3/5/7/9）。
7. 未来结构比较窗口内首末高点/低点；|变化| ≤ `flat_atr × ATR[confirm_index]`
   视为走平。四象限都不成立时归入区间，区间方向由首末高低点中点位移
   `net_change_atr` 判定；`net_change_atr = (last_mid - first_mid) / ATR`。
8. 突破扫描区间为 `[event.confirm_index, future_window[-1].index]`，受
   `settled_index` 限制；收盘价严格越过 `upper` / `lower` 才算突破，影线不算。
   `first_*` 是首次收盘突破；`up/down` 是窗口内是否曾发生，二者不互斥。
9. 基线 = 同品种、同端点类型（上升包含用 HIGH、下降包含用 LOW）的非事件端点折点，
   从该折点开始按同一未来窗口测量；基线只用于描述，不与事件样本做独立性检验。
10. 样本窗口天然重叠，Wilson 置信区间只作描述；不得据此直接生成交易信号或
    写入 evidence；若要转为策略，必须先按项目规范预注册。

## ConvergentSpring（L4.5b，派生对象，不落库）

已确认 Zigzag 折点上的收敛内破结构：外层上升笔 → 递减高点/递增低点的收敛结构 →
跌破最近内部低点但守住外层低点的终低点。只做结构事实与描述统计，不产生交易信号、
不计算收益、不写 evidence。

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `ConvergentSpringSpec` | `version, min_internal_highs, min_internal_lows, require_break_below_all_internal_lows` | 默认 `convergent-spring-v1`、2、2、False |
| `ConvergentSpring` | `outer_low, outer_high, internal_highs, internal_lows, final_low, confirm_index` | 一次结构；`pattern_id = convergent-spring-{outer_low.index}-{final_low.index}` |

不变式：

1. 只使用 `confirmed=True` 且 `confirm_index <= settled_index` 的折点；
   `index` 严格递增、`kind` 严格交替。
2. `outer_low.kind == LOW`、`outer_high.kind == HIGH`、
   `outer_high.price > outer_low.price`。
3. 内部高点严格递减且全部低于 `outer_high`；内部低点严格递增且全部高于
   `outer_low`；数量分别不少于 `min_internal_highs` / `min_internal_lows`。
4. `final_low.kind == LOW`，`final_low.price < 最近内部低点`，且
   `outer_low.price < final_low.price`；严格口径还要求低于全部内部低点。
5. 事件可知时点 = `final_low.confirm_index`；同一终低点被多个外层低点解释时
   只保留最近外层低点，避免重复计数。
6. 该对象不计算收益；确认根收盘入场、终低点止损、`reward_r : 1` 目标
   （默认 1:1）属于报告层口径，不进入该对象。

## TimePattern（L4.5b / L4.5c，短时段规律，不落库）

北京时间小时桶的短时段规律与逐日前向台账。只做研究/paper，不产生交易信号、
不写 evidence、不接实盘。预注册见
`.memory/29-preregistration-transient-time-patterns.md`。

### 枚举

| 枚举 | 取值 |
| --- | --- |
| `SettlementStatus` | `settled / missing` |
| `SampleStatus` | `pending / settled / missing` |
| `PatternLifecycle` | `new / watch / active / killed` |

### 对象

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `TimePatternSpec` | `version, lookback_days, min_same_days, min_edge_multiple, fee, slippage, timezone_offset_hours, buckets_per_day` | 默认 `transient-time-pattern-v1`、5 / 4 / 2.0 / 5bp / 2bp / +8 / 24 |
| `TimeBucket` | `symbol, bucket_date, beijing_hour, entry_time, exit_time, open, close, bucket_return` | 1h 桶；收益 = `close/open - 1` |
| `TimePatternCandidate` | `symbol, bucket_date, beijing_hour, entry_time, exit_time, direction, up_days, down_days, mean_return, directional_mean, age_days, cost` | 次日同小时方向候选；`key = symbol:date:hour` |
| `TimePatternSettlement` | `status, gross_return, net_return, hit` | 入场 = 桶开盘，出场 = 桶收盘 |
| `PatternSample` | `candidate_id, candidate, status, gross_return, net_return, hit` | 台账投影；`candidate_id = market:symbol:date:hour` |
| `Baseline` | `symbol, beijing_hour, n, mean_return, long_hit, short_hit, long_net_hit, short_net_hit` | 同品种同时段无条件基线 |
| `TimePatternReport` | `overall, by_hour, by_symbol, by_direction, by_age, lifecycle` | 回填/前向诊断汇总 |

### 不变式

1. v1 只支持 1h；内部时间 UTC，桶标签为 Asia/Shanghai（UTC+8）小时 0–23。
2. 候选只使用该北京日期之前 `K=5` 个**完整**北京日的桶；任一缺失不生成。
   至少 4 天同向，且 `direction × mean(returns) ≥ 2 × 往返成本 = 0.28%`。
3. 候选生成时点为该北京日期 00:00；当日数据不得进入候选生成。
4. 年龄 = 同品种 × 小时 × 方向的候选连续出现天数；无候选或方向翻转重置为 1。
5. 结算：毛收益 = `direction × bucket_return`，净收益 = 毛收益 − 0.14%；
   `net > 0` 才算净命中；缺桶记 `missing`，不进入收益统计。
6. 台账 append-only JSONL：`.data/transient-patterns/{market}_{interval}_ledger.jsonl`；
   同一 `candidate_id` 只投影最后一条事件；回填写 `settled`，每日模式先写
   `candidate`，到点后再写 `settled`。
7. 基线 = 同品种同时段全样本无条件均值 − 0.14%；lift = 事件净均值 − 基线净均值。
8. 回填门禁：n≥500、覆盖≥100 个北京日期、净均值>0、日级 3 天 block 95% CI
   下界>0、品种广度≥5/8、基线 lift>0。任一不满足即 `NO_EDGE`。
9. 回填是诊断；只有预注册冻结日（2026-12-04）之后写入的前向样本才计入证据。
10. 淘汰：最近 10 笔净均值<0、最近 3 笔全亏、或 n≥20 且净命中<50% → killed；
    n<10 → watch。禁止调参复活；新版本必须重新预注册。

## TrendLine / TrendEvent（L4.5f，研究对象，不落库）

由已确认 zigzag 折点构造的两点趋势线及其回踩/突破事件。只用于研究诊断，
不进入 `/api/chart`、不产生交易信号、不写证据。

### 枚举

| 枚举 | 取值 |
| --- | --- |
| `TrendLineRole` | `support / resistance` |
| `TrendEventKind` | `retest / break` |

### 字段

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `TrendLine` | role, first_index, first_price, second_index, second_price, slope, intercept, valid_from, valid_until | 对数线性趋势线；`slope` 为 log 价格/根 |
| `TrendEvent` | kind, role, direction, index, price, line_price, slope_pct, atr, first_index, second_index | 一次回踩或突破事件；`price` 为触发根收盘 |

### 不变式

1. 只使用 `confirmed=True` 且 `confirm_index is not None` 的折点；未确认折点不参与。
2. 支撑线取最近两个已确认 LOW，压力线取最近两个已确认 HIGH；锚点跨度 5~300 根。
3. 只保留顺势线：支撑斜率 > 0，压力斜率 < 0；其余丢弃。
4. `valid_from = max(second.confirm_index, second.index + 1)`；
   `valid_until = valid_from + max_line_age_bars`。事件只能发生在 `valid_from` 之后。
5. 同一角色只保留最新一条线；新同类折点确认后替换旧线。线过期后不再触发事件。
6. 回踩：前一根收盘在线内侧；当前根触及线 ±`touch_atr` ATR 且收盘回到内侧。
7. 突破：前一根收盘在线内侧；当前根收盘越过线 `break_atr` ATR。突破优先于回踩。
8. 同一条线的同类事件最多触发一次；突破后该线不再产生回踩。
9. 事件方向：支撑回踩做多、压力回踩做空；支撑跌破做空、压力突破做多。
10. 所有事件只使用触发根及之前的数据；不得用未来折点回填历史事件。

## TrendChannel / ChannelLine / ChannelBreak（L4.5b，图表事实）

由已确认 zigzag 折点构造的**线性**两点通道，只进入 `POST /api/studies` 的
`trend_channel` 数据集，不产生交易信号、不计算收益、不写证据。

### 枚举

| 枚举 | 取值 |
| --- | --- |
| `ChannelRole` | `upper / lower` |
| `ChannelSide` | `long / short` |
| `BreakTrigger` | `break / trend_confirm` |

### 字段

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `ChannelLine` | role, first_index, first_price, second_index, second_price, slope, valid_from, valid_until | 线性价格/根；`value_at(index)` 给出线上价格；`valid_until` 为被同角色下一条线替换的前一根，最新线为 `None` |
| `ChannelBreak` | side, role, index, price, line_price, first_index, second_index, break_index, trigger | `index` 为标记根；`break_index` 为首次穿越根；`line_price` 为破线根的线值 |
| `TrendChannel` | lines, breaks, version | `lines` 为全部可见 epoch（先 lower 后 upper）；version 为 `trend-channel-v4`；展示层用 `latest_channel_lines(per_role=N)` 截断 |

### 不变式

1. 只使用 `confirmed=True` 且 `confirm_index is not None` 的折点；
   `valid_from = second.confirm_index`，早于该根不可见。
2. 上沿取最近两个已确认 HIGH，下沿取最近两个已确认 LOW；展示不看斜率。
3. 信号只看顺势：下沿 `slope > 0`（低点抬升）才允许收盘跌破做空；
   上沿 `slope < 0`（高点降低）才允许收盘升破做多。
4. 破线必须得到 AlphaTrend 同向确认（下沿跌破需看跌，上沿升破需看涨）：
   - 破线当根已同向 → 标记在突破根，`trigger=break`；同根转向也按此处理。
   - 破线当根方向不符 → 进入候选；只有收盘始终守在破线外侧、期间 AlphaTrend
     转向同向，才在转向根标记，`trigger=trend_confirm`；先回到线内则作废。
   - 线在 `valid_from` 已在线外（出生即破）→ 出生根不标记，但同样进入候选；
     之后转向同向才在转向根标记。出生根即使已同向也不补报。
   - 新线启用时丢弃旧线尚未确认的候选；信号方向永远与 AlphaTrend 确认方向一致。
5. 无 ATR 缓冲、无过期、无最小跨度；破线 = 前一根收盘在线内、当前收盘严格在线外。
6. 出生即破的候选在收盘回到线内（含等于线）时作废，并重新武装；
   之后再次收盘在线外可触发新的破线。
7. 事件只读到 `settled_index`；线端点可以画到窗口最后一根。
   展示截断只影响 `lines` 的输出，不得在破线扫描前截断 epoch。
8. 与 `TrendLine` 的区别：线性而非对数、无 ATR 缓冲、无回踩事件、re-arm、
   AlphaTrend 确认、只做图表。

## SetupTrigger / SetupSample（L4.5b / L4.5c，派生对象，不落库）

P2 的交易假设只使用**已确认折点**作为触发锚点，一个折点最多产生一个同方向样本。
Setup 层只回答“是否触发、方向是什么”，收益由 `Episode` 的三重屏障计算。

### 枚举

| 枚举 | 取值 |
| --- | --- |
| `SetupId` | `S1_TREND_PULLBACK / S2_RANGE_REVERSAL / S3_RANGE_BREAKOUT` |
| `EvidenceTier` | `REGISTERED / A / B / C / REJECTED / INSUFFICIENT` |

### 规则

记 `a = atr[as_of]`，`facts` 为 `<= as_of` 的 confirmed 折点，`state` 由最近同类标签判定，
`range_high/range_low` 取最近 `range_lookback` 个 confirmed 折点的最高 high / 最低 low。

| ID | 前置 | 触发（收盘/折点） | 方向 |
| --- | --- | --- | --- |
| S1 趋势回撤 | `state=uptrend` 且最近折点 LOW 且 `close > ema[as_of]`；或镜像 | 在折点 `confirm_index` 入场 | `-pivot.kind` |
| S2 区间反转 | `state=range`；最近折点 LOW 距 `range_low <= tolerance*a`、收盘仍在区间内，且该 LOW 未跌破前低（`label != LL`）；或镜像（HIGH 未涨破前高，`label != HH`） | 同上 | `-pivot.kind` |
| S3 区间突破 | `state=range`；`close > range_high + buffer*a` 或 `close < range_low - buffer*a` | 同上 | 上破 +1 / 下破 -1 |

- S2 与 S3 由“收盘在区间内 / 外”互斥；S1 与 S2/S3 由 `state` 互斥。
- S2/S3 只在 `range.width_atr >= range_spec.min_width_atr` 时成立。
- S2 还要求**区间边界未被最新线段突破**：做多时最新 LOW 的标签不能是 `LL`，做空时
  最新 HIGH 的标签不能是 `HH`。否则 `range_low/high` 会被当前新极值刷新、距离恒为 0，
  “贴近边界”退化为恒真，会把趋势破位误判成区间反转。等值（`EQL/EQH`）不算突破。
- 不满足 ATR 有限、EMA 有限（S1）、区间宽度、边界完整性或折点不足时，不触发。

### 字段

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `SetupSpec` | `version, range_spec, epsilon_atr` | 规则参数；range 几何统一由 `RangeSpec` 提供 |
| `SetupTrigger` | `setup_id, direction, trigger_index, trigger_price, state, ema_side, range, atr, distance_to_boundary_atr` | `range` 为 `RangeContext | None`；S1 为 None |
| `SetupSample` | `setup_id, setup_version, symbol, interval, pivot_kind, direction, trigger_index, trigger_time, trigger_price, state, ema_side, range, regime, episode` | 一行样本；`range` 用于分层证据 |
| `SetupEvidence` | `setup_id, version, n, baseline_n, mean, median, win_rate, direction_hit, ci_low, ci_high, baseline_mean, lift, p_value, p_adjusted, train_mean, holdout_mean, positive_symbols, total_symbols, timeframe_consistent, tier, reason` | 一个 setup 的证据行 |

### 不变式

1. `trigger_index` 必须是当前折点的 `confirm_index`；所有 context 只使用
   `index/confirm_index <= trigger_index` 的数据。
2. 一个 `(setup_id, symbol, interval, trigger_index)` 只产一行；`episode.r_net` 为
   None 的未判定样本不进入统计。
3. 基线 = 同 `symbol × interval × pivot_kind × direction` 的**全部已判定 episode**，
   不加 setup 过滤；`BaselineSample` 同时携带该折点 as-of 的 `RangeContext`（若 state=range），
   供分层 ablation 使用。setup 与基线使用同一屏障、同一成本。
4. S1/S2 的 `direction = -pivot.kind`；S3 的 `direction` 由收盘突破方向决定
   （上破 +1 / 下破 -1）；方向不得由未来收益决定。
5. `direction_hit = mean(episode.label_sign == 1)`；`win_rate = mean(r_net > 0)`，
   两者必须分开报告。
6. Tier 只由 `setup_evidence.json` 产生；没有 Tier A/B 的 setup 不得进入 P3 交易卡；
   `REJECTED` 进入 kill list，`INSUFFICIENT` 只表示样本不足，不 kill。

## Hypothesis / TradeCard / PaperTradeResult（P3-paper / P4）

### Hypothesis

| 字段 | 说明 |
| --- | --- |
| `id` | `H1_MTF_REVERSAL` / `H3_ZONE_ENTRY` |
| `version` | `mtf-reversal-v1` |
| `status` | `EvidenceTier`；与证据行同一词表，不再单独定义 |
| `precondition / trigger / invalidation / target` | 文本规则，必须可复现 |
| `evidence_ref` | 证据行或 case study 引用；没有证据时为 case id |

`H1_MTF_REVERSAL` 的 ETH 2026-10-27 案例是 **case_study**，不是 P2 统计样本；
status 固定为 `INSUFFICIENT`，只能走 paper。

`H3_ZONE_ENTRY` 有独立的统计管线（`evidence/zone_entry.json`），状态由该文件决定，
不由人工填。它的 ETH/趋势案例只在文档里作为动机，不进入样本。

### ZoneEntry（H3 的触发对象）

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `ZoneEntrySpec` | `version, depth_min, depth_max, leg_min_atr, leg_max_atr, swing_min_atr, stop_atr, target_leg_mult` | 预注册参数；`zone-entry-v1` 后不得原地调参 |
| `ZoneSetup` | `symbol, interval, trigger_index, trigger_time, leg_high, leg_low, pullback_low, atr, depth, leg_atr, entry_price, stop_price, target_price, risk, r_multiple` | 一次触发；`entry_price = close[trigger_index]` |
| `ZoneOutcome` | `outcome, exit_index, exit_price, r_gross, r_net, bars_held` | 屏障结果；`outcome ∈ target/stop/open` |

`HtfTrendMask` 是 4h 的因果布尔序列：`close > EMA200` 且 `EMA200` 相对
`slope_lookback` 根前上行；对齐到低周期时只使用**已收盘**的高周期 bar。

不变式：

1. `leg_high` 是滚动最高价；`leg_low` 只在新高出现、且上一段回调 ≥
   `swing_min_atr` 时更新为那个回调低点。两者都只依赖 `<= trigger_index`。
2. `depth = (leg_high - pullback_low) / (leg_high - leg_low)`，命中
   `[depth_min, depth_max]` 才触发；`leg_atr = (leg_high - leg_low) / atr` 必须在
   `[leg_min_atr, leg_max_atr]`。
3. `stop_price = entry_price - stop_atr * atr`，`target_price = leg_high +
   target_leg_mult * (leg_high - leg_low)`；必须满足 `stop < entry < target`。
4. 同一根 bar 同时触及止损与目标时按**止损**处理；`r_gross` 用风险距离归一，
   `r_net = r_gross - entry * 2 * (fee + slippage) / risk`。
5. 触发不看未来：`htf` 掩码取上一根已收盘的 4h，`leg_high/leg_low/pullback_low`
   只累计到当前 bar。

### TradeIntent / TradeCard

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `TradeIntent` | `hypothesis_id, symbol, interval, direction, entry_time, entry_price, stop_price, target_price, invalidation_price, expires_at, snapshot_hash` | 一次可执行意图；来自假设触发，不来自收益 |
| `TradeCard` | `card_id, hypothesis_id, mode, symbol, interval, direction, entry_time, entry_price, stop_price, target_price, invalidation_price, expires_at, risk, reward, r_multiple, evidence_tier, warning, snapshot_hash, created_at` | 给 P3/P4 的完整卡 |

枚举：`TradeMode = paper / live`。

不变式：

1. `direction ∈ {+1, -1}`；做多 `stop < entry < target`，做空镜像。
2. `risk = abs(entry-stop)`、`reward = abs(target-entry)`、`r_multiple = reward/risk`。
3. `mode=live` 仅当 `evidence_tier ∈ {A, B}`；否则 `ValueError`。`paper` 始终允许，
   但必须带 `warning`。
4. `card_id` 由 hypothesis、intent、mode、evidence_tier 稳定生成；重复构建不变。
5. `expires_at` 之后不得再视为有效卡。

### PaperTradeResult

| 字段 | 说明 |
| --- | --- |
| `card_id` | 对应交易卡 |
| `outcome` | `target / stop / timeout / open` |
| `exit_time / exit_price` | 未触发时为空 |
| `r_gross / r_net` | 按风险距离归一化；成本按全仓位计一次 |
| `mfe_r / mae_r` | 入场后最大有利/不利偏移，以 R 计 |
| `bars_held` | 已持有 K 线数 |

不变式：同一根同时触及 target 与 stop 时按 stop；`open` 时收益字段为空；
`r_net <= r_gross`（成本非负）；只使用 `entry_time` 之后的 K 线。

## MarketOverview（L4.5 行情概览，派生对象，不落库）

Symbol 级、固定 1d/4h/1h/15m/5m 的事实行集合。它不是决策对象：不回答“能不能交易”，
不输出 action / 理由 / 情景 / 入场 / 止损 / 目标 / 仓位 / 概率。每行只描述该周期在
各自 as-of（最后一根已收盘 K 线）上的价格、AlphaTrend、EMA200、zigzag 结构、形态与关键位。

### 枚举

| 枚举 | 取值 |
| --- | --- |
| `OverviewStatus` | `ok / error` |
| `BarDirection` | `up / down / flat / unknown` |
| `AlphaTrendState` | `bullish / bearish / unknown` |
| `TouchFact` | `close_breach / wick / none` |
| `OverviewLevelSource` | `pivot / alpha / ema` |
| `FormingLabelStatus` | `guaranteed / borderline / unknown` |
| `KeyLevelKind` | `support / resistance / potential_support / potential_resistance` |
| `KeyLevelSource` | `pivot / alpha / ema` |

### 字段

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `BarFact` | `direction, change, change_pct, amplitude_pct, atr, atr_pct` | 最后一根已收盘 vs 前一根；振幅 `(high-low)/prev_close`；ATR(8) |
| `AlphaTrendFact` | `state, alpha_value, side, distance_atr, distance_pct, touch, segment_bars` | `state` 由 `trend` 符号决定；`distance_*` 为 `(close-alpha)/...`；`touch` 只看 as-of 当根 |
| `EmaZigzagIntersection` | `segments_checked, crossings, last_time, last_price` | 只扫 confirmed 折点的最近 N 条线段；`crossings` 为符号翻转次数 |
| `EmaFact` | `value, side, distance_atr, distance_pct, zigzag_intersection` | `distance_atr=(close-ema)/atr` |
| `ZigzagFact` | `state, last_high_label, last_low_label, last_confirmed, forming, forming_label, range` | `forming` 是未确认折点，`confirmed=False`、`label=NA`，价格可能变化；`forming_label` 是可能提前确定的标签 |
| `FormingLabelFact` | `label, status, delta_atr, previous_price, running_price` | 只有 running low/high 超过前一个同类 confirmed 折点 `epsilon_atr` 时才给 LL/HH；`delta_atr` 带符号 |
| `RangeFact` | `shape, location, high, low, width_atr, upper_touches, lower_touches, label_sequence, provisional, provisional_label` | `shape` 可由 confirmed labels + 可选 provisional 标签计算；高低边界仍只来自 confirmed 折点 |
| `OverviewLevel` | `price, kind, source, distance_atr, distance_pct` | `source=pivot/alpha/ema`；距离为 `(price-close)/...` |
| `KeyLevelFact` | `price, kind, source, formed_time, break_time` | 单周期关键位事实：confirmed Zigzag 折点（含突破翻转）+ AlphaValue + EMA200；`break_time` 只在当前处于突破翻转侧时非空 |
| `KeyLevelRow` | `price, interval, kind, source, distance_atr, distance_pct, formed_time, break_time` | 跨周期平铺表行；距离统一以 5m 周期 as-of 收盘价为参考价 |
| `TimeframeOverview` | `interval, as_of_index, as_of_time, last_price, bar, alpha_trend, ema200, zigzag, patterns, levels, key_levels, quality` | 单周期事实行；`levels` 为原有最近 4 条概览关键位，`key_levels` 为 600 根内全量关键位；`status/error/stale/warning` 在 API DTO 上 |
| `MarketOverview` | `version, symbol, market, generated_at, reference_price, key_levels, timeframes` | symbol 级聚合；行顺序固定；`key_levels` 为跨周期平铺表 |

### 不变式

1. 每行 as-of 是该周期自己的最后一根已收盘 K 线；不同周期不共享时间戳，也不按行号对齐。
2. `BarFact` 的涨跌/振幅只取最后一根已收盘 vs 前一根；`atr` 用 ATR(8)，`*_pct` 为小数。
3. `AlphaTrendFact.state` 由 `trend` 符号决定；`segment_bars` 从最近 `is_breakout` 起算；
   `touch` 优先级：收盘穿越 > 影线触及 > none；alpha/trend 不可得时 touch 为 null。
4. `ZigzagFact` 的结构/标签/最近确认折点只来自 snapshot 的 confirmed 折点；`forming` 显式
   标记未确认，不能参与结构判定或关键位。
5. `EmaZigzagIntersection` 只扫 confirmed 折点，不含 forming 腿；NaN EMA 跳过；同一点
   不重复计数。
6. `OverviewLevel` 来自 `snapshot.levels`（已含最近折点支撑/阻力与 AlphaValue）**再加一次
   EMA200**；不得重复追加 Alpha；按 `abs(distance_atr)` 升序，最多 4 条。
7. 形态只复用 snapshot 的 confirmed 形态（最近 60 根、最多 4 个）；forming 不进入概览。
8. 输出不含 action / entry / stop / target / size / 概率 / 建议；加入关键位表后版本为
   `overview-v2`，字段增删或语义变化必须提升版本。
9. forming 折点的**价格**永远不是 confirmed 事实；只有 `forming_label` 可以在破位超过
   `epsilon_atr` 时提前给出 LL/HH。HL/LH/EQL/EQH 在段结束前不能提前确定。
10. `forming_label.status=guaranteed` 仅当 running low/high 相对前一个同类 confirmed 折点
    超过 `epsilon_atr`（用 as-of ATR 近似）；容差内为 `borderline`；未破位为 `unknown`。
11. `RangeFact.shape` 用 confirmed labels + 可选的 guaranteed forming label 计算；
    `provisional=True` 且 `provisional_label` 非空时才表示“含未确认标签”。
    `high/low/width/touches/location` 仍只来自 confirmed 折点。
12. provisional 事实不进入 `MarketSnapshot`、`detect_patterns`、策略或证据链；
    `snapshot-v2` 契约不变。
13. 关键位 `key_levels` 来源限定为：confirmed Zigzag 折点（`confirm_index <= as_of_index`）、
    as-of 的 AlphaValue、as-of 的 EMA200；未确认折点、摆动点、FVG、趋势线、区间边界不进入一期关键位表。
14. Zigzag 折点关键位采用**三态生命周期**（只用该周期自己 `<= as_of` 的收盘价从
    `confirm_index` 起按时间扫描）：
    ACTIVE（未破：高点=阻力、低点=支撑）→ FLIPPED（确认后首次收盘越过：高点
    `close > price` / 低点 `close < price`，变为潜在支撑/潜在阻力，`break_time` 为首次
    越过的 K 线时间）→ INVALIDATED（翻转后任一收盘回到原侧：高点 `close <= price` /
    低点 `close >= price`，终态）。INVALIDATED 不恢复原角色、不因再次突破复活，
    不输出到关键位表。AlphaValue / EMA200 仍按该周期 as-of 收盘价归为支撑或阻力。
15. 突破只认收盘价，不加 buffer，影线不算；只输出 ACTIVE / FLIPPED 的折点关键位。
16. 回溯上限为概览每周期加载的 600 根 `bar_limit`，不额外拉更长历史；按周期分别计算，不跨周期对齐 as-of。
17. 关键位表平铺不合并；`reference_price` 统一取 5m 周期 as-of 收盘价，5m 行失败时为 None，
    所有 `distance_pct` / `distance_atr` 为 None；`distance_pct = (price - reference_price) / reference_price`，
    `distance_atr = (price - reference_price) / 该周期 ATR`；按 `abs(distance_pct)` 升序、
    缺失置后，再按价格 / 周期顺序稳定排序。
18. 关键位表只描述事实，不输出 action / entry / stop / target / size / 建议。

## DecisionRecord（L4.5e，落库日志）

一次决策记录，append-only。当前 `Guidance` 已退役，无 UI 生产者；字段保留给后续审计/研究。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `decision_id` | str | `symbol:interval:as_of_index:action:snapshot_hash` 的 SHA-256 前 16 位 |
| `symbol / interval` | str | 品种与周期 |
| `as_of_index` | int | 决策时点 |
| `as_of_time` | int \| None | UTC 秒 |
| `action` | `DecisionAction` | `no_trade / watch / trade` |
| `reason` | str | 人类可读理由，由写入方约定 |
| `snapshot_version` | str | 快照契约版本 |
| `snapshot_hash` | str | 快照规范化 JSON 的 SHA-256 |
| `evidence_refs` | tuple[str, ...] | 证据行 ID；P0 为空 |
| `created_at` | str | ISO 8601 UTC |

不变式：

1. 同一 `(symbol, interval, as_of_index, action, snapshot_hash)` 的 `decision_id` 稳定。
2. 日志只追加，不修改历史行；重复写入同一记录是允许的（幂等 ID，不做去重）。
3. `evidence_refs` 非空时，每个引用必须能在证据库中找到；P0 不校验，P2 接入。
4. 读取时字段缺失或枚举非法直接报错，不允许静默跳过坏行。

## EvidenceRecord（L4.5c，落盘证据）

所有假设（setup、zone entry、生成器枚举出的 spec）共用**同一条证据行**。不同家族只在
`family` 与 `extras` 上不同，不允许再长出第二套字段。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `hypothesis_id` | str | `S1_TREND_PULLBACK` / `H3_ZONE_ENTRY` / 生成的 spec id |
| `version` | str | 规则版本；参数变了就是新版本 |
| `family` | str | 统计族，`setup-v1` / `zone-entry-v1` / `generated-*`；M 与预算按族统计 |
| `tier` | `EvidenceTier` | 唯一结论词表，见下 |
| `reason` | str | 判定理由，必须能直接展示 |
| `spec_hash` | str | 规范 JSON 的 SHA-256 前 16 位；台账主键 |
| `data_start / data_end` | str | 数据窗口，ISO 8601 UTC |
| `n` | int | 有效样本数 |
| `mean / median / win_rate` | float | 净 R 口径；`win_rate = r_net > 0` 的比例 |
| `ci_low / ci_high` | float | bootstrap 95% CI |
| `baseline_n / baseline_mean` | int \| None / float \| None | 无匹配基线时为 None，**不得写 0** |
| `lift / p_value / p_adjusted` | float \| None | 无基线或未做检验时为 None |
| `direction_hit` | float \| None | 方向命中率，与 win_rate 分开 |
| `train_mean / holdout_mean` | float \| None | 70/30 |
| `positive_symbols / total_symbols` | int \| None | 品种广度 |
| `timeframe_consistent` | bool \| None | 跨周期符号一致性；单周期时 None |
| `extras` | dict | 家族特有指标（如 `by_symbol`、`mean_risk_pct`），不得承载判定逻辑 |

枚举 `EvidenceTier`：

| 取值 | 含义 | live |
| --- | --- | --- |
| `REGISTERED` | 已注册、未评估 | 否 |
| `A` | 全部门槛通过 | 是 |
| `B` | 显著但广度/周期一致性不足 | 是（小仓） |
| `C` | 样本够但未达 B | 否 |
| `REJECTED` | 均值或 lift ≤ 0 | 否，进 kill list |
| `INSUFFICIENT` | 样本不足，不下结论 | 否 |

不变式：

1. `tier` 是唯一结论词表，不再有 `SetupTier` 与 `HypothesisStatus` 两套。
2. 无基线时 `lift` / `baseline_mean` / `baseline_n` 全为 None；把“不可识别”写成 0 是错误。
3. `n < 30` 只能是 `INSUFFICIENT`。
4. `spec_hash` 由规则与参数规范化后取哈希；同输入必须同哈希。

## HypothesisDoc（L4.5c，派生对象，不落库）

点击一个假设时展示的说明书。它不参与判定，只是把已注册规则翻译成人话。

| 字段 | 说明 |
| --- | --- |
| `title / summary` | 一句话名称与定位 |
| `entry` | 有序的入场条件；最后一条必须是“哪一根收盘入场” |
| `exit` | 止损、目标、时间出场、同根双触发规则 |
| `invalidation` | 什么情况下这个场景作废 |
| `params` | 实际生效的数值参数 |
| `source` | 规则所在文件与版本 |

不变式：

1. 说明书只能来自注册常量或证据 `extras.params`，不得在接口层临时拼数字。
2. 未注册的假设必须有显式回退（标题 = ID，`source = 未注册`），不能静默展示空文本。
3. `entry` 的最后一条必须说明入场时点（收盘价 / 哪一根），不能只写条件。

## Trial（L4.5c，append-only 台账）

一行 = 一次尝试，事实来源是 `evidence/trials.jsonl`。

| 字段 | 说明 |
| --- | --- |
| `trial_id` | `sha256(spec_hash:data_end)` 前 16 位；同一规格同一窗口重复写入是幂等的 |
| `spec_hash` | 关联证据行 |
| `hypothesis_id / family / version` | 归属 |
| `tier` | 本次尝试的结论 |
| `n / mean / ci_low / ci_high / p_adjusted` | 摘要，便于列表页不读大文件 |
| `params` | 数值参数，用于近邻判定 |
| `data_start / data_end / recorded_at` | 时间 |
| `note` | 备注（如 `rerun`、`baseline`） |

不变式：

1. 台账只追加，不删改；重复 `trial_id` 写入直接跳过（幂等）。
2. **M 用 distinct `spec_hash` 计数**，不是行数：同一 spec 重跑不增加 M。
3. 同一 `family` 的尝试次数受预算约束；超过预算的新 spec 必须被拒绝，而不是继续跑。
4. 参数距离在容差内视为同一尝试的近邻，只做提示，不改变 M。

## SampleRecord（L4.5c，落库）

一行 = 一次已判定触发，写 `evidence/samples/{hypothesis}.jsonl`。它描述“当时发生了什么”，
不参与 Tier 判定，也不能当作独立证据。

| 字段 | 说明 |
| --- | --- |
| `sample_id` | `{hypothesis}:{symbol}:{interval}:{trigger_time}`，稳定主键 |
| `direction / trigger_time` | 方向与触发根时间 |
| `entry / stop / target` | 三个价位；setup 用屏障价，H3/生成 spec 用腿低止损与腿高目标 |
| `outcome` | `target / stop / timeout / open / unresolved` |
| `exit_time / exit_price` | 出场位置；未平仓时仍有数据末端，界面标 `open` |
| `r_net / r_gross / mfe_atr / mae_atr` | 与证据同口径 |
| `label_atr / label_sign` | 结构本身走多远，和出场规则无关 |
| `bars_held` | 出场根 − 入场根；没有出场时退回段长 |
| `regime / state / range_*` | 触发时的 as-of 结构 |
| `extras` | `range_high/range_low`、`leg_high/leg_low`、`atr_at_entry` 等 |

> `distance_to_boundary_atr` 的口径是**入场到区间另一侧**的距离（≈ 区间宽度 + 突破幅度），
> 不是到突破边界的距离。突破边界外的距离由复盘层按 `entry - range_high`（多头）或
> `range_low - entry`（空头）重算，见 `TradeReview.breakout.extension_atr`。

不变式：

1. `sample_id` 在同一假设内唯一；重跑整体覆写该文件，不追加。
2. `label_sign` 与 `direction` 分开：方向对但亏钱是独立诊断视图，不得混为一谈。
3. 样本文件只是展示与离线分析入口；任何 Tier 结论仍只看 `evidence/*.json`。

## TradeReview（L4.5c，复盘产物）

复盘不是证据，也不落 `evidence/`：它读 `SampleRecord` + 行情，写
`.data/trade-review/{hypothesis}.md` 与 `.json`。一个 `SampleReview` 对应一笔样本，
字段分为四组：

| 组 | 字段 | 口径 |
| --- | --- | --- |
| 锚点 | `entry_index / trigger_time / direction / entry / stop / target / outcome / r_net` | 来自样本；入场根由 `trigger_time` 在行情中定位 |
| 入场结构 | `state / ema_side / range(shape/location/high/low/width/touches) / pivots` | 只用 `<= trigger_index` 的 confirmed 折点重算 |
| 突破几何 | `extension_atr / stop_vs_boundary_atr / target_vs_boundary_atr / target_vs_measured / bars_since_breakout / range_age_bars` | 边界 = 区间上/下轨；正数表示在边界外侧 |
| 跟随与归因 | `follow(bars_to_stop_wick/close/reentry/target) / checks / reasons` | 逐根扫描；原因码是固定词表，带数值证据 |

不变式：

1. `stop_vs_boundary_atr < 0` 表示 1 ATR 止损整体落在区间内部；不得改写成“止损正确”。
2. `bars_to_stop_wick` 与 `bars_to_stop_close` 分开：影线止损不等于收盘确认失效。
3. 低周期 `follow` 的 `range_high/low` 必须用**入场周期**的区间边界，不能用低周期自己的区间。
4. 复盘阈值（1 ATR 追突破、100 根旧区间、测量幅度 50%）只用于描述；修改它们不需要
   升 spec 版本，但也不得据此修改 `setup-v1` 参数或 Tier。

## ExitVariant（L4.5c，诊断产物）

出场对照不进入证据，只写 `.data/trade-review/{hypothesis}_exit_variants.md/.json`。
一个 `VariantTrade` = 一个样本 × 一个 `ExitVariant`：

| 字段 | 说明 |
| --- | --- |
| `stop_mode / stop_atr` | `fixed` = 入场价 ∓ N ATR；`struct` = 区间边界 ∓ 0.25 ATR |
| `target_atr / partial / trail_atr` | 目标距离；目标位平仓比例；目标后跟踪距离 |
| `close_invalidation` | 收盘回到区间内是否立即退出 |
| `max_risk_atr` | 结构止损风险上限；超过则 `traded=false` |
| `r_net` | 以入场 ATR 为 R 单位，扣除一次往返成本；部分止盈仍按一次往返近似 |
| `bars_held / exit_reason` | 相对根数与 `stop / target / timeout / trail / reentry` |

不变式：

1. 所有变体共用同一 `entry / atr / range_high / range_low`，不得为变体重新选入场。
2. 同一根同时触及止损与目标时按止损；跟踪价只用当前根收盘前的高/低，下一根生效。
3. `max_bars` 是固定 horizon，超过原 episode 段末仍继续计算；因此结果不是 P2 证据。
4. 结构止损跳过的样本不计 0R，聚合必须同时报告 `traded / skipped`。

## CaseSpec（L4.8，注册表）

`evidence/cases.json` 的一行 = 一个可审计的研究案件。它只声明“审计对象是什么”，
不计算收益、不判定 Tier。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `case_id` | str | 稳定主键；与 `hypothesis_id` + `version` 一起标识一次研究 |
| `hypothesis_id / version` | str | 归属与规则版本 |
| `spec_path` | str | 规则实现所在文件（相对仓库根） |
| `spec_hashes` | list[str] | 可选；不填时从证据 JSON 的 `records[].spec_hash` 提取 |
| `command` | list[str] | 复现命令；只展示、由人工在终端执行，API 不自动跑 |
| `data` | `DataSpec \| None` | 冻结数据源；`None` 表示原始数据已不可得 |
| `outputs` | list[`OutputSpec`] | 产物清单 |
| `blocked_reason` | str \| None | 数据源缺失等原因；有值时案件只读，不允许冻结 |

`DataSpec`：

| 字段 | 说明 |
| --- | --- |
| `market` | `spot` / `usdm`；必须与证据生成时的口径一致 |
| `symbols / intervals` | 参与的数据集；按 `path_template` 展开 |
| `path_template` | `.data/klines/{market}/{symbol}_{interval}.parquet` |
| `window.start / window.end` | ISO UTC；`end = "latest"` 时在冻结时解析为数据末端 |

`OutputSpec`：`path`、`kind`（`json` / `jsonl` / `parquet`）、`append_only`。

不变式：

1. `data = None` 或 `blocked_reason` 非空时，禁止生成 manifest；前端显示阻塞原因，
   而不是伪造一份“可复现”的指纹。
2. `market` 必须与证据实际使用的市场一致；现货/永续混用属于数据口径错误。
3. 数据窗口冻结后，窗口外的 K 线变化不影响指纹；窗口内任何一根变化都必须改变指纹。

## ArtifactManifest（L4.8，落盘审计对象）

一次冻结的产物快照，append-only 写入 `evidence/manifests/{case_id}.jsonl`，
最新一行是当前审计对象。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `case_id / hypothesis_id / version` | str | 归属 |
| `manifest_hash` | str | 稳定字段的 SHA-256 前 16 位 |
| `created_at` | str | 冻结时间；**不参与** `manifest_hash` |
| `git` | `GitState` | `commit`、`dirty`、`dirty_files` |
| `environment` | `EnvironmentState` | Python 版本、`uv.lock` SHA-256 |
| `spec` | `SpecRef` | 规则文件 SHA-256 + `spec_hashes` |
| `data` | `DataFingerprint` | 冻结窗口、逐文件行数/缺口/内容指纹、聚合指纹 |
| `command` | list[str] | 复现命令 |
| `outputs` | list[`OutputRef`] | 每个产物的语义哈希、行数、是否 append-only |

`DataFileFingerprint`：`path / symbol / interval / step_seconds / rows / first_time /
last_time / missing_bars / gap_ratio / digest`。

`OutputRef`：`path / kind / rows / semantic_hash / append_only`。

不变式：

1. `manifest_hash = spec_hash_of(稳定字段)`；`created_at`、文件 mtime、绝对路径
   不参与哈希。
2. 数据指纹只覆盖 `window` 内的 K 线，按 `time` 排序后对 `time + OHLCV` 的
   规范化字节取哈希；parquet 文件级元数据不参与。
3. JSON 产物忽略 `generated_at`；JSONL 产物忽略 `recorded_at`。这是语义哈希，
   不是文件哈希。
4. append-only 产物冻结 `rows + prefix_hash`；文件后续追加不影响校验，
   前缀被改写才失败。
5. `dirty = true` 的 manifest 可以生成，但校验状态必须是 `DIRTY_WORKTREE`，
   不得视为可审计。

## AuditReview（L4.8，append-only）

一行 = 一次人工审计，写 `evidence/audits.jsonl`。它只记录“人检查了什么、结论是什么”，
不重算统计、不改变 Tier。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `review_id` | str | `sha256(case_id\|manifest_hash\|created_at\|reviewer)` 前 16 位 |
| `case_id / manifest_hash` | str | 被审对象；`manifest_hash` 是绑定键 |
| `reviewer` | str | 审计人标识 |
| `scope` | `ReviewScope` | `manifest` < `samples` < `claim`，强度递增 |
| `verdict` | `ReviewVerdict` | `pass` / `concern` / `fail` |
| `checklist` | dict[str, bool] | 勾选项，如 `git_clean / spec_match / data_match / outputs_match` |
| `sample_ids` | list[str] | 逐笔审计抽到的样本；`scope=manifest` 时为空 |
| `findings` | list[`AuditFinding`] | `severity / where / note` |
| `created_at` | str | 记录时间 |

不变式：

1. 追加写入；同一 `review_id` 重复写入是幂等的，不产生第二行。
2. `verdict != pass` 必须至少有一条 `finding`；`verdict = pass` 不得包含
   `blocker` 级 finding。
3. `expired` 是读取时推导：`review.manifest_hash` 与最新 manifest 不一致即失效；
   不重写历史记录。
4. `scope=manifest` 只证明“指纹未漂移”；要支持 paper/live 判定，至少需要
   `scope=samples` 且 `verdict=pass`。

## ReviewTrade / ReviewAnnotation / ReviewMetrics（L4.9，复盘台）

### 枚举

| 枚举 | 取值 | 说明 |
| --- | --- | --- |
| `ReviewSide` | `LONG / SHORT` | 仓位方向 |
| `ReviewProcess` | `GOOD / WRONG / UNCLEAR` | 人工过程判断，不直接等于盈亏 |
| `ReviewStatus` | `PENDING / REVIEWED / SKIPPED` | 由标注推导 |
| `MetricsSource` | `COMPUTED / PARTIAL / MISSING` | 行情覆盖质量 |
| `FillCoverage` | `FULL / PARTIAL / NONE` | 成交明细按时间窗口近似匹配的覆盖度 |

### ReviewTrade（仓位级事实 + 派生）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id / index` | str / int | `positionId`；按开仓时间排序的 1-based 序号 |
| `symbol / side / leverage` | str / enum / float | 交易所原始字段 |
| `opened / closed` | int | UTC 秒；存储用毫秒、API 统一秒 |
| `entry_px / exit_px / qty` | float | 均价、最大持仓量 |
| `notional` | float | `maxOpenInterest × avgCost` |
| `pnl / price_pnl_pct / roi_pct` | float | 已实现盈亏；价格口径收益；保证金口径 ROI |
| `hold_hours / open_month` | float / str | 持仓时长；UTC 月份 |
| `concurrent_notional` | float | 开仓时点同时在场名义合计 |
| `size_percentile` | float | 该笔名义在数据集内的分位（0..1） |
| `fill_count / fill_coverage` | int / enum | 成交明细仅按 symbol + 时间窗口近似匹配，不伪造 positionId 关联 |

### ReviewAnnotation（append-only）

一行 = 一次人工修改，最新一行生效。字段：`trade_id / reviewed / skipped / process / note / updated_ms`。
`status` 读取时推导：`reviewed → REVIEWED`，`skipped → SKIPPED`，否则 `PENDING`。

### ReviewMetrics（行情派生，不落原始仓位）

| 指标 | 公式 |
| --- | --- |
| `mae_pct` | LONG `min(low)/entry-1`；SHORT `1-max(high)/entry`；≤0 |
| `mfe_pct` | LONG `max(high)/entry-1`；SHORT `1-min(low)/entry`；≥0 |
| `capture` | `price_pnl_pct / mfe_pct`，仅 `mfe_pct > 0` |
| `mae_multiple` | `price_pnl_pct / |mae_pct|`，仅 `mae_pct < 0`；不叫 R，因为无事前止损 |
| `entry_efficiency` | `mfe_pct / (mfe_pct - mae_pct)`，分母 > 0 |
| `post_exit_drift_pct` | 出场后 20 根收盘价按同方向相对出场价的变化，明确标记为事后指标 |

MAE/MFE 使用 `[opened, closed]` 内最细可用周期；展示周期只影响图表，不改变指标口径。
窗口内 K 线少于期望 90% 或缺出场根 → `PARTIAL`；无 K 线 → `MISSING`，所有指标为 `null`。

## 前端图表工作区状态（UI-only，2026-12-02）

仅用于浏览器展示编排，不进入后端契约：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `layout` | `"1x1" \| "2x1" \| "1x2" \| "2x2"` | 固定网格布局 |
| `activePaneId` | `string` | 活动面板，决定顶栏、侧栏、回测与绘图作用域 |
| `panes[]` | `{ id, market, symbol, interval }` | slot 配置；同一工作区共用标的，各自周期 |
| `sync.crosshair` | `boolean` | 十字光标联动，默认开启 |
| `sync.timeRange` | `boolean` | 时间轴联动，默认关闭 |

- 面板运行时数据（`ChartResponse`、`StudyWorkspace`、请求序号、刷新窗口）只存在内存，
  不落 localStorage；刷新后按配置重新拉取。
- 指标/策略配置仍是工作区级，分别沿用 `cpr.indicators.v2` / `cpr.strategies.v1`；
  时间轴视图按 `paneId:market:symbol:interval` 存在 `cpr.view.v1` 下。
- 绘图按 `market:symbol` 共享，面板周期只影响可见性过滤，不产生第二份绘图数据。
- 工作区状态校验失败（未知布局、重复 slot、非法周期/市场）时整份丢弃，回退到
  `cpr.prefs.v1` 的单图配置。

## 下游消费约定

L4a 与 L4b 的输入不同，不得互相复用归一化逻辑：

- **L4a 规则形态**读 `pivots + atr + close`，按窗口做确定性几何谓词；可解释、可单测，
  不需要历史库，也不经过 `legs.py` / `StructureWindow`。
- **L4b 相似性引擎**读 `StructureWindow.features`，并以 `as_of_index` 做时点对齐与近邻去重；
  `symbols` 只做过滤，**不得作为匹配主键**（它是 `legs` 的确定性函数，不携带额外信息）。
- 展示层可使用 confirmed 与 forming；任何产出信号、概率或回测的路径必须同时满足
  `status == confirmed` 且以 `confirmed_at_index` 对齐，禁止用 `start_index` / `end_index` 代替。

## L6 交易执行（P0：模拟盘）

交易层是落库领域，不是研究派生对象。P0 只支持本地模拟账户、USDT-M 永续、1x、
bar 级成交；实盘 / 测试网在 P1 接入。

### 枚举

| 枚举 | 值 | 说明 |
| --- | --- | --- |
| `AccountKind` | `paper` / `testnet` / `live` | P0 只接受 `paper` |
| `AccountStatus` | `active` / `archived` | 归档账户不再参与运行 |
| `RunStatus` | `running` / `paused` / `stopped` / `error` | 运行状态 |
| `OrderSide` | `buy` / `sell` | 下单方向 |
| `PositionSide` | `long` / `short` | 持仓方向 |
| `OrderType` | `market` / `limit` | P0 只产生市价单 |
| `OrderStatus` | `filled` / `rejected` / `canceled` | paper 立即成交；拒单保留审计 |
| `ExitReason` | `signal` / `stop` / `target` / `timeout` / `reverse` / `command` / `reconcile` | 平仓原因 |
| `CommandAction` | `pause` / `resume` / `close_all` / `kill_switch` | 控制面 |
| `CommandStatus` | `pending` / `running` / `succeeded` / `failed` | 命令状态机 |

### Account

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | 稳定 ID，`acct_` + uuid |
| `kind` | `AccountKind` | P0 固定 `paper` |
| `venue` | str | `binance` |
| `market` | `Market` | P0 固定 `usdm` |
| `label` | str | 用户可读名称，同账户可重复 |
| `status` | `AccountStatus` | 归档后不可创建新 run |
| `initial_balance` | float | 初始 USDT 余额 |
| `balance` | float | 当前钱包余额（已扣开仓手续费、已加已实现盈亏） |
| `credential_ref` | str / None | 实盘/测试网凭据引用；P0 为空 |

派生字段：`margin_used = Σ(active position entry_notional / leverage)`；
`available = balance - margin_used`；`equity = balance + Σ(unrealized_pnl)`。

### StrategyRun

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | `run_` + uuid |
| `account_id` | str | 账户 |
| `strategy_id` / `strategy_version` | str | 注册表策略与版本 |
| `instrument` | str | `binance:usdm:BTCUSDT` |
| `market` / `symbol` | `Market` / str | 冗余便于查询 |
| `interval` | str | 执行周期；允许 `SUPPORTED_INTERVALS` 全部周期（1m…1M） |
| `params_json` | str | 已解析并补默认值的参数 |
| `per_order_notional` | float | 每次开仓名义价值（USDT） |
| `qty_step` | float | 数量步长；P0 默认 0.001 |
| `min_notional` | float | 最小名义价值，默认 5.0 |
| `fee` / `slippage` | float | 单边成本，默认 0.0005 / 0.0002 |
| `max_bars` | int | 重放历史上限，默认 50000 |
| `status` | `RunStatus` | 运行状态 |
| `desired_state` | `running` / `paused` | 期望状态，重启后按此恢复 |
| `last_bar_time` | int / None | 最近一次成功评估的已收盘 bar（epoch 秒） |
| `last_error` | str / None | 最近错误 |
| `created_at` / `updated_at` | str | ISO UTC |

### Order

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | `ord_` + uuid |
| `account_id` / `run_id` / `position_id` | str | 归属 |
| `instrument` / `market` / `symbol` | str / enum / str | 标的 |
| `side` / `position_side` | enum | 买卖与持仓方向 |
| `type` | `OrderType` | P0 固定 `market` |
| `quantity` | float | 下单数量 |
| `reference_price` | float | 信号/回测给出的参考价 |
| `status` | `OrderStatus` | paper 直接 `filled` |
| `reason` | str | 开仓/平仓原因或拒单原因 |
| `signal_bar_time` | int | 触发信号 bar 的 epoch 秒 |
| `created_at` / `updated_at` | str | ISO UTC |

### Fill

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | `fill_` + uuid |
| `order_id` / `account_id` / `run_id` / `position_id` | str | 归属 |
| `side` | `OrderSide` | 成交方向 |
| `quantity` | float | 成交数量 |
| `price` | float | 滑点调整后的成交价 |
| `fee` | float | 手续费（计价币） |
| `slippage_cost` | float | 相对参考价的滑点成本 |
| `realized_pnl` | float | 平仓成交的毛盈亏（未扣手续费）；开仓为 0 |
| `ts` | int | 成交时间（bar 收盘时间） |

### Position

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | `pos_` + uuid |
| `account_id` / `run_id` | str | 归属 |
| `instrument` / `market` / `symbol` | str / enum / str | 标的 |
| `position_side` | `PositionSide` | 多/空 |
| `quantity` | float | 当前数量；0 表示已平 |
| `entry_price` | float | 开仓均价（滑点后） |
| `entry_fee` | float | 开仓手续费 |
| `entry_time` | int | 开仓 bar 时间 |
| `status` | `open` / `closed` | 状态 |
| `exit_price` / `exit_time` / `exit_reason` | float / int / enum / None | 平仓信息 |
| `realized_pnl` | float | 毛盈亏 − 开平手续费 |
| `fees` | float | 开平手续费合计 |
| `created_at` / `updated_at` | str | ISO UTC |

### EquitySnapshot

`account_id / run_id / ts / balance / margin_used / unrealized / equity`。
每完成一次 bar 评估写入一行；用于权益曲线与账户看板。

### Command

`id / account_id / run_id / action / status / params_json / result / idempotency_key /
requested_at / started_at / finished_at / updated_at`。`idempotency_key` 唯一；
重复提交返回既有命令，不重复执行。

### 表清单

```
accounts(id PK, kind, venue, market, label, status, initial_balance, balance,
         credential_ref, created_at, updated_at)
strategy_runs(id PK, account_id, strategy_id, strategy_version, instrument, market,
              symbol, interval, params_json, per_order_notional, qty_step, min_notional,
              fee, slippage, max_bars, status, desired_state, last_bar_time,
              last_error, created_at, updated_at)
orders(id PK, account_id, run_id, position_id, instrument, market, symbol, side,
       position_side, type, quantity, reference_price, status, reason, signal_bar_time,
       created_at, updated_at)
fills(id PK, order_id, account_id, run_id, position_id, side, quantity, price, fee,
      slippage_cost, realized_pnl, ts)
positions(id PK, account_id, run_id, instrument, market, symbol, position_side,
          quantity, entry_price, entry_fee, entry_time, status, exit_price, exit_time,
          exit_reason, realized_pnl, fees, created_at, updated_at)
commands(id PK, account_id, run_id, action, status, params_json, result,
         idempotency_key UNIQUE, requested_at, started_at, finished_at, updated_at)
equity_snapshots(id INTEGER PK AUTOINCREMENT, account_id, run_id, ts, balance,
                 margin_used, unrealized, equity)
runtime_heartbeats(run_id PK, status, last_bar_time, heartbeat_at, last_error)
```

索引：`strategy_runs(account_id, instrument)` 上的活跃唯一索引；
`orders(run_id, created_at)`、`fills(run_id, ts)`、`positions(account_id, status)`。

### 不变式

1. **账户隔离**：任何订单、成交、持仓、权益查询都必须带 `account_id`；跨账户 ID 视为不存在。
2. **活跃运行唯一**：同一 `(account_id, instrument)` 只允许一个 `running / paused` run。
3. **持仓数量守恒**：`position.quantity = Σ(开仓 fill.qty) − Σ(平仓 fill.qty)`；平仓不得超过当前数量。
4. **余额守恒**：开仓 `balance -= entry_fee`；平仓 `balance += gross_pnl - exit_fee`；
   `realized_pnl = gross_pnl - entry_fee - exit_fee`。
5. **保证金约束**：新开仓要求 `available >= entry_notional + entry_fee`（1x）；不足则拒单。
6. **幂等**：同一 `run_id + signal_bar_time + 方向` 不重复开仓；同一 `last_bar_time` 不重复评估。
7. **只读边界**：`server/trading.py` 不写订单/成交/持仓；运行器不写 `evidence/`。
8. **成本口径**：`gross_pnl` 用滑点后成交价；`fee` 按成交名义价值单边计；净盈亏同时展示。

### P0 明确不支持

- 资金费、强平、逐仓/全仓切换、杠杆 > 1；
- 挂单簿、部分成交、限价单生命周期；
- 实盘/测试网适配器与交易所对账；
- `requires_htf=True` 的策略；
- 同账户同标的多策略并行。

## 服务器运行时数据（L0.3，2026-12-07）

### JobOutcome（`.data/jobs/runs.jsonl`，append-only）

`job / status / started_at / finished_at / detail / error`。

- `job`：`derivatives` 或 `forward`；`status`：`ok` 或 `error`。
- `started_at / finished_at` 为 UTC epoch 秒；`error` 非空时不写 `detail`。
- 一行一次执行，只追加；单任务失败不中断另一任务，也不终止常驻进程。

### Heartbeat（`.data/jobs/heartbeat.json`，原子覆盖写）

`updated_at / pid / last_jobs[] / next_derivatives / next_forward`。

- 每轮任务结束整体重写（临时文件 + replace）；`updated_at` 是健康检查依据。
- `last_jobs[]` 只保留最近一轮的 `job / status / error / detail`。
- 调度器启动先跑一轮，因此容器启动后很快就有心跳。

### Watermark（`.data/sync/watermarks.json`）

`dataset_key -> last_time`，键形如
`derivatives.open_interest.BTCUSDT.1h` / `forward.records`。

- 仅用于 `cpr pull` 下次的默认起点，不触发自动拉取。
- 文件损坏按空处理；只增不删，远端行覆盖同键本地行。

### 查询响应外层（`/api/query/*`）

```
{schema_version, dataset, first_time, last_time, retention_start, rows, next_cursor}
```

- `first_time / last_time` 描述**整个数据集**，不是当前页；`rows` 才是当前页。
- 时间一律 UTC epoch 秒；衍生品 `rows` 列与 parquet 一致（`time` + 指标列）。
- `retention_start`：当前最老可取时间；衍生品同时给 `retention_days=30`。
- `next_cursor=null` 表示已到末尾；cursor 不透明，调用方不得解析。

## 区间收敛候选（L4.5b / L5.2，2026-12-11）

### ConvergenceAnchor / ConvergenceStructure

`ConvergenceAnchor(time, price, kind)`：`time` 为 UTC epoch 秒，`kind` 复用
`PivotKind.HIGH / LOW`。

`ConvergenceStructure`：`level / anchors / upper_slope / lower_slope / apex_time /
width_start / width_end / score / bars_to_apex / known_at`。

- `level`：`warning_4pt`（2 高 + 2 低，仅预警）/ `confirmed_6pt`（3 高 + 3 低）。
- `upper_slope / lower_slope`：**每秒**价格斜率；边界值 = 首锚点价格 + 斜率 × 时间差。
- `apex_time`：两条边界线交点；必须在末锚点之后，否则结构不成立。
- `width_start / width_end`：首末高点与低点的价差；`width_end < width_start` 才算收敛。
- 结构跨度上限 `max_span_bars = 400` 根（含首末锚点）；5m 约 33 小时，
  覆盖 12-11 21:00 → 12-12 22:25 的 305 根示例。
- `bars_to_apex`：决策根到顶点所在根的剩余根数；`<= 0` 只表示顶点已过，**不再**触发过期。
- `known_at`：末锚点 `confirm_index` 所在 bar 的开盘时间（4 点取第 4 点、6 点取
  第 6 点）；结构最早可知时点、候选唯一键与时间排序键。突破扫描只能从这里开始，
  禁止回填到更早的 bar（未来函数）。
- 全部时间字段是绝对时间，**禁止**用窗口下标：扫描窗口每 tick 滑动，下标不可复用。

### ConvergenceEvaluation

`state / structure / direction / upper_price / lower_price`。

- `state`：`forming / approaching / broken_out / invalidated / expired`。
- `direction`：最近一次突破方向（`up / down`）；没有突破时为 `None`。
- `upper_price / lower_price`：判定时刻的两侧边界价，供展示与突破判定。
- `broken_out` 不是终结状态：候选继续跟踪后续折点突破；`invalidated` 是终结
  （结构不再被识别），`expired` 也是终结（同槽位发现更新的结构，旧候选自动过期）。

### 收敛突破等级

- 候选的 `breakout_stage` 是**整个候选**的累计等级：每突破一个尚未突破的折点价格
  （收盘确认）就 +1，方向不限；4 点结构最多 4 级，6 点结构最多 6 级。
- 上涨看 HIGH 锚点、下跌看 LOW 锚点；只使用 `known_at` 之后的已收盘 bar。
- 事件时间取突破 bar 的**开盘时间**，与图表标签一致；同一根越过多个折点时一次性
  升到累计等级。
- 等级只升不降；价格回到结构内也不撤销。只越过斜边轨道、没有越过任何折点价格的，
  保留 `broken_out` 状态但不增加等级。

### ConvergenceDisposition（人工处置）

`none / handled / ignored`。与 `state` **正交**：用户标记已处理/忽略后，结构仍会
独立地 broken_out / expired，两个事实都保留。

### ConvergenceSort（排序方式）

`volume / time`：候选板排序键。`volume` 按 24h 报价成交额降序；`time` 按
`known_at` 确认时间倒序。关注置顶、活跃优先、终结按更新时间倒序在两种模式下不变。

### 候选表 `convergence_candidates`

一行 = **一段结构**（episode），不是一次扫描。主键 `id`；唯一性由
`(market, symbol, interval, known_at)` 保证，并由部分唯一索引
`WHERE known_at > 0` 在数据库层兜底（旧库 `known_at = 0` 行不参与唯一约束）。

| 字段 | 含义 |
| --- | --- |
| `state / level / direction` | 结构状态、完整度、最近一次突破方向 |
| `volume` | 该品种 24h 报价成交额，成交额排序模式的主键；老库由 `ALTER TABLE` 补列，默认 0 |
| `favorite` | 关注标记（0/1）：用户认为值得交易但时机未到；置顶排序，做出处置时自动清零 |
| `anchors` | JSON `[[time, price, kind], ...]`，绝对时间 |
| `upper_slope / lower_slope / apex_time` | 边界线与顶点 |
| `known_at` | 结构可知时点；结构身份唯一键、突破扫描下界与时间排序键 |
| `breakout_stage / breakout_at` | 累计突破等级与最近一次突破的 bar 开盘时间 |
| `expires_at` | 顶点所在 bar 的收盘时刻；仅展示/排序参考，不再触发状态变更 |
| `bars_to_apex` | 最近一次判定时的剩余根数，用于紧急度排序 |
| `archived_at` | 手动清理时间；非空表示已归档，列表与计数排除，但仍参与 `latest` 防复活 |
| `disposition / disposition_at` | 人工处置与时间，默认 `none` |
| `created_at / updated_at` | 首次发现与最近一次更新 |

规则：

1. 同一槽位的同一 `known_at` 原地更新；`known_at` 更晚才另起一行，更早的旧结构忽略。
   同一 `known_at` 的 4 点结构只允许升级为 6 点（写一次 `upgraded`），禁止 6 点降级。
2. `broken_out` 可继续更新突破等级；`invalidated` / `expired` 为终结状态，
   不会被重叠扫描复活。
3. `superseded` 不是独立状态：新结构出现时，同槽位此前所有未终结的旧候选
   （含已处理 / 已忽略 / 已关注 / 已归档）直接写 `expired` 并追加 `expired` 事件，
   人工处置列与关注标记保持不变。
4. 不按顶点或时间自动过期清扫；`bars_to_apex <= 0` 只影响展示，自动过期只由
   同槽位新结构触发。
5. 面板排序：**关注置顶 → 活跃优先 → 排序键 → 距顶点升序（终结按更新时间倒序）**。
   排序键由 `ConvergenceSort` 选择：`volume`（默认，成交额降序）或 `time`（`known_at`
   确认时间倒序）；人工处置与突破等级只作为徽章展示，不参与排序。成交额来自扫描时的
   宇宙快照，随每根 bar 的 upsert 刷新。
6. 关注与处置的关系：关注由用户独立设置；一旦写入 `handled` / `ignored`，关注在同一事务里清零，
   撤销处置不会恢复关注。扫描器的 `_update_active` 不触碰 `favorite`，结构演化不会丢标记。
7. 手动清理只归档 `disposition = handled / ignored` 的候选；事件表不删除，SSE 游标保持单调。

### 设置表 `convergence_settings`

单行表（`id = 1`），与候选库同文件，供 API 写入、扫描进程每轮读取：

| 字段 | 含义 |
| --- | --- |
| `universe_size` | 按 24h 成交额取前 N 个 USDT 永续；默认 100，范围 1–1000 |
| `intervals` | JSON 周期数组；必须是 `SUPPORTED_INTERVALS` 的非空子集，按周期从大到小排序 |
| `updated_at` | 最近一次保存时间 |

### 事件表 `convergence_events`

`id / candidate_id / event / at / stage`，append-only。

- `event`：`created / upgraded / approached / broken_out / invalidated / expired /
  handled / ignored / breakout`。
- `breakout` 的 `stage` 为累计等级；`at` 为突破 bar 的开盘时间。其余事件的 `stage` 为 NULL。
- `upgraded` 只在 `warning_4pt → confirmed_6pt` 时写一次。
- `expired` 在同槽位发现更新的结构时写入，每个被取代的旧候选各一条。
- 事件 id 单调递增，可直接作为 SSE `Last-Event-ID` 与增量拉取游标。

### 监控 API 契约（`/api/convergence/*`）

| 接口 | 用途 |
| --- | --- |
| `GET /candidates` | 候选板；`active_only`、`state[]`、`level[]`、`limit` |
| `GET /events?since=` | 增量事件；返回 `events[]` 与 `last_id` |
| `POST /candidates/{id}/disposition` | 人工处置；`action ∈ handled / ignored / none` |
| `PUT /candidates/{id}/favorite` | 关注/取消关注 |
| `GET/PUT /settings` | 读取/保存标的池数量与周期 |
| `POST /cleanup` | 归档已处理/已忽略的候选；返回归档数量 |
| `GET /status` | 监控中/已突破/总数、最后事件 id、扫描心跳 |
| `GET /stream?since=` | SSE；`id / event / data`，断线用 `Last-Event-ID` 续传 |

- `active_only=true` 返回 `forming / approaching / broken_out`（监控中），不含
  `invalidated / expired` 与已归档行。
- 事件携带候选快照，前端收到即可渲染，不再二次请求。
- 边界价按请求时刻用「首锚点 + 每秒斜率」重算，不落库；落库的只有锚点。
- SSE 是 0.5s 轮询 SQLite 的轻量实现，不是跨进程推送；扫描进程与 API 通过
  WAL 共享同一个库，任一方重启都不丢事件。
- `disposition` 只写用户列，`state` 只写系统列；两者互不覆盖。

### 收敛回放事件（evaluation/convergence_replay.py，2026-12-25）

- `BreakoutEvent(bar, time, direction, close, upper, lower, level, source)`：候选首次进入
  `broken_out` 的事件；`source == "boundary"` 为主口径（收盘越界），`"anchor_fallback"` 是
  折点突破等级反向置位的兜底路径；`width = upper - lower` = 突破当根区间高度。
- `StageEvent(stage, direction, bar, time, price, level_price)`：一次折点锚点突破（`level_price` 为被越过的锚点价）。
- `ReplayEpisode(symbol, interval, known_at, created_bar, created_time, structure, level_initial,
  level, upgraded_bar, upgraded_time, state, breakout, stage, stage_events, terminal_bar,
  terminal_time, last_bar)`：一段候选的不可变终态快照；`state` 为数据末尾状态（`broken_out`
  仍属跟踪中）；`terminal_*` 仅在 `expired` / `invalidated` 时有值。

### 收敛突破样本口径（evaluation/convergence_breakout.py，2026-12-25）

- `group`：`4pt`（突破时仍是 4 点，含之后才升级）、`6pt`（首发即 6 点）、`4to6`（4 点确认后
  升级到 6 点、升级后突破）。
- `WindowOutcome(bars, ret_pct, signed_ret_pct, unit_multiple, hit)`：`signed_*` 带突破方向符号；
  突破组 `unit_multiple` = 带符号涨跌 / 区间高度，对照组 = 涨跌 / ATR（`hit` 为上涨）。
- `BreakoutSample`：突破样本 + 20 根视界事件（`mfe_pct / mae_pct / mfe_width / mae_width`、
  `reach_1x / bars_to_1x`、`false_breakout / bars_to_false`、`reverse_break`、
  `stage_at_breakout / stage_at_horizon / stage_gain_at_horizon`）。
- `ControlSample`：未突破即终结样本，以 `terminal_bar` 当根收盘为基准、无方向。
- `FrameAnalysis`：单个 `(symbol, interval)` 的样本集合 + `BaselineSummary`（全体 bar 无方向前瞻）。

### 收敛反向突破样本口径（evaluation/convergence_reverse_break.py，2026-12-27）

- 触发：`ReplayEpisode.stage_events[0]`（`stage 1` 首次折点突破；`trigger_bar = event.bar`，
  `trigger_level = event.level_price`，`trigger_close = close[trigger_bar]`）；无 `stage_events` 的
  episode 不产生样本。
- 反向目标 `target_price`：向上触发 = 结构 LOW 锚点价的最大值（最近内部低点）；向下触发 =
  结构 HIGH 锚点价的最小值（最近内部高点）。
- 反向腿：Zigzag 折点序列中，腿首根（前一折点 `confirm_index`）`>= trigger_bar` 的第一根反向腿
  及其同向隔一根的第二根（向上触发数 `LOW` 折点收尾的下降腿，向下触发数 `HIGH` 折点收尾的上升腿）；
  需 `confirmed` 且 `confirm_index` 非空。
- `ReverseOutcome`：`success`（两根反向腿任一腿的 `[leg_start, leg_end]` 内收盘价严格越过
  `target_price`），`failed`（两腿走完未越过），`censored`（数据末不足两根已确认反向腿）。
- `ReverseBreakSample(symbol, interval, group, direction, trigger_bar, trigger_time, trigger_close,
  trigger_level, target_price, outcome, hit_leg, hit_bar, bars_to_hit, first_leg_start_bar,
  window_end_bar)`：`hit_leg` 1/2，`bars_to_hit = hit_bar - trigger_bar`，`window_end_bar` =
  第二根反向腿确认前一根；删失时 `hit_*` / `bars_to_hit` / `window_end_bar` 为 None。
- 去重（`samples_from_episodes` 返回 `(样本, 重复剔除数)`）：按 `trigger_bar` 排序，同方向、
  `trigger_level` 近似相等（`math.isclose` 1e-9）且 `trigger_bar <= 已采纳样本 window_end_bar`
  （删失样本取数据末根）的触发视为重复记录剔除。
- `group`：`6pt`（`level_initial == confirmed_6pt`）、`4to6`（最终 `level == confirmed_6pt`）、
  其余 `4pt`。
- `ReverseFrameAnalysis(symbol, interval, bars, first_time, last_time, episodes, triggers, samples,
  skipped_duplicate)`：`triggers` = 有 `stage_events` 的 episode 数。

### 收敛顺势三笔结构样本口径（evaluation/convergence_follow_structure.py，2026-12-27）

- 触发同反向突破统计：`ReplayEpisode.stage_events[0]`（`stage 1`）；无 `stage_events` 不产样本。
- 突破腿定位：腿 k 覆盖 `[pivots[k-1].confirm_index, pivots[k].confirm_index - 1]`（与
  `ZigzagSegment` 段区间一致；未闭合末腿延伸到数据末），包含 `trigger_bar` 的腿即突破腿；
  触发根早于第一段起点或无腿可落 → `censored`。
- 三笔窗口 = `pivots[k-1 : k+3]`（突破腿 + 后两笔，4 个折点）；第 3 笔终点折点
  `confirm_index` 即 `confirm_bar`，`window_end_bar = confirm_bar - 1`，
  `bars_to_confirm = confirm_bar - trigger_bar`；缺 confirm → `censored`。
- 分类：复用 `structure_stats.classify_window` → `WindowShape.RISING / FALLING /
  CONVERGING / EXPANDING`，持平 / 不交替返回 `None`（无结构）。
- `FollowOutcome`：`success`（向上触发且 `shape == rising`，或向下触发且 `shape == falling`）、
  `failed`（其余已判定情形）、`censored`（数据末不足三笔）。
- `FollowSample(symbol, interval, group, direction, trigger_bar, trigger_time, trigger_close,
  trigger_level, outcome, shape, breakout_leg_start_bar, window_end_bar, confirm_bar,
  bars_to_confirm)`；`FollowFrameAnalysis` 字段同 `ReverseFrameAnalysis`。
- 去重规则、group 口径与反向突破统计完全一致（同方向、同 `trigger_level`、`trigger_bar <=
  已采纳样本 window_end_bar` 或数据末根）。

### 收敛候选交易模式样本口径（evaluation/convergence_setups.py，2026-12-28）

- 8 个候选臂（`SetupArm`，4 对同入场根反向对照）：
  `stage_break/stage_fade`（触发根 = `FollowSample.trigger_bar` 收盘，沿 / 反突破方向）、
  `follow_confirm/follow_fade`（`FollowOutcome.SUCCESS` 且 `confirm_bar` 非空的确认根收盘）、
  `reverse_confirm/reverse_cont`（`ReverseOutcome.SUCCESS` 且 `hit_bar` 非空，沿反转 / 原方向）、
  `boundary_break/boundary_fade`（`BreakoutSample.breakout_bar` 收盘，沿 / 反突破方向）。
- `simulate_barrier`：入场根收盘入场、止损 = 入场价 ∓ 1×ATR(8)、目标 = 入场价 ± rr×ATR(8)，
  从入场根后一根起逐根扫描，同根先止损，最长 72 根，到期按收盘价出场；
  `r_gross = direction × (exit − entry) / atr`，`r_net = r_gross − entry × (2fee + 2slip) / atr`。
  入场根之后没有 K 线、ATR 非有限或 ≤ 0 → 不可交易，`simulate_barrier` 返回 None、`build_trades`
  按信号计入 `skipped`。
- `SetupTrade(symbol, interval, group, arm, breakout_direction, direction, rr, entry_bar,
  entry_time, entry, atr, exit_reason, bars_held, r_gross, r_net)`：`exit_reason ∈ target / stop /
  timeout`，`direction = +1 / -1`，`rr ∈ {2.0, 3.0}`（`DEFAULT_RR`）。
- `SetupFrameAnalysis(symbol, interval, bars, first_time, last_time, episodes, follow_triggers,
  follow_success, reverse_success, trades, skipped)`：`follow_triggers/success` 取顺势三笔样本集，
  `reverse_success` 取反向突破样本集。
- 报告 `SetupRow(arm, rr, n, hits, hit_rate, stops, timeouts, mean_r_net, ci_low, ci_high,
  mean_bars)`、`DirectionRow(arm, rr, breakout_direction, n, hit_rate, mean_r_net, ci_low, ci_high)`；
  CI 用 `research.stats.block_bootstrap_ci`（30 天块，2000 次，seed=0）。空白组合输出 n=0 行、
  指标为 None；分方向表不为 0 样本组合出行。

## SocialPost（发帖队列，落盘目录）

路径：`.data/social/outbox/<post_id>/request.json + card.png`。一条请求一个目录，
图片可选；不进入 SQLite，也不与 K 线/收敛库耦合。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | `str` | `<UTC 秒:010d>-<8位hex>`；同时用于目录名 |
| `created_at` | `int` | UTC epoch 秒 |
| `symbol` | `str` | 官方交易对，如 `SOLUSDT` |
| `market` | `spot / usdm` | 币本位拒绝 |
| `interval` | `str` | 必须属于 `SUPPORTED_INTERVALS` |
| `base_asset` | `str` | 用于 `$SYMBOL`，从 symbol 推断 |
| `title` | `str` | <= 120 字符 |
| `content` | `str` | <= 5000 字符，已由用户在应用内确认 |
| `template` | `structure / convergence / review / custom` | 草稿来源 |
| `image_file` | `card.png / null` | 图片固定文件名 |
| `status` | `pending / sent / failed` | 状态机 |
| `post_url` | `str / null` | 发送成功后的帖子链接 |
| `error` | `str / null` | 发送失败原因 |
| `updated_at` | `int / null` | 状态回写时间 |

- 状态机：`pending -> sent | failed`；`failed -> sent` 允许人工重试；`sent` 幂等，
  不允许被新的链接或失败原因覆盖。
- 写入使用临时目录 + rename；读取只信任含 `request.json` 的完整目录。
- 图片必须是 PNG 且 <= 8MB；前端传入 base64，后端解码后落盘。
- 队列只负责落盘与状态流转；真正发送由 Agent 用 `binance-square-post` skill 完成。

## L7 游戏竞技场（Arena，2026-12-18）

独立游戏库 `.data/arena/arena.db`，与 `trading.db`、研究证据完全隔离；时间统一 UTC epoch 秒。

| 对象 | 核心字段 |
| --- | --- |
| `Season` | `id / name / day / started_at / tick_seconds` |
| `Agent` | `id / name / initials / color / model / persona / tagline / status / initial_balance / balance / equity / streak / created_at` |
| `PeriodStat` | `agent_id / period / pnl / pnl_pct / max_drawdown_pct / win_rate / profit_factor / trades_count / previous_rank` |
| `EquityPoint` | `ts / equity`（另有 BTC 基准曲线 `arena_benchmark_points`） |
| `Position` | `id / agent_id / symbol / side / leverage / quantity / entry_price / mark_price / liquidation_price / unrealized_pnl / opened_at` |
| `Order` | `id / agent_id / symbol / side / position_side / order_type / price / quantity / status / reduce_only / created_at / filled_at` |
| `Trade` | `id / agent_id / symbol / side / leverage / quantity / entry_price / exit_price / pnl / pnl_pct / opened_at / closed_at / exit_reason` |
| `Decision` | `id / agent_id / ts / action / symbol / summary / reason / snapshot_hash / tool_calls / no_trade_reason` |
| `Review` | `id / agent_id / ts / period / title / content / tags / result_pct` |
| `WorkState` | `agent_id / job / started_at / ends_at / wage_per_hour` |
| `Event` | `id / ts / kind / agent_id / symbol / message`（查询联表带出选手名与代表色） |

- 枚举：`AgentStatus`（`trading/holding/reviewing/working/bankrupt`）、`WorkJob`（`brick/delivery/mining/coding`）、
  `EventKind`、`LeaderboardPeriod`（`day/week/season`）、`DecisionAction`、`ArenaOrderStatus`、`ArenaExitReason`；
  买卖/持仓方向与订单类型复用 `trading/enums.py`。
- 排名：`period` 内按 `pnl_pct` 降序，并列按 `equity` 降序、`id` 升序；`rank_change = previous_rank - rank`。
- 打工进度：`elapsed = clamp(now - started_at, 0, ends_at - started_at)`，按小时结算工资；
  详情与卡片均按查询时刻动态计算，不落库。
- 持仓派生：`notional = entry_price * quantity`，`margin = notional / leverage`，
  `unrealized_pct = unrealized_pnl / margin * 100`，`liquidation_distance_pct = |mark - liq| / mark * 100`。
- 首页高光：`best/worst` 取 `day` 收益极值，`drawdown` 取 `season` 最大回撤，`comeback` 取最近 `work_end` 事件。
- P0 演示数据只写游戏库，不进入研究结论；后续 tick 引擎写入同一套表，API 契约不变。
- P1 新增 `ArenaState`（`data_mode/world_time/last_bar_time/benchmark_start/updated_at`）、`MarketBar`、
  `AgentConfig`、`WorkRequest`；`Position` 增加 `entry_fee/stop_loss/take_profit`，`Order` 增加
  `filled_price/fee/slippage_cost/stop_loss/take_profit/reason`，`Trade` 增加 `fee`，`WorkState` 增加 `last_paid_at`。
- P2 新增配置注册表对象 `ProviderConfig`（`id/name/base_url/api_key_env/enabled/temperature/timeout_seconds/updated_at`）与
  `LLMModel`（`provider_id/id/model_name/display_name/enabled/temperature/sort_order/updated_at`）；`AgentConfig` 改为引用
  `provider`（提供商 id）与 `model`（提供商下模型 id），增加 `temperature` 覆盖与 `max_steps`，移除旧 `base_url/api_key_env`
  字段（旧库列保留但不再读取）；API Key 只从环境变量读取，不落库。对应表 `arena_providers`、`arena_models`、
  `arena_settings(key, value_json, updated_at)`；引擎配置存 `arena_settings.key='engine'`。
- live 引擎口径：1m 已收盘 tick；市价单下一 tick 开盘 ±0.02% 滑点 + taker 0.05%；限价单 high/low 触达按 maker 0.02%；
  逐仓、杠杆 1–5x、维持保证金率 0.5%；同根止损优先于止盈；强平/破产/资金费/打工结算见 `.memory/58-game-arena.md`。

## 横截面周频研究对象（XS，2026-12-28）

契约 `.memory/86-cross-section-domain.md`；实现 `evaluation/xs_weekly_report.py`。
全部为内存派生对象，不落库；报告 JSON 落 `.data/trade-review/XS_WEEKLY_MOMENTUM.json`。

- `WeeklyXsSpec`：冻结的调仓规则（`every_bars=42`、`lookback=42`、`hold=42`、`min_per_side=5`、
  `quantile=0.10`、`cost_per_leg=0.0014`、`block_days=30`、`split_ts=1704067200`、
  `n_boot=2000`、`seed=7`、`control_draws=20`）；`fingerprint()` 用 `spec_hash_of` 取
  16 位哈希（`xs-weekly-momentum-v1` → `681810cfd7a73af9`）。
- `PeriodResult`（期级）：`time / segment(train|holdout) / n_eligible / long_n / short_n /
  long_return / short_return / gross / net / control_net / excess`。
- `YearResult`：`year / periods / mean_gross / mean_net / mean_excess / mean_long / mean_short`。
- `SegmentStats`：`n / mean_gross / mean_net / ci_low / ci_high / mean_control / mean_excess /
  t_stat / win_rate / mean_long / mean_short / avg_eligible / p_value`。
- `Verdict`：`state ∈ {SURVIVES, KILLED, INSUFFICIENT}` + `reason`。
- `FundingRates`：`symbol / times / rates`（秒级时间戳，正数=多头付费）；`FundingDiagnostic`：
  覆盖子集的 `n_symbols / n_periods / mean_gross / mean_funding / mean_net_cost /
  mean_net_funding / ci_low / ci_high`，只描述。
- `WeeklyXsReport`：`spec / data_start / data_end / n_periods / all / train / holdout / yearly /
  periods / verdict / funding / generated_at`；`data_start/data_end` 是面板首末根时间（ISO UTC）。

## 永续 BOS 独立品种复核对象（2026-12-28）

预注册 `.memory/88-preregistration-perp-bos-independent-symbols.md`；实现
`evaluation/perp_bos_indep_report.py`。全部为内存派生对象，不落库；报告 JSON 落
`.data/trade-review/PERP_BOS_INDEP.json`。

- `IndepSpec`（frozen）：`symbols`（19 个非原 8 品种）、`interval="4h"`、`start=1698796800`、
  `end=1793491199`、`split_ts=1746057600`、`zigzag_period=8`、`atr_multiple=1.0`、
  `stop_atr=1.0`、`target_atr=2.0`、`horizon_bars=60`、`cost_round_trip=0.0014`、
  `min_funding_coverage=0.99`、`min_n=200`、`min_symbol_n=10`、`breadth=10`、`drop_top=5`、
  `n_boot=2000`、`seed=20261220`；`spec_payload` / `fingerprint()`（`a4c075dc607d19e8`）。
  `horizon_bars`/`cost_round_trip`/`min_funding_coverage` 为冻结常量，改动抛 ValueError。
- `SideStats`：`direction / n / net / gross / fee / funding / low / high / p_value /
  drop_top_net / median / win_rate / mean_bars / mean_funding_pct`；空样本全 0、p=0.5。
- `SideVerdict`：`state ∈ IndepState {SURVIVES, FAILS, INCONCLUSIVE}` + `note`；
  `tier_for_state` 映射 C / REJECTED / INSUFFICIENT。
- `SampleSet`：`samples / candidates / symbols_used / symbols_missing`（`load_samples` 产物；
  缺缓存或窗口内不足 500 根的品种进 `symbols_missing`）。
- `Criterion`（复用 `msf_break_report`）：空头 6 条 `n>=200` / `net>0` / `CI low>0` /
  `both halves>0` / `breadth>=10` / `drop top5>0`，多头镜像只作对照。
- `IndepReport`：`spec / symbols_used / symbols_missing / short / long / short_checks /
  long_checks / short_verdict / long_verdict / symbol_rows / half_rows / year_rows /
  funding_coverage / n_candidates / data_start / data_end / generated_at`；
  `symbol_rows/half_rows/year_rows` 为 `DirectionRow`。

## 基率池对象（Phase 0 描述性统计，2026-12-29）

契约 `.memory/89-base-rate-pool.md`（`base-rate-v4`）；实现 `research/base_rates.py`，
适配/汇总 `evaluation/base_rate_report.py`。全部为内存派生对象，不落库；报告 JSON 落
`.data/trade-review/BASE_RATES.json`。池只描述历史频率，不含策略参数，不写 `evidence/`、
不入 `trials.jsonl`、不做 Tier 判定。

- `BaseRateSpec`：`version="base-rate-v4"`、`min_samples=30`；建池后冻结。
- `BaseRateFamily`（StrEnum）：`structure_containment` / `convergence_follow` /
  `convergence_reverse_break` / `convergence_breakout` / `volume_breakout` /
  `structure_atlas` / `squeeze_expansion`；新族只能加进枚举。
  （v4，2026-12-30）`squeeze_expansion` 只收挤压扫描报告中 `family == "squeeze_expansion"`
  的可测格（挤压释放 / 持续 ≥ 8 根 × 未来 3/5/10 根，结果 `ATR14上升`）；方向类 4 族
  （`squeeze_release_direction` / `squeeze_quadrant` / `squeeze_flip` / `squeeze_zero_cross`）
  留在描述层、不入池。
- `BaseRateStatus`（StrEnum）：`ok`（`n >= min_samples`）/ `insufficient`（只报计数）。
- `BaseRateCell`：`family / market / interval / condition（情况定义）/ outcome（结果定义）/
  window（测量窗，非持有期）/ n / successes / baseline_n / baseline_rate / breadth（可选，
  品种广度 [0,1]）/ leave_one_out_lift（可选，稀疏事件族留一品种 lift 下限）/ discovery_lift /
  holdout_lift（可选，分段 lift）/ source`；可选诊断字段不进
  `cell_id`、不参与概率计算。派生 `cell_id`（sha256(family/market/interval/condition/outcome/window)[:16]，
  不含计数与来源）、`rate`（`successes/n`，`n=0` 为 None）、`wilson`（95% Wilson）、`lift`
  （`rate - baseline_rate`）、`lift_ci()`（lift 的 Wald 95% 区间，无基线为 None）、
  `status(min_samples)`、`probability(spec)`（不足门槛为 None）。
  不变式：`n >= 0`、`0 <= successes <= n`、`baseline_n` 与 `baseline_rate` 同给或同缺、
  `baseline_rate ∈ [0, 1]`、`breadth ∈ [0, 1]`、`leave_one_out_lift ∈ [-1, 1]`、`lift ∈ [-1, 1]`、
  五个定义字段非空。
- `STRATEGY_FIELDS` / `assert_no_strategy_fields`：拒绝止损、目标、持有期、成本、仓位、
  入场/出场价等策略字段（`StrategyFieldError`）；`cell_to_dict/from_dict`（v1 字典缺诊断字段
  时视为 None）、`pool_to_dict/from_dict` 逐层校验。
- `BaseRatePool`：`spec + cells`；`cell_id` 不得重复；`sorted_cells()` 稳定排序；
  `pool_to_dict` 写 `version / min_samples / generated_at / cells`，每格附派生
  `status / rate / ci_low / ci_high / lift / lift_ci_low / lift_ci_high`（`insufficient` 时派生值为 null）。
- `BaseRateCandidate` / `rank_candidates`：候选 = n 达门槛、有基线且 `lift_ci_low > 0`；
  广度已知须 ≥ 0.5，广度不可测（None）时有 `leave_one_out_lift` 则须 > 0（稀疏事件族替代核验），
  两者都缺记入 `unchecked`；分段 lift 已知须同为正，缺失写入 `unchecked`；排序 `lift_ci_low` 降序 →
  `n` 降序 → `cell_id` 升序。候选只是「值得写预注册」的雷达项，不是信号。
- 报告 `BASE_RATES.md`：口径 → 候选表（前 50；JSON 顶层 `candidates` 为全量）→ 按 family
  分组，列：市场 / 周期 / 情况 / 测量窗 / 结果 / n / 成功 / 概率 / 95% CI / 基线 / lift / 状态
  （大家族 >120 格仅列 lift 下限最高的前 30 格）。
- 核验 sidecar（`evaluation/base_rate_checks.py`）：`FrameTally / WindowTally`（一个
  (symbol, interval) 全 bar 前瞻方向计数，按 UTC 年切分）、`CheckCell(interval, group,
  direction, bars, n, hit_rate, baseline_n, baseline_rate, lift, breadth, leave_one_out_lift,
  positive_symbols, eligible_symbols, symbols, discovery_lift, discovery_n, holdout_lift,
  holdout_n)`。
  `breadth = 正品种数 / 格内品种数`；`eligible_symbols == 0` 时 `breadth = None`（不可测，
  不是 0）。`CheckDiagnostics(n, hit_rate, breadth, leave_one_out_lift, discovery_lift,
  holdout_lift)` 是
  `load_checks` 读进 `base_rate_report` 的回填视图，`n / hit_rate` 必须与池格一致才生效。
- 预注册对象（`research/base_rate_gate.py`）：`Preregistration(hypothesis_id, cell,
  frozen_at, min_forward_n, min_breadth, min_lift_ci_low, invalidated_at=None,
  invalidation_reason=None, superseded_by=None)`；`cell` 是冻结时的 `BaseRateCell`
  快照；`spec` = protocol + hypothesis_id + 六元组 + frozen_at + 三个判据字段，
  `spec_hash = sha256(spec)[:16]`（`research.evidence.spec_hash_of`）；`cell_id` 仍是 definition
  指纹。**作废生命周期字段不进入 `spec`，作废不改 `spec_hash`**；`is_active` 仅在
  `invalidated_at is None` 时为真。registry `.data/trade-review/BASE_RATES_PREREGS.json`
  = `{version: "base-rate-prereg-v1", generated_at, preregistrations: [record...]}`；
  作废记录保留在列表原位并附加 `invalidated_at` / `invalidation_reason` / 可选
  `superseded_by`，旧缺字段记录默认视为 active；`load_registry` 校验版本与每条
  `spec_hash` 可重算一致。`invalidate_preregistration` 只把单条记录从 active 改为 void，
  `declare_preregistration` 拒绝已使用的 `hypothesis_id`（作废也不得复用）和仍有 active
  记录的同一 `cell_id`，但允许旧记录全部作废后以**新 hypothesis_id** 重新声明同一
  definition。`base_rate_forward` 遇到 void 记录直接退出 1，`build_evidence_record`
  也拒绝为 void 预注册生成 evidence。
  错误层级：`GateError` → `CandidateRequiredError`（非候选）/ `UncheckedCandidateError`
  （候选仍有未核验项）/ `DuplicatePreregistrationError`（同 active `cell_id` 或
  `hypothesis_id` 已使用）。
- 前向对象（`research/base_rate_forward.py`）：`FrozenPattern(anchor_kind, leg_count, pattern,
  horizon)`（结构图谱冻结格文本解析）与 `FrozenSqueeze(long_min_bars, window_bars)`
  （挤压释放冻结格文本解析，`long_min_bars=None` 表示任意持续）；样本为
  `ForwardSample(symbol, confirm_time, anchor_index, confirm_index, entry_close, atr, end_time,
  end_price, net_atr, up)` 或 `SqueezeForwardSample(symbol, confirm_time, squeeze_start_index,
  confirm_index, entry_close, atr, end_time, end_atr, atr_change, up)`（前者一条结构图谱前向
  已结算非重叠样本，后者一条挤压释放前向样本，`up = end_atr > atr`；挤压样本的
  `confirm_time` / `end_time` 均为对应 bar 的收盘时刻）；`SymbolScan(symbol,
  samples, group_observed, group_up, skipped_overlap, bars, data_end)`（前向对照基线计数：
  结构图谱 = 同 group 全部 patterns 的 `frozen_at` 后已结算窗口；挤压释放 = 同品种冻结后
  所有有效 bar 的无条件 ATR14 上升计数，且 bar 收盘时刻 `> frozen_at`）；`SymbolRow(symbol, n, up, up_rate, baseline_n,
  baseline_rate, positive)` 与 `ForwardVerdict(status, n, up, up_rate, lift, lift_ci_low,
  lift_ci_high, baseline_rate_forward, baseline_n_forward, positive_symbols, eligible_symbols,
  breadth, symbol_rows)`；`ForwardStatus = pending / passed / killed`。

## 挤压动量基率扫描对象（squeeze-momentum-scan-v1，2026-12-30）

探索计划 `.memory/91-squeeze-momentum-exploration-plan.md`；实现
`evaluation/squeeze_momentum_report.py`。全部为只读派生对象（不落库、不入池、不写
evidence/trials）；报告 JSON 落 `.data/trade-review/SQUEEZE_MOMENTUM_{market}_{interval}[_tag].json`。

- `ScanSpec`：`version="squeeze-momentum-scan-v1"`、`bb_length=20`、`bb_multiple=1.5`、
  `kc_length=20`、`kc_multiple=1.5`、`use_true_range=True`、`atr_period=14`、
  `windows=(3,5,10)`、`long_squeeze_bars=8`、`min_samples=30`、`min_breadth_n=10`、
  `discovery_year=2025`、`holdout_year=2026`；`fingerprint()` = 参数 JSON 的 sha256[:16]。
- `MomentumQuadrant`（IntEnum）：`INVALID=-1` / `UP_RISE=0`（亮绿）/ `UP_FALL=1`（深绿）/
  `DOWN_FALL=2`（红）/ `DOWN_RECOVER=3`（暗红）；首根有效 `prev=0`。
- `SqueezeRun(start, end, released)`：连续 `state==ON` 段；`duration = end-start+1`；
  `released` = 紧随首根为 `OFF`。`ReleaseEvent(index, duration)`：`index = run.end+1`。
- `SymbolFacts(symbol, time, close, atr, momentum, state, quadrant)`：逐 bar 因果事实数组；
  `momentum` 首个有限下标 = 38（2×kc_length−2），`atr` 前 14 根 NaN。扫描与前向统计都剔除
  最后一根未收盘 K 线（右边界 `settled_end = n - 1`），状态画像 `runs` 只统计动量有效区间
   相关段。
- `SymbolCellTally(n, successes, by_year)`：一个品种在一个格/基线键上的计数与按 UTC 年拆分
  （`year -> (n, successes)`）；`SymbolTallyResult(symbol, bar_count, momentum_start,
  momentum_bars, first_time, last_time, state_counts, runs, cells, baselines)`。
- `ScanFamily`（StrEnum）：`squeeze_expansion` / `squeeze_release_direction` /
  `squeeze_quadrant` / `squeeze_flip` / `squeeze_zero_cross`；`BaselineKind`：`up` / `down` /
  `atr_up`；`CellSpec(family, condition, outcome, window_bars, baseline: BaselineKey)`；
  `window_label = "未来{k}根"`。
- `StateSummary`：`valid_bars / on_bars / none_bars / off_bars / squeeze_runs / released_runs /
  long_release_events / mean_duration / median_duration / p90_duration / max_duration`。
- `RateCell(family, condition, outcome, window_bars, n, successes, rate, wilson_low,
  wilson_high, baseline_n, baseline_successes, baseline_rate, lift, lift_ci_low, lift_ci_high,
  status, breadth, positive_symbols, eligible_symbols, discovery_lift, holdout_lift, symbols)`；
  `CellStatus = OK / INSUFFICIENT`（`n < min_samples` 时 rate/wilson/lift/CI/breadth/分段全部 None，
  只留计数）；广度 = 命中率高于自身基线的可测品种（`n_sym >= min_breadth_n` 且 `baseline_n_sym>0`）
  占比；雷达判据 = OK + `lift_ci_low>0` + `breadth>=0.5` + `discovery_lift>0` + `holdout_lift>0`。
- `ScanResult(market, interval, spec, symbols: tuple[SymbolSummary], state, cells, radar,
  insufficient_cells)`；`SymbolSummary(symbol, bars, momentum_bars, first_time, last_time)`。
