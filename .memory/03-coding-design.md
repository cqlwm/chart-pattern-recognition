# 编码设计

## 核心原则

1. **纯函数核心与框架解耦**：`build_zigzag` 只接收 `high / low / trend / is_breakout` 四个序列，
   不 import 指标计算模块。边界用例可以直接手工构造数组，不需要跑 TA-Lib。
2. **包装器只做拼装**：`zigzag_indicator` 负责调用 `alpha_trend_indicator`、取列、写折线列，
   不重复实现任何指标逻辑，保证唯一事实来源。
3. **不修改入参**：`alpha_trend_indicator` 已在入参副本上写列；zigzag 继续在该副本上追加，
   调用方原始 DataFrame 保持不变。
4. **类型安全**：折点用 `@dataclass(frozen=True, slots=True)`；方向用 `IntEnum` 而非魔法数字；
   所有公共函数带完整类型注解，通过 `pyright` strict。
5. **常量集中**：列名常量定义在各模块顶部，禁止在函数体内散落字符串字面量。

## 模块结构

```
chart_pattern_recognition/
  alpha_trend_indicator_v2.py   # L1 指标 + L2 信号
  zigzag.py                     # L3 结构
  legs.py                       # L3.5 腿：过滤 + 归一化
  structure.py                  # L3.6 编码：特征向量 + 符号串
  server/
    binance.py                  # 行情客户端 + 纯解析函数
    schemas.py                  # API DTO
    app.py                      # FastAPI 应用
tests/
  test_zigzag.py                # 纯函数核心 + 包装器
  test_legs.py                  # 腿过滤、合并、时点
  test_structure.py             # 编码、符号、特征布局
  test_server.py                # 行情解析 + API
web/
  src/                          # Vite + TS 前端
```

## 结构中间层设计（L3.5 / L3.6）

两层都是 `pivots → legs → window` 的纯函数，只吃数组，不 import 指标层。ATR 由调用方传入，
`atr_series` 只是第三方 `ta` 库的薄封装，不复制任何指标逻辑——这样换掉 AlphaTrend
（例如换成真正的 ATR 阈值 ZigZag）时，这两层一行都不用改。

```python
# legs.py
@dataclass(frozen=True, slots=True)
class LegSpec:
    min_amplitude_atr: float = 1.0
    min_duration_bars: int = 1

DEFAULT_LEG_SPEC = LegSpec()

def atr_series(high, low, close, period: int = 8) -> NDArray[np.float64]: ...

def build_legs(
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    spec: LegSpec = DEFAULT_LEG_SPEC,
) -> list[Leg]: ...
```

`build_legs` 单次扫描，O(n)：

1. 只取 `confirmed=True` 的折点，两两配对成原始腿。
2. 流式过滤：`pending` 为空时，达标的腿直接输出、不达标的挂起；`pending` 非空时与到来的
   原始腿合并（丢掉中间折点，起点取 `pending.start`、终点取新腿 `end`），合并后达标则输出、
   否则继续挂起。
3. 扫描结束，残留的 `pending` 不输出——它还没有后继可供合并，无法判断是否达标。
4. 在**已输出**序列上补算 `retrace_ratio`（首腿为 `None`）。

这样既保住方向交替，又保证"输出腿一经产出不再改变"：已输出的腿两端均已确认、ATR 与幅度已固定。

```python
# structure.py
class Symbol(StrEnum):
    HH = "HH"; EH = "EH"; LH = "LH"
    HL = "HL"; EL = "EL"; LL = "LL"

@dataclass(frozen=True, slots=True)
class EncoderSpec:
    leg_count: int = 3
    epsilon_atr: float = 0.1
    encoder_version: str = "leg3-v1"

DEFAULT_ENCODER_SPEC = EncoderSpec()

def encode_window(
    pivots: Sequence[ZigzagPivot],
    legs: Sequence[Leg],
    atr: ArrayLike,
    spec: EncoderSpec = DEFAULT_ENCODER_SPEC,
) -> StructureWindow | None: ...
```

- 传入完整 `pivots` 而非只有窗口内的腿：符号需要窗口外**再前一个同类折点**才能判定。
- 历史不足、或符号/回撤无法计算时返回 `None`，不产出半成品窗口——半成品会污染语料库。
- 特征顺序由模块级 `_FEATURE_NAMES` 固定；改动顺序或维度必须提升 `encoder_version`。

### 边界校验

| 位置 | 校验 | 失败行为 |
| --- | --- | --- |
| `build_legs` | `atr` 长度覆盖最大折点下标 | `ValueError` |
| `build_legs` | 折点 `index` 严格递增、`kind` 严格交替 | `ValueError` |
| `build_legs` | `atr[end_index]` 非有限（warmup 区） | 该腿丢弃 |
| `encode_window` | 腿数不足 / 符号不可算 / 回撤为 `None` | 返回 `None` |

> L3.5 是 L4 的输入边界，因此在这里做防御性校验是"参数校验在边界"的落点，
> 不是在核心分段逻辑里重复校验。

## 后端设计

1. **网络与解析分离**：`parse_klines` / `klines_to_frame` 是纯函数，可直接构造数据测试；
   `fetch_klines` 只负责 HTTP，接受可注入的 `httpx.Client`，测试用 `MockTransport`，不触网。
2. **错误收敛**：HTTP 错误、非 JSON、字段不足、空数组统一转 `BinanceError`，
   API 层捕获后返回 502，不把第三方异常细节透传给前端。
3. **参数校验在边界**：symbol 正则、interval 白名单、limit 上下界在 API 层完成；
   内部函数不再重复校验。
4. **不在服务端拼折线**：只返回 `pivots`，折线由前端连线，避免同一语义两处实现。
5. **依赖注入点最小**：`app` 只依赖模块级 `fetch_ohlcv`，测试 monkeypatch 这一处即可。

## 前端设计

- `web/src/types.ts` 手写 API 类型，与 `schemas.py` 一一对应；不做代码生成，字段少且稳定。
- `web/src/api.ts` 只负责 fetch 与错误提取（FastAPI 的 `detail`）。
- `web/src/chart.ts` 封装 lightweight-charts：创建图表、设置数据、更新 markers、十字光标图例。
- `web/src/main.ts` 只做 DOM 事件与状态编排（加载中 / 错误 / 数据）。
- 时间统一 `UTCTimestamp`（秒），图表按 UTC 展示，符合项目时区约定。
- 未确认折点用灰色 marker，已确认高点红色、低点绿色；图例注明。

## 测试策略

纯函数核心的测试全部手工构造 `trend / is_breakout / high / low`，覆盖：

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 多段交替，折点价格取段内极值 |
| 边界：段区间 | 极值落在突破根；下一突破根更极端但不得计入上一段 |
| 边界：并列极值 | 两根同价极值取最早一根 |
| 边界：末段 | 最后一段 `confirmed=False`，其余 `True` |
| 空值 | 空输入；全 warmup；`trend=NaN` |
| 异常 | 四个序列长度不一致抛 `ValueError` |
| 幂等 | 同一输入重复调用结果一致（纯函数） |
| 退化腿 | 多头高点低于前空头低点时原样保留 |

包装器用真实 AlphaTrend 输出做**不变式校验**（折线非空位置 = 折点位置、价格一致、方向交替、
原 DataFrame 未被写入新列），不做数值硬编码，避免测试与实现互相绑定。

L3.5 / L3.6 全部手工构造 `pivots` 与 `atr` 数组，不跑指标：

| 层 | 场景 | 用例 |
| --- | --- | --- |
| L3.5 | 正常路径 | 达标腿全部输出，`amplitude_atr` / `duration_bars` 与手算一致 |
| L3.5 | 边界：合并 | 一条不达标腿与后继合并，中间折点消失，方向仍交替 |
| L3.5 | 边界：连续小腿 | 多条连续小腿递归合并为一条，直到达标 |
| L3.5 | 边界：末腿挂起 | 末条不达标腿不输出；末条达标腿照常输出 |
| L3.5 | 边界：门槛 | `amplitude_atr` 恰好等于 `min_amplitude_atr` 时通过（闭区间） |
| L3.5 | 时点正确性 | 每条腿 `confirm_index` = 终点折点 `confirm_index`，且 `> end_index` |
| L3.5 | 空值 | 空 `pivots`、单折点、ATR 全 NaN（warmup）→ 空列表 |
| L3.5 | 异常 | `atr` 长度不足、折点未交替 → `ValueError` |
| L3.5 | 幂等 / 不变式 | 重复调用一致；首尾相接、方向交替、全部达标 |
| L3.6 | 正常路径 | `features` 长度 = 6，符号与手算一致 |
| L3.6 | 边界：符号 | `Δ` 恰好 `= ±epsilon_atr` 判为 `EH` / `EL` |
| L3.6 | 边界：窗口长度 | 腿数恰好 `leg_count` 可生成，少一条返回 `None` |
| L3.6 | 边界：窗口外折点 | 窗口首符号借用窗口外前一个同类折点算出 |
| L3.6 | 空值 | 第 2/3 腿 `retrace_ratio` 为 `None` → 返回 `None` |
| L3.6 | 时点 | `as_of_index` = 末腿 `confirm_index`；`encoder_version` 正确落值 |

> 「确认滞后」是本项目最容易被漏掉的回归点：任何新增的时点字段都要有一条
> `assert confirm_index > index` 的测试，防止未来某个改动把信息悄悄前移。

后端测试：

- `httpx.MockTransport` 校验请求路径/参数并返回构造的 K 线，覆盖非 200、非列表、短行、空数组。
- `TestClient` 覆盖 `/api/chart` 正常载荷、symbol 大写化、非法 symbol/interval（422）、
  上游 `BinanceError`（502）。
- API 载荷直接与 `alpha_trend_indicator` 结果比对，确认服务端没有二次实现指标。

前端不引入单测框架：以 `tsc --noEmit`、`vite build` 与浏览器冒烟（K 线/曲线/marker 可见、
无 console error）作为验收。

全部测试为内存计算，目标运行时间 < 1 秒（网络请求全部 mock）。

## 三重验证

```bash
uv run pytest
uv run pyright
uv run ruff check .
```

## 扩展点

- 形态识别（L4）消费 `StructureWindow`，只读，不反向修改指标层与编码层。
- 最小腿长 / 最小振幅过滤已落在 `legs.py`，**不要**把可选开关塞回 `build_zigzag`。
- 编码特征增删只改 `structure.py` 并提升 `encoder_version`；不同版本的窗口与语料库严禁混用。
- 若未来增加语料库 / 回测层，按 `as_of_index` 分区与查询，不得按 `end_index`。
