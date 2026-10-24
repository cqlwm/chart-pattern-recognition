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
  server/
    binance.py                  # 行情客户端 + 纯解析函数
    schemas.py                  # API DTO
    app.py                      # FastAPI 应用
tests/
  test_zigzag.py                # 纯函数核心 + 包装器
  test_server.py                # 行情解析 + API
web/
  src/                          # Vite + TS 前端
```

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

- 形态识别（L4）消费 `pivots`，只读，不反向修改指标层。
- 若未来需要「最小腿长 / 最小振幅」过滤，在 `build_zigzag` 之后增加独立过滤函数，
  不要往核心分段逻辑里塞可选开关。
