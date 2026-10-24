# chart-pattern-recognition

基于 AlphaTrend 趋势段的 zigzag 指标库，附带 Binance 行情图表页面。

## 功能

- **AlphaTrend**：ATR 通道 + MFI 方向的棘轮趋势线，输出 `alpha_value / trend / is_breakout` 与交易信号。
- **Zigzag**：把 `trend` 的连续同号区间视为趋势段，空头段取最低 `low`、多头段取最高 `high`，
  按段序连成高低交替的折线；末段折点标记为未确认，避免误用会重绘的信号。
- **API**：FastAPI 从 Binance 公共接口拉取 K 线，服务端计算指标后返回 JSON。
- **页面**：Vite + TypeScript + lightweight-charts v5，展示 K 线、AlphaTrend、zigzag 与折点标记。

## 环境

- Python 3.13 + [uv](https://docs.astral.sh/uv/)
- Node.js 20.19+ 或 22.12+（Vite 8 要求）

## 启动

终端一，启动后端：

```bash
uv sync
uv run uvicorn chart_pattern_recognition.server.app:app --reload --port 8000
```

终端二，启动前端：

```bash
cd web
npm install
npm run dev
```

打开 <http://127.0.0.1:5173>。页面通过 Vite 代理访问 `/api`，无需配置 CORS。

生产构建与本地预览（preview 同样代理 `/api`）：

```bash
cd web
npm run build
npm run preview
```

## API

```http
GET /api/chart?symbol=BTCUSDT&interval=1h&limit=500
```

| 参数 | 约束 | 默认 |
| --- | --- | --- |
| `symbol` | 5-20 位字母数字，自动转大写 | `BTCUSDT` |
| `interval` | `1m/3m/5m/15m/30m/1h/2h/4h/6h/8h/12h/1d/3d/1w` | `1h` |
| `limit` | 50-1000 | `500` |

响应：

```json
{
  "symbol": "BTCUSDT",
  "interval": "1h",
  "bars": [{ "time": 1791756000, "open": 83529.48, "high": 83697.58, "low": 83456.0, "close": 83652.01, "volume": 176.5 }],
  "alpha_trend": [{ "time": 1791784800, "value": 83334.56 }],
  "pivots": [{ "time": 1791792000, "value": 83991.52, "kind": "high", "confirmed": true }]
}
```

- `time` 一律为 UTC 秒，页面按 UTC+0 展示。
- `alpha_trend` 已剔除 warmup 的 NaN。
- `pivots` 按时间升序，`kind` 交替；最后一个折点的 `confirmed` 为 `false` 时表示该段尚未闭合。

上游失败返回 502，参数非法返回 422。

## 验证

```bash
uv run pytest
uv run pyright
uv run ruff check .

cd web
npm run typecheck
npm run build
```

## 目录

```
chart_pattern_recognition/
  alpha_trend_indicator_v2.py   # AlphaTrend 指标与交易信号
  zigzag.py                     # 趋势段 -> zigzag 折点
  server/                       # FastAPI + Binance 客户端
tests/                          # zigzag 与 API 测试（不触网）
web/                            # Vite + TypeScript 图表页面
.memory/                        # 架构、领域模型、编码设计
```
