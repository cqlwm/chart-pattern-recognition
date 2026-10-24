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
| L4 形态 | 基于折点的形态识别（规划中） | — |
| L5 展示 | 行情获取、HTTP API、图表页面 | `server/`、`web/` |

## 模块职责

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
```

反向依赖被禁止：L1/L2 不得 import zigzag，L1~L3 不得 import server。

## 数据流

```
OHLCV df
  └─ alpha_trend_indicator
       ├─ alpha_value ──┐
       ├─ trend ────────┤
       └─ is_breakout ──┤
                        ├─ build_zigzag(high, low, trend, is_breakout)
                        │     └─ list[ZigzagPivot]
                        │           ├─ DataFrame.zigzag 折线列
                        │           └─ 下游形态识别（L4）
                        └─ 交易信号列（long/short entry/exit）

Binance REST ──→ fetch_ohlcv ──→ zigzag_indicator ──→ /api/chart ──→ web 图表
```

## 运行形态

```
uv run uvicorn chart_pattern_recognition.server.app:app --port 8000   # 后端
cd web && npm run dev                                                 # 前端 5173，/api 代理到 8000
```

页面不直接访问 Binance：所有行情与指标计算都在 Python 侧完成，前端只消费 JSON。

## 性能与约束

- L1、L3 均为 O(n) 单次扫描，无嵌套回溯。
- 任何指标都不读取未来数据。zigzag 的最后一段是**临时**折点，其确认依赖下一段的
  `is_breakout`，见 `02-domain-model.md`。
