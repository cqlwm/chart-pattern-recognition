# 系统架构

## 定位

以 OHLCV K 线 DataFrame 为输入的技术分析指标库：产出可绘制曲线、交易信号与价格结构折点，
为后续形态识别提供结构化输入。

## 分层

| 层级 | 职责 | 实现 |
| --- | --- | --- |
| L0 输入 | OHLCV 行情（high/low/close/volume 必填，datetime 可选） | 调用方 DataFrame |
| L1 指标 | 波动率自适应趋势线与方向状态 | `alpha_trend_indicator_v2.py` |
| L2 信号 | 单仓持仓状态机 entry/exit | `alpha_trend_indicator_v2.py` |
| L3 结构 | 趋势段 → zigzag 折点 | `zigzag.py` |
| L3.5 腿 | 折点 → 量化腿（过滤、合并、ATR 归一化） | `legs.py`（规划中） |
| L3.6 编码 | 腿序列 → 结构窗口（特征向量 + 符号串） | `structure.py`（规划中） |
| L4a 规则形态 | 基于腿的确定性几何谓词（头肩/三角/旗形），无历史库 | —（规划中） |
| L4b 相似性 | 结构窗口 → kNN 历史类比与概率输出，需要语料库 | —（规划中） |
| L5 展示 | 行情获取、HTTP API、图表页面 | `server/`、`web/` |

## 模块职责

### legs.py（L3.5，规划中）

- `build_legs(pivots, atr, spec) -> list[Leg]`
  纯函数核心：只吃折点与 ATR 数组。负责最小腿长过滤、小腿合并、ATR 归一化。
- `atr_series(high, low, close, period=8)` 只封装第三方 `ta` 库，不实现指标逻辑。

腿是形态识别与相似性匹配的原子单位；`zigzag.py` 保持"只找折点"的单一职责，不塞过滤开关。

### structure.py（L3.6，规划中）

- `encode_window(pivots, legs, atr, spec) -> StructureWindow | None`
  纯函数：把最近 N 条腿编码成定长特征向量 + 离散符号串。
- 是 L4a 与 L4b 的唯一共享契约，两侧不得各自实现归一化。

### alpha_trend_indicator_v2.py

`alpha_trend_indicator(df, atr_multiple=1.0, period=8, htf_df=None, use_alpha_take_profit=True) -> DataFrame`

- 计算 ATR 通道、MFI、棘轮趋势线，输出 `alpha_value / trend / is_breakout`。
- 继续计算 `ema200 / long_entry / long_exit / short_entry / short_exit`（及可选 `htf_ema200`）。
- 不感知 zigzag。

### zigzag.py

- `build_zigzag(high, low, trend, is_breakout, datetimes=None) -> list[ZigzagPivot]`
  纯函数核心：只吃数组，不依赖 AlphaTrend 计算过程。
- `zigzag_indicator(df, atr_multiple=1.0, period=8) -> ZigzagResult`
  包装器：调用 `alpha_trend_indicator`，在副本上追加 `zigzag` 折线列，并返回折点列表。

### server/

| 模块 | 职责 |
| --- | --- |
| `binance.py` | Binance 公共 REST 行情拉取与解析（`fetch_ohlcv`），统一抛 `BinanceError` |
| `schemas.py` | API 层 Pydantic DTO（Bar / AlphaPoint / Pivot / ChartResponse） |
| `app.py` | FastAPI 应用，`GET /api/chart`，参数校验 + 上游异常转 502 |

只读公开行情接口，不需要 API Key。行情源可替换：`app` 通过模块级 `fetch_ohlcv`
调用，测试用 monkeypatch 注入假数据，不触网。

### web/

Vite + TypeScript 单页应用，`lightweight-charts` v5 渲染：

- 主图：K 线
- 叠加：AlphaTrend 棘轮线（`alpha_value`）、zigzag 折线（折点连线）
- 折点：series markers，已确认/未确认用不同颜色
- 控件：symbol、interval、加载按钮
- API 通过 Vite `server.proxy` / `preview.proxy` 转发到 `127.0.0.1:8000`，不引入 CORS

## 依赖方向

```
web (TypeScript) ──HTTP──→ server/app.py ──→ zigzag.py ──→ alpha_trend_indicator_v2.py
                                                │
                                                └──→ legs.py ──→ structure.py ──→ L4a / L4b
```

反向依赖被禁止：L1/L2 不得 import zigzag，L1~L3.6 不得 import L4 与 server；
`legs.py` / `structure.py` 不得 import 指标层（ATR 由调用方传入）。

## 数据流

```
OHLCV df
  └─ alpha_trend_indicator
       ├─ alpha_value ──┐
       ├─ trend ────────┤
       └─ is_breakout ──┤
                        ├─ build_zigzag(high, low, trend, is_breakout)
                        │     └─ list[ZigzagPivot]（含 confirm_index）
                        │           ├─ DataFrame.zigzag 折线列
                        │           └─ build_legs(pivots, atr, spec)
                        │                 └─ list[Leg]
                        │                       └─ encode_window(pivots, legs, atr, spec)
                        │                             └─ StructureWindow | None
                        │                                   ├─ L4a 规则形态
                        │                                   └─ L4b 相似性引擎
                        └─ 交易信号列（long/short entry/exit）

Binance REST ──→ fetch_ohlcv ──→ zigzag_indicator ──→ /api/chart ──→ web 图表
```

`atr` 是独立数组（`atr_series` 计算），与行情等长、同下标对齐；ATR 内部虽由 AlphaTrend
计算，但不作为列输出，L3.5 不依赖该实现细节。

## 运行形态

```
uv run uvicorn chart_pattern_recognition.server.app:app --port 8000   # 后端
cd web && npm run dev                                                 # 前端 5173，/api 代理到 8000
```

页面不直接访问 Binance：所有行情与指标计算都在 Python 侧完成，前端只消费 JSON。

## 性能与约束

- L1、L3、L3.5 均为 O(n) 单次扫描，无嵌套回溯；小腿合并用待定槽位累积，摊还 O(n)。
- 任何指标都不读取未来数据。zigzag 的最后一段是**临时**折点，其确认依赖下一段的
  `is_breakout`，见 `02-domain-model.md`。
- 时点口径统一：折点的 `index` 是价格极值位置，`confirm_index` 是可知位置，两者不等。
  任何"当时能看到什么"的判断一律用 `confirm_index`。
