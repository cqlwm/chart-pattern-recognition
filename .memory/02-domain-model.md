# 领域模型

## OHLCVBar

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| high | float | 是 | 最高价 |
| low | float | 是 | 最低价 |
| close | float | 是 | 收盘价 |
| volume | float | 是 | 成交量（AlphaTrend 的 MFI 需要） |
| datetime | Timestamp / str | 否 | 仅用于高周期对齐与折点时间戳 |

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
2. `kind` 严格交替，相邻折点构成一涨一跌的腿。
3. 最后一个折点必然 `confirmed=False`；只有它可能变化。
4. `confirmed=True` 的折点一经产出不再改变（无重绘）。
5. `confirmed=False` 当且仅当 `confirm_index is None`；已确认时 `index < confirm_index`。

> `confirm_index` 是**时点正确性**的唯一来源。任何历史类比（L4b）必须以它而非 `index`
> 作为"当时能知道什么"的锚，否则 kNN 的历史分布本身就偷看未来。

## Leg（L3.5，派生对象，不落库）

一条腿 = 两个已确认折点之间的量化线段。**腿是形态识别与相似性匹配的真正原子单位**，
`ZigzagPivot` 只描述"在哪里转折"，不描述"这一折有多重"。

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

## API 传输对象

| DTO | 字段 | 说明 |
| --- | --- | --- |
| Bar | time, open, high, low, close, volume | time 为 UTC 秒 |
| AlphaPoint | time, value | AlphaTrend 的 `alpha_value`，已剔除 NaN |
| Pivot | time, value, kind, confirmed | kind 为 `"high"` / `"low"` |
| ChartResponse | symbol, interval, bars, alpha_trend, pivots | 前端一次请求拿全量 |

- `pivots` 与 `AlphaPoint` 的 `time` 都由折点 `index` 映射到对应 K 线的 `time`，
  不使用 DataFrame 标签，避免索引类型差异。
- zigzag 折线由前端用 `pivots` 直接连线，服务端不重复输出折线列。

## 下游消费约定

L4 一律消费 `StructureWindow`，不直接读折点：

- **L4a 规则形态**读 `legs` 与 `symbols`（可解释、可单测，不需要历史库）。
- **L4b 相似性引擎**读 `features`，并以 `as_of_index` 做时点对齐与近邻去重；
  `symbols` 只做过滤，**不得作为匹配主键**（它是 `legs` 的确定性函数，不携带额外信息）。
- 实时展示可使用全部折点，但任何产出信号或概率的路径只允许走 `confirmed=True` 的链路。
