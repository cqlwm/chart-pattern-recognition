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

不变式：

1. `index` 严格递增。
2. `kind` 严格交替，相邻折点构成一涨一跌的腿。
3. 最后一个折点必然 `confirmed=False`；只有它可能变化。
4. `confirmed=True` 的折点一经产出不再改变（无重绘）。

## 已确定的语义决策

| 决策 | 结论 | 理由 |
| --- | --- | --- |
| 折点价格 | 极值 K 线的 `low` / `high` | 真实结构极值，与 AlphaTrend 硬止损口径一致 |
| 折点位置 | 极值 K 线，而非突破根 | 突破根只代表方向确认，不代表价格极值 |
| 末段 | 输出临时折点并标记 `confirmed=False` | 实时可用，同时让下游能区分是否可能重绘 |
| 退化腿 | 原样保留，不强制 `high > low` 单调 | 忠实 AlphaTrend 段结构；暂未观察到该情况，出现再处理 |
| 极值并列 | 取最早一根 | 确定性优先，减少末段重绘 |
| `trend == 0` | 忽略，不产生折点 | warmup 无方向，不构成趋势段 |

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

形态识别应只消费 `confirmed=True` 的折点，避免最后一腿重绘导致的信号抖动；
实时展示可使用全部折点。
