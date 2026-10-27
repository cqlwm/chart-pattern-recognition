# chart-pattern-recognition

基于 AlphaTrend 趋势段的 zigzag 指标库，附带 Binance 行情图表页面。

## 功能

- **AlphaTrend**：ATR 通道 + MFI 方向的棘轮趋势线，输出 `alpha_value / trend / is_breakout` 与交易信号。
- **Zigzag**：把 `trend` 的连续同号区间视为趋势段，空头段取最低 `low`、多头段取最高 `high`，
  按段序连成高低交替的折线；末段折点标记为未确认，避免误用会重绘的信号。
- **形态识别**：在折点窗口上识别头肩顶/底、双顶/底、对称三角形、上升/下降楔形；
  结构完成且收盘突破触发线为已确认，否则标记为形成中。
- **API**：FastAPI 从 Binance 公共接口（现货 / U 本位合约）拉取 K 线，服务端计算指标、折点与形态后返回 JSON。
- **页面**：Vite + TypeScript + lightweight-charts v5，展示 K 线、AlphaTrend、zigzag 与折点标记；
  右侧形态列表支持按名称搜索，点击条目跳转到对应区间并高亮骨架。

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

右侧「形态匹配」面板列出当前行情识别到的形态，可按中文名称或类型搜索；点击条目会跳转到
形态区间，并用蓝色背景、颈线/轨道与关键点 marker 标出结构。标记为「形成中」的条目
可能随新 K 线变化。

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
| `market` | `spot` / `futures` | 自动：先现货，不存在再切合约 |

> `market` 缺省时先请求现货；交易对只在合约市场挂牌（如 `ZHIPUUSDT`）时自动回退到合约。
> 显式指定 `market` 则不做回退，该市场没有此交易对时返回 502。响应里的 `market`
> 是本次实际命中的市场。

响应：

```json
{
  "symbol": "BTCUSDT",
  "interval": "1h",
  "market": "spot",
  "bars": [{ "time": 1791756000, "open": 83529.48, "high": 83697.58, "low": 83456.0, "close": 83652.01, "volume": 176.5 }],
  "alpha_trend": [{ "time": 1791784800, "value": 83334.56 }],
  "pivots": [{ "time": 1791792000, "value": 83991.52, "kind": "high", "confirmed": true }],
  "patterns": [
    {
      "id": "double_top-1791792000-1791820800",
      "kind": "double_top",
      "name": "双顶",
      "direction": "bearish",
      "status": "confirmed",
      "forming_reason": null,
      "score": 0.87,
      "start_time": 1791792000,
      "end_time": 1791820800,
      "confirmed_at_time": 1791828000,
      "points": [
        { "time": 1791792000, "value": 83991.52, "role": "first_peak", "kind": "high" },
        { "time": 1791806400, "value": 83120.0, "role": "neckline", "kind": "low" },
        { "time": 1791820800, "value": 83950.0, "role": "second_peak", "kind": "high" }
      ],
      "lines": [
        { "role": "neckline", "start_time": 1791792000, "start_value": 83120.0, "end_time": 1791828000, "end_value": 83120.0 }
      ]
    }
  ]
}
```

- `time` 一律为 UTC 秒，页面按 UTC+0 展示。
- `alpha_trend` 已剔除 warmup 的 NaN。
- `pivots` 按时间升序，`kind` 交替；最后一个折点的 `confirmed` 为 `false` 时表示该段尚未闭合。
- `patterns` 为空数组表示当前区间未识别到形态；`status` 为 `forming` 时
  `forming_reason` 说明是末折点未确认还是等待突破。
- 服务端以倒数第二根 K 线作为已收盘边界，突破只认收盘价。

上游失败返回 502，参数非法返回 422。

## 结构出场评估

`exits.py` 把已确认形态翻译成结构止损、分层止盈与跟踪退出；评估脚本读取 `.data/*.parquet`
缓存，不触网：

```bash
uv run python -m chart_pattern_recognition.evaluation.pattern_report
```

报告按 `形态 × 出场模式` 输出样本数、胜率、均值/中位数 R、TP1/TP2 命中率、MFE 捕获率与
95% CI，并给出全样本、前 70% train、后 30% holdout 三组结果。当前只评估双顶/双底。

入场 × 出场矩阵：

```bash
uv run python -m chart_pattern_recognition.evaluation.entry_exit_report
```

比较 `breakout / retest_neckline / retest_continuation / alpha_retest / alpha_resumption`
五种入场与 `fixed_1r / fixed_2r / structure_ladder` 三种出场，报告 fill rate、样本数、
均值/中位数 R、TP 命中率与 train/holdout。矩阵口径与首轮结果见
`.memory/04-evaluation.md` 第十四节。

regime 分层 walk-forward：

```bash
uv run python -m chart_pattern_recognition.evaluation.walk_forward_report
```

按训练窗内 `vol × trend` regime 选择入场×出场，再在紧随其后的完整测试窗评估；
报告选择记录、各 regime 的 selected vs 固定 breakout×structure 基线，以及整体 CI。

> 结构出场目前是评估能力，尚未接入 `/api/chart` 与页面；先验证出场口径，再决定是否展示。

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
  alpha_trend_indicator.py   # AlphaTrend 指标与交易信号
  zigzag.py                  # 趋势段 -> zigzag 折点
  atr.py                     # ATR 叶子工具
  patterns.py                # 头肩/双顶/三角/楔形识别
  entries.py                 # 突破/回抽/延续/AlphaTrend 入场变体
  exits.py                   # 结构止损 / 分层止盈 / 跟踪退出
  server/                    # FastAPI + Binance 客户端
tests/                       # zigzag、形态、入场、出场与 API 测试（不触网）
web/                         # Vite + TypeScript 图表页面
.memory/                     # 架构、领域模型、编码设计
```
