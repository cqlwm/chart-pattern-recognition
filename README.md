# chart-pattern-recognition

基于 AlphaTrend 趋势段的 zigzag 指标库，附带 Binance 行情图表页面。

## 功能

- **AlphaTrend**：ATR 通道 + MFI 方向的棘轮趋势线，输出 `alpha_value / trend / is_breakout` 与交易信号。
- **Zigzag**：把 `trend` 的连续同号区间视为趋势段，空头段取最低 `low`、多头段取最高 `high`，
  按段序连成高低交替的折线；末段折点标记为未确认，避免误用会重绘的信号。
- **缠论结构（图表指标）**：以 AlphaTrend 折点腿为笔，经特征序列划分线段、线段重叠成中枢，
  输出走势、MACD 背驰与三类买卖点；线段按方向着色（向上绿、向下玫红），图例显示方向与笔数。
  只做结构标注，不进入策略、回测与 `evidence/`。
- **形态识别**：在折点窗口上识别头肩顶/底、双顶/底、对称三角形、上升/下降楔形；
  结构完成且收盘突破触发线为已确认，否则标记为形成中。几何硬条件 + 连续评分，
  形态面板可用「严格度」滑杆调整最低评分。
- **API**：FastAPI 从 Binance 公共接口（现货 / U 本位合约）拉取 K 线，服务端计算指标、折点与形态后返回 JSON；
  `/api/overview` 返回 symbol 级固定 1d/4h/1h/15m/5m 的事实行（只描述行情，不提供交易动作）。
- **页面**：Vite + TypeScript + lightweight-charts v5，展示 K 线、AlphaTrend、zigzag 与折点标记；
  顶部可添加指标（AlphaTrend / Zigzag / 趋势通道 / 缠论结构 / SMC / 结构健康度 / EMA / 成交量）与策略。
  同一指标可多次添加，
  每个实例独立设置参数；趋势通道自带自己的 AlphaTrend + Zigzag 骨架，可与独立 Zigzag 同时显示。
  图例区支持显隐、参数设置与移除；右侧保留「自选 / 行情概览 / 趋势速度 / 形态」四个可收起抽屉。
  策略回测结果在图下方抽屉展示。

## 环境

- Python 3.13 + [uv](https://docs.astral.sh/uv/)
- Node.js 20.19+ 或 22.12+（Vite 8 要求）

## 启动

`start.sh` 只有两个参数：`--runtime local|docker`（默认 `local`）与
`--services a,b,c|all`（默认 `all`）。服务名：`chart-backend`、`chart-frontend`、
`arena-frontend`、`trader`、`jobs`、`scan`（与 `docker-compose.yml` 的 service 一一对应）。

```bash
./start.sh                                            # 本地全部服务（= --runtime local --services all）
./start.sh --services chart-backend,chart-frontend    # 本地只起后端 + 图表前端
./start.sh --services chart-backend,chart-frontend,arena-frontend,scan   # 本地不跑 trader/jobs
./start.sh --dry-run                                  # 只打印解析结果与将执行的命令
```

> 默认 `--services all` 会同时启动 `trader`（账本唯一写者）与 `jobs`（常驻采集/前向任务）。
> 只做图表/研究时显式给出不含它们的服务列表，避免与服务器上的账本/前向数据产生两个写者。

Ctrl+C 同时停止全部服务；首次运行会自动补装前端依赖，日志按 `[chart-backend]` /
`[chart-frontend]` 等前缀分流。端口可通过环境变量覆盖：`BACKEND_PORT` /
`FRONTEND_PORT` / `ARENA_FRONTEND_PORT`。任一服务退出时，其余服务会一并停止。

也可手动分别启动。终端一，启动后端与交易运行时：

```bash
uv sync
uv run uvicorn chart_pattern_recognition.server.app:app --reload --port 8000
```

终端二，启动前端：

```bash
cd frontends/chart
npm install
npm run dev
```

打开 <http://127.0.0.1:5173>。页面通过 Vite 代理访问 `/api`，无需配置 CORS。

### Docker 部署

```bash
./start.sh --runtime docker                                   # 全部 6 个服务（后台）
./start.sh --runtime docker --services chart-backend,scan     # 只起后端 + 收敛扫描
./start.sh --runtime docker --services chart-backend,trader,jobs
```

- 六个服务与 `--services` 同名：`chart-backend`（uvicorn）、
  `chart-frontend`（nginx 托管图表终端，反代 `/api` 到 `chart-backend:8000`）、
  `arena-frontend`（nginx 托管竞技场前端）、`scan`（`cpr scan run`，区间收敛扫描）、
  `trader`（`cpr trader run`，账本唯一写者）、
  `jobs`（衍生品 1h 采集 + 前向 paper 4h 更新）。
- Docker 模式一律后台启动（`up -d --build`）。
  查看日志 `docker compose logs -f`，停止 `docker compose down`。
- `.data/`（行情缓存、采集数据、交易账本、jobs 运行记录）与 `evidence/` 以
  bind mount 持久化；所有服务 `restart: unless-stopped`、`TZ=UTC`。
- jobs 启动先补跑一轮，之后按 UTC 对齐：衍生品每小时 :05，前向 paper 每 4h 收盘后 :05。
  单任务失败只写 `runs.jsonl` 并继续下一轮；心跳在 `.data/jobs/heartbeat.json`。
- `jobs` 的 healthcheck 以心跳 2 小时未更新判死；`scan` 以收敛心跳 30 分钟未更新判死；
  `api` 用 `/api/health`。
- 跨容器共享 `.data` 依赖 Linux 宿主的 POSIX 锁；macOS Docker Desktop 仅用于开发验证。

服务器上的更新方式：

```bash
git pull && ./start.sh --runtime docker
```

### 服务器查询接口与本地拉取

服务器只保留不可回补的数据（衍生品滚动窗口约 30 天、前向 paper 台账、交易账本），
K 线不长期存。接口只读、Bearer token 鉴权：

```bash
# 服务器启动时设置 token；未设置时仅允许回环地址访问
export CPR_QUERY_TOKEN='<长随机串>'
./start.sh --runtime docker
```

```http
GET /api/health
GET /api/query/capabilities
GET /api/query/derivatives/open_interest?symbol=BTCUSDT&period=1h&limit=1000
GET /api/query/forward/records?limit=1000
GET /api/query/trading/{accounts,runs,positions,fills,equity,heartbeats}
GET /api/query/jobs/{runs,heartbeat}
```

本地按需拉回（不自动调度、只增不删、远端优先）：

```bash
export CPR_SERVER_URL='http://<server>:8000'
export CPR_QUERY_TOKEN='<长随机串>'
./cpr pull derivatives --since 2026-11-01
./cpr pull forward
```

- 合并写入本地 `.data` 同格式；watermark 存 `.data/sync/watermarks.json`。
- 裸 HTTP + API key 的 token 会明文过网，只适合受信网络或 SSH 隧道；
  公网部署应加 TLS 反代。
- **没有定期备份**：超过 30 天不拉取的衍生品数据会从服务器过期并永久丢失；
  `capabilities` 返回的 `retention_start` 是当前最老可取时间。

右侧图标栏保留「自选 / 行情概览 / 趋势速度 / 形态」四个抽屉，默认收起。「自选」列出默认 8 个主流
USDT 交易对的最新价与 24h 涨跌幅，点击行直接切换图表 symbol、面板保持打开；可用
「+ 当前」加入当前交易对、行内 `×` 移除，列表与顺序持久化在 localStorage（上限 20 个）。
「行情概览」固定展示 1d/4h/1h/15m/5m 五个周期各自的结构、AlphaTrend、EMA200、
形态与关键位；顶部另有一张跨周期平铺关键位表（价格 / 周期 / 类型 / 来源 / 距现价 /
形成时间 / 突破时间），把被收盘突破的前高/前低标记为潜在支撑/潜在阻力；折点关键位走
三态生命周期（未破 → 突破翻转 → 翻转后收盘回到原侧即永久失效并剔除，不复活）；表头支持点击
按列升降序排序（空值置后，未操作时保持后端默认顺序）；每行独立 as-of，
与图表当前周期无关，只描述事实，不给交易动作。概览只读取已收盘 K 线：缓存已覆盖最新
应收盘 K 线时不发网络请求，只有新 K 线收盘且缓存缺失时才补拉。
「形态」列出当前行情识别到的形态，可按中文名称或类型搜索，点击条目
会跳转到形态区间，并用蓝色背景、颈线/轨道与关键点 marker 标出结构。标记为「形成中」的条目
可能随新 K 线变化。指标与策略通过顶部按钮添加，在图例区管理；策略结果在图下方抽屉展示。
指标实例（`cpr.indicators.v2`，含参数与显隐）与策略的参数、回测窗口、成本、显隐和选中项
持久化在 localStorage，刷新后自动恢复并重跑策略；旧 `cpr.indicators.v1` 首次读取时自动迁移。
回测结果本身不落盘。
策略结果抽屉新增「研究记录」页签：展示本次回测口径、本族 Holdout 尝试预算进度和本族历史
记录；只有 holdout 会写入研究记录，full/train 仅用于观察和调参。
交易清单每行右侧提供「复制」：一键复制该笔交易的完整信息（策略、标的/周期、统计段、参数、
spec hash、方向、入场/出场时间与价格、持仓根数、净回报、MFE/MAE，以及截断/警告备注），
时间统一 UTC，价格与参数保留原始精度，方便粘贴给外部复查。

顶部「自动刷新」开关默认开启，每 30 秒拉取一次最新 K 线：保持当前缩放与横向位置（停在
历史时按时间锚定、贴住最新时继续跟随），不重跑策略回测，也不刷新「行情概览」面板
（概览只在打开或切换 symbol/market 时请求）；
关闭后只在点「加载」或切周期时更新。开关状态持久化在 localStorage。

跨周期观察：点击顶部「区间」，先在主图单击第一个角点，移动鼠标预览矩形，再单击确定对角，
弹出周期菜单。矩形同时包含时间与价格范围，但周期选择只使用时间范围。选择目标周期后会
打开可拖动浮窗，显示同一时段的目标周期 K 线与 Zigzag，并叠加主图周期的已确认折点。
浮窗会先取 120 根前置上下文计算指标，再把可视范围锁在选区；选区过短时至少展示 6 根
目标周期 K 线，避免出现整屏只有半根蜡烛。目标周期超过 4500 根时菜单会禁用并提示缩小选区。
选择菜单底部提供「复制 Zigzag 结构」：复制选区内已确认线段的起止时间、起止价格、
起止标签（HH/HL/LH/LL/EQH/EQL/NA）以及段高/段低，列之间用制表符分隔，可直接粘贴到
表格工具。标签由 ATR(8) 与 0.1 ATR 容差计算，与快照结构标签口径一致。

生产构建与本地预览（preview 同样代理 `/api`）：

```bash
cd frontends/chart
npm run build
npm run preview
```

## CLI

`./cpr`（项目根目录的入口脚本）复用项目缓存、AlphaTrend/zigzag、形态与快照逻辑，
向终端打印数据覆盖、折点、形态、关键位与 K 线图；业务逻辑在
`src/chart_pattern_recognition/cli/`。查询类命令只读；写操作仅限 `data fetch`（补 K 线缓存）、
`jobs`（采集/前向产物）、`pull`（合并本地数据）与 `trader`（交易账本）。

### 快速开始

```bash
# 不依赖 console script 安装，直接从项目根目录运行
./cpr --help

# 或者
uv run python -m chart_pattern_recognition.cli --help

# uv sync 之后也可以
uv run cpr --help
```

默认读取 `.data/klines/` 缓存；`--offline` 只读缓存，不触网。

symbol 支持展示别名：`ETHUSDT` 为现货、`ETHUSDT.P` 为 U 本位永续、`ETHUSD.P` 为币本位
（暂不支持）。也可以显式传 `--market spot|usdm`；后端不再自动猜测市场。

终端图默认 `plain`（无色、AI/日志友好）。想要彩色蜡烛图，安装可选依赖：

```bash
uv sync --extra charts
```

然后加 `--engine plotext`（`--color auto` 默认按 TTY 决定，`always/never` 可强制）。

### 常用命令

```bash
# 缓存盘点：覆盖、缺口、文件大小
./cpr data status --symbol ETHUSDT
./cpr data status --json

# 打印 OHLCV 明细
./cpr data show ETHUSDT 5m --last 200

# as-of 快照 + 折点 + 形态 + 终端 K 线
./cpr analyze ETHUSDT 5m --last 500
./cpr analyze ETHUSDT 5m --at "2026-11-02 15:55"

# 只输出终端 K 线
./cpr chart ETHUSDT 5m --last 300 --width 120 --height 24

# 彩色蜡烛图（需 uv sync --extra charts）
./cpr chart ETHUSDT 5m --last 300 --engine plotext --color always

# 形态明细
./cpr patterns ETHUSDT 5m --last 500 --kind symmetric_triangle

# 回放某根 K 线：▲ 为 as-of，之后为事后上下文
./cpr episode ETHUSDT 5m --at "2026-11-02 15:55"

# 对称三角形跌破统计（只读，不写 evidence）
./cpr study triangle ETHUSDT BTCUSDT --interval 5m --last 5000
./cpr study triangle ETHUSDT --rule first_break --target 2r --json

# 服务器任务：手动补跑一轮（衍生品采集 + 前向 paper）
./cpr jobs run --once

# 从服务器增量拉回本地（读 CPR_SERVER_URL / CPR_QUERY_TOKEN，只增不删）
./cpr pull derivatives --since 2026-11-01
./cpr pull forward
```

### 图表后端

- `--engine plain`（默认）：项目自绘的等宽 K 线，`█/▒/│/H/L/~/─/▲`，无 ANSI，
  适合 AI 读取、日志重定向与测试。
- `--engine plotext`：可选后端，使用 `plotext` 的 candlestick/date axis，
  彩色、带坐标轴；超过 180 根自动用 `ohlc` 样式避免过密。
  叠加最近 6 个已确认折点、最近 3 个关键位、形态轨道与 as-of 竖线。
  `plotext` 缺失或渲染失败时自动回退 `plain`，warning 写 stderr。
- `--color auto|always|never`：只影响 plotext；`auto` 在非 TTY 时自动无色。
- `--json` 不渲染图，输出契约与后端无关。

### 时间口径

- 内部一律 epoch 秒；输入默认 UTC，`--tz` 只改展示。
- `--last N`：最近 N 根已收盘 K 线；离线时以缓存最后一根为上限。
- `--at`：该根 K 线收盘时可知，分析只用 `<= as_of` 的数据；这是回放语义，帮助文本中会标注。
- `--start/--end`：闭区间；`--end` 只给日期时取到当天最后一根。

### 输出

默认是固定 section 顺序的文本，便于人和 AI 阅读：

```
ETHUSDT 5m · 2026-11-01 14:05 → 2026-11-03 07:00 UTC
bars 492 · market spot · source cache · as_of ...
last ... · trend 价下 · vol 中 · atr 0.17%
structure 下降 · last_high LH · last_low LL

关键位
折点
形态
K 线
```

`--json` 返回稳定 envelope：

```json
{
  "command": "analyze",
  "ok": true,
  "data": { "...": "..." },
  "warnings": []
}
```

时间同时给 epoch 秒与 ISO UTC；空结果保持 `[]`；不输出 NaN。

### 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 成功（空结果也算成功） |
| 1 | 未预期异常 |
| 2 | 参数/时间/周期错误 |
| 3 | 数据不可用、区间为空 |
| 4 | 指标 warmup 不足 |

### 设计边界

- 只读：不写 `evidence/`、不追加台账、不改策略状态。
- 唯一允许的写操作是 `data fetch` 通过 `market.quotes.load_ohlcv_range` 补缓存。
- 在线补数据只走 `market.quotes`；CLI 不自己拼 Binance URL。
- `cli/render.py` 是纯函数；`cli/commands.py` 只做编排；统计规则在 `cli/triangle.py`。
- `plotext` 只在 `cli/plotext_chart.py` 内惰性导入；默认路径不依赖它。
- 终端图默认无色：`█` 上涨、`▒` 下跌、`│` 影线、`H/L` 折点、`~` 形态轨道、`─` 价位、`▲` as-of。

## API

```http
GET /api/chart?symbol=BTCUSDT&market=spot&interval=1h&limit=500
```

| 参数 | 约束 | 默认 |
| --- | --- | --- |
| `symbol` | Binance 官方 symbol（5-20 位字母数字，自动转大写） | `BTCUSDT` |
| `interval` | `1m/3m/5m/15m/30m/1h/2h/4h/6h/8h/12h/1d/3d/1w/1M` | `1h` |
| `limit` | 50-1000 | `500` |
| `start` | epoch 秒；单独给出时忽略 `limit`，覆盖 `[start, 最新]` | 无 |
| `end` | epoch 秒；必须与 `start` 一起给出，按闭区间读取，最多 5000 根 | 无 |
| `market` | **必填**：`spot` 现货 / `usdm` U 本位永续；`coinm` 暂不支持 | 无 |

> 后端不接受 `BTCUSDT.P` 这类展示别名，也不做“先现货后合约”的自动回退；
> 缺 `market`、`market=futures`、`market=coinm` 或交割合约 symbol 均返回 422。
> `.P` 别名只在前端/CLI 输入边界解析：`BTCUSDT` → spot、`BTCUSDT.P` → usdm、
> `BTCUSD.P` → coinm（提示暂不支持）。响应里的 `market` 是本次请求的市场。

> 行情走三层：内存缓存（10 秒 TTL）→ 磁盘缓存（`.data/klines/{market}/`，只存已收盘 K 线）
> → Binance 缺口补拉。磁盘按相邻 K 线间距判断覆盖，中间缺失同样补齐；磁盘已覆盖时
> 每次请求只拉 2 根尾部（最后一根已收盘 + 当前未收盘）。交易所确认无数据的历史空洞
> （如 Binance 2018–2020 的全站停机）补拉为空后，返回窗口的起点自动后移到最后一个
> 空洞之后，更早的 K 线不再返回；原始 parquet 保留全部真实数据。并发的同 key 请求共用一次上游调用；
> 拉取失败不写缓存，下次请求立即重试。磁盘文件名为 `{symbol}_{interval}.parquet`，其中月线
> 写作 `1month`（macOS 大小写不敏感，避免与 `1m` 落到同一文件）；月线按交易所 `openTime`
> 存储，缺口判断按日历月而非固定 30 天。服务启动后每 4 秒 ping 一次活跃市场，保持连接池
> 的 TCP/TLS 连接不被 Binance 的 5 秒空闲回收；持续 5 分钟无请求则自动停止 ping。

响应：

```json
{
  "symbol": "BTCUSDT",
  "interval": "1h",
  "market": "spot",
  "bars": [{ "time": 1791756000, "open": 83529.48, "high": 83697.58, "low": 83456.0, "close": 83652.01, "volume": 176.5 }],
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
  ],
  "smc": {
    "version": "smc-chart-v1",
    "as_of_time": 1791828000,
    "structure": [
      {
        "kind": "bos",
        "direction": "bullish",
        "time": 1791820800,
        "level_time": 1791792000,
        "level_price": 83991.52,
        "level_kind": "high",
        "break_price": 84120.0,
        "trend_before": "neutral",
        "trend_after": "bullish"
      }
    ],
    "dealing_range": {
      "high": 83991.52,
      "low": 83120.0,
      "equilibrium": 83555.76,
      "premium_low": 83599.34,
      "discount_high": 83512.18,
      "zone": "premium",
      "start_time": 1791792000,
      "confirm_time": 1791820800,
      "end_time": 1791828000,
      "width_atr": 1.8
    },
    "liquidity": [
      {
        "kind": "swing_high",
        "price": 83991.52,
        "price_low": 83991.52,
        "price_high": 83991.52,
        "time": 1791792000,
        "confirm_time": 1791799200,
        "swept_time": null,
        "member_count": 1
      }
    ]
  },
  "trend_speed": {
    "version": "trend-speed-v1",
    "shape": "downtrend",
    "high_speed_pct": -0.052,
    "low_speed_pct": -0.071,
    "high_change_pct": -4.2,
    "low_change_pct": -6.1,
    "width_speed_pct": 0.018,
    "width_change_pct": 8.3,
    "high_r2": 0.94,
    "low_r2": 0.89,
    "high_count": 3,
    "low_count": 3,
    "span_bars": 84,
    "start_time": 1791792000,
    "end_time": 1792094400,
    "lines": [
      { "role": "high", "start_time": 1791792000, "start_value": 83991.52, "end_time": 1792094400, "end_value": 83120.0 },
      { "role": "low", "start_time": 1791792000, "start_value": 83120.0, "end_time": 1792094400, "end_value": 82400.0 }
    ]
  },
  "signals": [
    {
      "id": "S1_TREND_PULLBACK",
      "source": "setup",
      "direction": 1,
      "time": 1792173600,
      "price": 2406.58,
      "label": "趋势回撤",
      "basis": "barrier",
      "entry": 2406.58,
      "stop": 2362.42,
      "target": 2494.9
    },
    {
      "id": "H3_ZONE_ENTRY",
      "source": "hypothesis",
      "direction": 1,
      "time": 1791902400,
      "price": 2323.4,
      "label": "区间入场",
      "basis": "rule",
      "entry": 2323.4,
      "stop": 2296.1,
      "target": 2441.7
    }
  ]
}
```

- `time` 一律为 UTC 秒，页面按 UTC+0 展示。
- 指标实例数据（AlphaTrend / Zigzag / 趋势通道 / 结构健康度 / 缠论结构）不在这里返回，改由 `POST /api/studies` 按实例参数计算。
- `pivots` 是全局默认 `period=8 / atr_multiple=1.0` 的结构事实，供形态、复制折点与浮窗使用；
  指标实例可以有自己的 `period/atr_multiple`，互不影响。
- `patterns` 为空数组表示当前区间未识别到形态；`status` 为 `forming` 时
  `forming_reason` 说明是末折点未确认还是等待突破。
- `smc` 是分析/可视化层：`structure` 为 BOS/CHoCH，`dealing_range` 为延续最近确认高/低点的
  溢价/折价区间，`liquidity` 为未扫摆动点/等高等低池。只做结构标注，不产生交易信号；
  `as_of_time` 是最后一根已收盘 K 线的 UTC 秒。
- `trend_speed` 是最近一段已确认 zigzag 高低点的速度事实：`shape` 为
  `uptrend/downtrend/converging/expanding/mixed`；`*_speed_pct` 为对数回归得到的 `%/根`
  （正值抬升、负值下降），`*_change_pct` 为窗口内首末同类折点的累计幅度；
  `width_speed_pct` / `width_change_pct` 为通道宽度的变化率，负值收敛、正值扩散；
  `lines` 为高点/低点两条拟合轨道。样本不足时为 `null`，只做展示，不产生交易信号。
- 服务端以倒数第二根 K 线作为已收盘边界，突破只认收盘价。
- 旧版「信号」列表与图上信号 marker 已于 2026-11-02 移除；当前图表只画结构，不画信号。

上游失败返回 502，参数非法返回 422。

### `POST /api/studies`

一次请求计算多个指标实例的数据集。窗口参数与 `/api/chart` 完全一致，服务端复用同一套
窗口解析与行情 loader，保证指标与 K 线来自同一帧。

| 字段 | 约束 | 说明 |
| --- | --- | --- |
| `market` / `symbol` / `interval` | 同 `/api/chart` | 必填 |
| `limit` / `start` / `end` | 同 `/api/chart` | 与产生当前图表的请求保持一致 |
| `studies` | 最多 32 个 | `{kind, period, atr_multiple}`；`kind` 为 `alpha_trend` / `zigzag` / `trend_channel` / `structure_health` / `chanlun` |
| `period` | 2-200 | AlphaTrend 的 ATR/MFI 周期与折点标签 ATR 周期 |
| `atr_multiple` | 0.1-10.0 | AlphaTrend 通道倍数 |

```json
{
  "market": "spot",
  "symbol": "BTCUSDT",
  "interval": "1h",
  "limit": 1000,
  "studies": [
    { "kind": "alpha_trend", "period": 8, "atr_multiple": 1.0 },
    { "kind": "zigzag", "period": 20, "atr_multiple": 2.0 },
    { "kind": "trend_channel", "period": 8, "atr_multiple": 1.0 }
  ]
}
```

响应：

```json
{
  "symbol": "BTCUSDT",
  "interval": "1h",
  "market": "spot",
  "window": { "first_time": 1791756000, "last_time": 1795233600, "bars": 1000, "settled_time": 1795230000 },
  "datasets": [
    {
      "key": "alpha_trend:8:1.000000",
      "kind": "alpha_trend",
      "period": 8,
      "atr_multiple": 1.0,
      "version": "alpha-trend-v1",
      "points": [{ "time": 1791784800, "value": 83334.56 }]
    },
    {
      "key": "trend_channel:8:1.000000",
      "kind": "trend_channel",
      "period": 8,
      "atr_multiple": 1.0,
      "version": "trend-channel-v4",
      "alpha_trend": [{ "time": 1791784800, "value": 83334.56 }],
      "pivots": [{ "time": 1791792000, "value": 83991.52, "kind": "high", "confirmed": true, "label": "HH" }],
      "lines": [
        {
          "role": "upper",
          "first_time": 1791792000,
          "first_value": 83991.52,
          "second_time": 1791820800,
          "second_value": 83800.0,
          "valid_from_time": 1791828000,
          "valid_until_time": null,
          "draw_end_time": 1795233600,
          "draw_end_value": 83000.0
        }
      ],
      "breaks": []
    }
  ]
}
```

- `key` 固定为 `kind:period:atr_multiple`（6 位小数），前端按 key 把 dataset 映射到实例。
- 同一 `(period, atr_multiple)` 只计算一次 zigzag，AlphaTrend / Zigzag / 趋势通道 /
  结构健康度 / 缠论共享；不同参数的实例各自独立。
- `trend_channel` 的 `lines` 最多返回每边最近 10 条：`valid_until_time=null` 是当前线，
  历史线画到 `draw_end_time`。前端 `lineCount` 只截取展示，不会重新计算或改变 `breaks`。
- `chanlun` 返回 `bis` / `segments` / `zhongshus` / `trends` / `divergences` / `signals`
  六组结构，时间均为 UTC 秒；`known_time` 是首次可知时点，中枢延伸后可能早于 `end_time`。
  只做结构标注，不产生交易信号。
- `window` 必须与 `/api/chart` 的首/末 K 线时间与根数一致；不一致时前端丢弃本次结果。

### `GET /api/overview`

参数只有 `market` + `symbol`；返回 symbol 级固定 1d/4h/1h/15m/5m 五个周期的事实行。
每行独立 as-of（该周期最后一根已收盘 K 线），`timeframes` 顺序固定：

```json
{
  "version": "overview-v2",
  "symbol": "BTCUSDT",
  "market": "spot",
  "generated_at": 1793170800,
  "reference_price": 80950.0,
  "key_levels": [
    {
      "price": 80612.7,
      "interval": "1h",
      "kind": "support",
      "source": "alpha",
      "distance_atr": -0.62,
      "distance_pct": -0.0042,
      "formed_time": 1793170800,
      "break_time": null
    }
  ],
  "timeframes": [
    {
      "interval": "1h",
      "status": "ok",
      "error": null,
      "as_of_index": 498,
      "as_of_time": 1793170800,
      "last_price": 81082.0,
      "bar": {
        "direction": "up",
        "change": 420.0,
        "change_pct": 0.0052,
        "amplitude_pct": 0.0091,
        "atr": 540.0,
        "atr_pct": 0.0067
      },
      "alpha_trend": {
        "state": "bullish",
        "alpha_value": 80612.7,
        "side": "above",
        "distance_atr": 0.87,
        "distance_pct": 0.0058,
        "touch": "wick",
        "segment_bars": 7
      },
      "ema200": {
        "value": 79800.0,
        "side": "above",
        "distance_atr": 2.37,
        "distance_pct": 0.0158,
        "zigzag_intersection": {
          "segments_checked": 4,
          "crossings": 2,
          "last_time": 1793167200,
          "last_price": 80600.0
        }
      },
      "zigzag": {
        "state": "uptrend",
        "last_high_label": "HH",
        "last_low_label": "HL",
        "last_confirmed": {
          "index": 490,
          "time": 1793167200,
          "price": 80900.0,
          "kind": "high",
          "confirmed": true,
          "confirm_index": 492,
          "label": "HH",
          "amplitude_atr": 1.8
        },
        "forming": {
          "index": 497,
          "time": 1793170000,
          "price": 80400.0,
          "kind": "low",
          "confirmed": false,
          "confirm_index": null,
          "label": "NA",
          "amplitude_atr": null
        }
      },
      "patterns": [],
      "levels": [
        { "price": 80612.7, "kind": "support", "source": "alpha", "distance_atr": -0.87, "distance_pct": -0.0058 },
        { "price": 79800.0, "kind": "support", "source": "ema", "distance_atr": -2.37, "distance_pct": -0.0158 }
      ],
      "quality": {
        "bars": 499,
        "first_time": 1696118400,
        "last_time": 1793170800,
        "warmup_ok": true,
        "atr_ready": true,
        "ema_ready": true
      },
      "stale": false,
      "data_age_seconds": null,
      "warning": null
    }
  ]
}
```

- `timeframes` 固定五行，其余四行同构；`status="error"` 时只有 `interval/status/error` 有值。
- 顶层 `key_levels` 为跨周期平铺关键位表：来源限定 confirmed Zigzag 折点 + AlphaValue + EMA200；
  被收盘突破的前高变为 `potential_support`、前低变为 `potential_resistance`（只认收盘、不加 buffer），
  `break_time` 为确认时点起首次收盘越过的 K 线时间；翻转后收盘回到原侧即永久失效并剔除，
  不因再次突破复活；回溯上限为每周期 600 根 `bar_limit`。
  `reference_price` 统一取 5m 周期 as-of 收盘价，5m 行失败时为 `null` 且距离字段为空；
  按 `abs(distance_pct)` 升序，平铺不合并。
- 每行 as-of 是该周期自己的最后一根已收盘 K 线；切换图表周期不会改变概览。
- 只复用 snapshot 的已确认折点/形态；`zigzag.forming` 是显式标记的未确认折点，价格可能变化。
- `zigzag.forming_label` 是 forming 折点的**标签**事实：running low/high 越过前一个同类 confirmed 折点超过 0.1 ATR 时，标签可提前确定（`status="guaranteed"`，LL/HH）；容差内 `borderline`，未破位 `unknown`。它只影响区间形状，不把 forming 价格当 confirmed。
- `zigzag.range` 用 confirmed labels + 可选 `provisional_label` 计算 `shape`；`provisional=true` 表示“含未确认标签”，`high/low` 仍只来自 confirmed 折点。例：ETHUSDT 1d 的 running low 跌破前低 1505.68 约 1.05 ATR 时，`forming_label={label:"LL",status:"guaranteed",delta_atr:-1.05,...}`，`range={shape:"expanding",provisional:true,provisional_label:"LL",...}`。
- 不含 action / entry / stop / target / size / 胜率 / 建议；单周期失败只影响该行。
- 该端点只读，不写决策日志；`/api/chart` 继续只负责绘图数据。

## 结构出场评估

`core/exits.py` 把已确认形态翻译成结构止损、分层止盈与跟踪退出；评估脚本读取 `.data/*.parquet`
缓存，不触网：

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.pattern_report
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
uv run python -m chart_pattern_recognition.evaluation._archive.walk_forward_report
```

按训练窗内 `vol × trend` regime 选择入场×出场，再在紧随其后的完整测试窗评估；
报告选择记录、各 regime 的 selected vs 固定 breakout×structure 基线，以及整体 CI。

> 结构出场目前是评估能力，尚未接入 `/api/chart` 与页面；先验证出场口径，再决定是否展示。

## P0/P1：as-of 快照与行情概览

`analysis/snapshot.py` 把行情、折点、ATR/EMA 与形态折叠成只含事实的 `MarketSnapshot`；
`analysis/overview.py` 在每个周期上复用快照，补充 bar 涨跌/振幅、AlphaTrend 段状态与触及、
EMA200×zigzag 交叉和关键位，组装成 symbol 级固定五周期的事实行；
`analysis/invariance.py` 用未来污染审计快照；`analysis/decision_log.py` 记录决策动作与快照哈希
（当前无 UI 生产者，保留审计层）。快照只收已确认折点与已确认形态，未确认值可能被
未来 K 线改写，不作为事实；概览不生成入场、不计算收益，也不输出仓位/止损/目标。

行情概览已接入 `/api/overview` 与页面「行情概览」标签；只展示事实，不提供交易动作。

```python
from chart_pattern_recognition.analysis.snapshot import snapshot_from_frame
from chart_pattern_recognition.analysis.replay import assert_asof_invariance

snapshot = snapshot_from_frame(df, "BTCUSDT", "1h", as_of_index=len(df) - 2)
assert_asof_invariance(df, "BTCUSDT", "1h", indices=[100, 200, 300])
```

`as_of_index` 是最后一根已收盘 K 线；回放时传历史下标。审计会用全历史输入计算指标，
再把 `as_of_index` 之后的 K 线替换成极端值，要求快照逐字段不变。

## 研究台账与生成器

所有假设（setup、H3、生成的 spec）共用同一条证据行 `EvidenceRecord` 与同一套 Tier
（`A / B / C / REJECTED / INSUFFICIENT / REGISTERED`）。证据写 `evidence/*.json`，
每次尝试同时写 `evidence/trials.jsonl`：

| 事实 | 口径 |
| --- | --- |
| M（多重检验次数） | distinct `spec_hash`，不是台账行数；同一 spec 重跑不增加 |
| 每族预算 | 默认 50；用尽后拒绝新的 spec，必须换族或扩大语料 |
| 近邻 | 数值参数相对距离 < 5% 视为同一尝试的变体，只提示，不改 M |
| 无基线 | `baseline_n / lift / p_adj` 为 `null`，不写 0 |

策略回测中，`full` / `train` 是探索性回测，不写台账；只有 `holdout` 写入一条
`TrialRecord`。图表页策略结果抽屉的「研究记录」页签会显示当前族的 Holdout 预算进度与历史。

```bash
uv run python -m chart_pattern_recognition.evaluation.setup_report        # 证据 + 样本
uv run python -m chart_pattern_recognition.evaluation.zone_entry_report   # 证据 + 样本
uv run python -m chart_pattern_recognition.evaluation.liquidity_sweep_report  # SMC 扫单证据 + 样本
uv run python -m chart_pattern_recognition.evaluation.order_block_report      # SMC 订单块证据 + 样本
uv run python -m chart_pattern_recognition.evaluation._archive.pct_brackets            # 诊断：固定百分比括号账本
uv run python -m chart_pattern_recognition.evaluation.trailing_exits          # 诊断：固定止盈 vs 移动止损
uv run python -m chart_pattern_recognition.evaluation.generated_report --batch 6
# 重建样本等产物：允许重跑台账里已记录的 spec（幂等，不增加 M）
uv run python -m chart_pattern_recognition.evaluation.generated_report --batch 12 --include-tried
```

生成器只做**参数级枚举**：从 `zone-entry` 的参数网格生成 spec，先过三道先验闸门
（参数自洽、成本可达 ≤ 0.35R、台账去重/近邻/预算），再只在前 70% discovery 窗口跑。
生成批次的 Tier 上限是 `C`，理由固定写“未进入 holdout”，因此永远不会产生 live 卡；
要成为证据，必须作为新 spec 走一次完整流程（含 holdout）。

研究页与审计页已于 2026-11-05 从前端退役；证据与台账仍由上述 CLI 离线生成并落盘，
供后续分析与脚本使用。前端不再维护假设看板、逐笔样本浏览器或审计页面，研究入口收敛为
图表页的指标与策略。策略结果抽屉的「研究记录」页签只读 `/api/research/trials`，按当前
策略族过滤展示 Holdout 历史。

样本写 `evidence/samples/{hypothesis}.jsonl`，一行一笔；它只用于观察结构，
不参与 Tier 判定，也不影响 M。当前规模：S1 4255、S2 1236、S3 35、H3 121，
生成候选 12 个 spec；台账 M=16。

## P2：Setup 证据（离线）

`analysis/setups.py` 注册三个 pivot-anchored 假设：

| ID | 假设 | 方向 |
| --- | --- | --- |
| `S1_TREND_PULLBACK` | 趋势中的已确认回撤折点，顺趋势入场 | `-pivot.kind` |
| `S2_RANGE_REVERSAL` | 区间边界附近的已确认折点，向区间内入场 | `-pivot.kind` |
| `S3_RANGE_BREAKOUT` | 区间边界被收盘突破，顺突破入场 | 突破方向 |

样本与证据报告只读 `.data/*.parquet`（只收 1h / 4h，15m 不计入），不触网：

```bash
uv run python -m chart_pattern_recognition.evaluation.setup_report
```

报告按 setup 输出 `n / baseline n / mean R / lift / p_adj / train / holdout / Tier`，
并写 `evidence/setup_evidence.json`、追加台账；`REJECTED` 进入 kill list。基线是
**同方向、同折点类型**的全部已判定 episode，不含 setup 过滤。

最新结果（2026-10-31，8 品种 1h + 8 品种 4h，数据窗口 2018-01 ~ 2026-10）：

| setup | n | baseline | mean R | lift | p_adj | train / holdout | Tier |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S1_TREND_PULLBACK | 4255 | 15459 | -0.123 | +0.014 | 0.543 | -0.098 / -0.180 | `REJECTED` |
| S2_RANGE_REVERSAL | 1236 | 15459 | -0.244 | -0.107 | 0.036 | -0.301 / -0.110 | `REJECTED` |
| S3_RANGE_BREAKOUT | 35 | 11246 | +0.383 | +0.550 | 0.036 | +0.318 / +0.523 | `B` |

`S1` / `S2` 均值为负，继续留在 kill list。`S3` 从 `INSUFFICIENT` 升到 `B`：
p_adj 0.036、lift +0.550、train/holdout 同时为正；但 **95% CI 仍是 [-0.062, +0.876]、
中位数 -0.608、周期一致性不足（1h 与 4h 不同号）、8 个品种只有 6 个为正**。
它是“少数大赢家 + 右尾驱动”的 B 级，不是 A 级；只能按小仓 / paper 对待，
不能因为 Tier B 就当成稳定正期望。

`analysis/range.py` 把 `state=range` 细化为 `RangeContext`（shape / location /
width / touches），snapshot 与 setups 共用同一 `RangeSpec`。在此之上做描述性分层：

```bash
uv run python -m chart_pattern_recognition.evaluation.range_ablation
```

按 `setup × shape × location` 输出 cell，写 `evidence/range_ablation.json`
（`exploratory=true`、`tier_gate=false`），不改 Tier、kill list 或 live gate。
cell 基线只取**同 cell 的独立 episode**，排除 setup 自身，否则 `lift` 会被构造成 0。

最新结果（2026-10-31，扩展窗口后）：

| setup | shape | location | n | base | mean R | lift | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S2 | mixed | inside | 1173 | 4293 | -0.242 | -0.116 | `DESCRIPTIVE_DIFFERENCE`（CI 不跨 0，但为负） |
| S2 | expanding | inside | 59 | 13 | -0.246 | +0.200 | `INSUFFICIENT`（独立基线 <30） |
| S3 | contracting | breakout_down | 2 | 0 | +1.870 | — | `INSUFFICIENT` |
| S3 | contracting | breakout_up | 1 | 0 | +1.893 | — | `INSUFFICIENT` |
| S3 | mixed | breakout_down | 10 | 0 | +0.450 | — | `INSUFFICIENT` |
| S3 | mixed | breakout_up | 22 | 0 | +0.148 | — | `INSUFFICIENT` |

S3 的 `breakout` 位置就是触发条件本身，任何同 cell 的基线都必然也是 S3 样本，
因此 `baseline_n=0`、`lift` 记为 `null`（不可识别），不能读成“无差异”。
S2 的 `mixed/inside` 分层为负且 CI 不跨 0，说明区间反转在当前定义下没有正向差异。
分层只做探索，不改 Tier、kill list 或 live gate。

## 逐笔复盘（S3 样本）

证据只回答“这个 setup 值不值得继续研究”，不回答“这一笔为什么亏”。复盘层把每个样本
放回当时的结构里，核对规则并给出可复核的盈亏归因：

```bash
uv run python -m chart_pattern_recognition.evaluation.trade_review
```

读 `evidence/samples/S3_RANGE_BREAKOUT.jsonl` 与 `.data/*.parquet`，打印并写
`.data/trade-review/S3_RANGE_BREAKOUT.md` / `.json`。每笔样本包含：

- 入场周期的结构（state / 区间形状与位置 / 宽度 / 触碰 / 折点标签 / 极值年龄）；
- 入场几何（边界外多少 ATR、首个越界收盘滞后几根、止损在边界内侧还是外侧、
  目标覆盖测量幅度的比例）；
- 九项规则核对（S3 复现、state、宽度、突破位置、突破缓冲、入场价、1/2 ATR 屏障、
  触发根锚定、样本 extras 一致性）；
- 前后 K 线与前后折点（未来折点标 `已知=—`）；
- 低周期（15m / 1h）与高周期（4h）的 as-of 结构与入场后的触及顺序；
- 盈利 / 亏损 / 结构观察三组原因码。

35 笔的结论：**九项规则全部通过，没有误触发**；17 盈 18 亏，均值 +0.383R，
但中位数 -0.608R。亏损中影线止损 14/18、先收盘收回区间 9/18、段末方向不利 13/18；
23/35 笔的 1 ATR 止损整体落在区间内部，33/35 笔的区间极值年龄超过 100 根，
16/35 笔宽度 ≥8 ATR。问题仍然集中在“固定 1/2 ATR 括号”与“宽区间、老区间”
不匹配，而不是 S3 的触发条件。复盘只描述事实，不修改 `setup-v1`，也不改变任何 Tier。

### 出场规则对照（诊断）

```bash
uv run python -m chart_pattern_recognition.evaluation.exit_variants
```

同一入场、同一行情，只替换止盈止损与退出逻辑，写
`.data/trade-review/S3_RANGE_BREAKOUT_exit_variants.md/.json`。变体包括固定 1/2、
1.5/2、1/3、1.5/3、1/2 + 收回退出、结构止损（边界 ∓0.25 ATR）、结构止损 + 风险上限、
以及固定/结构止损下的“半仓 2 ATR + 余仓 1 ATR 跟踪”。

该报告**只做机制对照，不是 P2 证据**：最大持仓固定 72 根，超过原段末的行情也继续计算，
且同一根同时触及止损与目标时按止损。结构止损的 `cap` 会跳过风险过大的样本，
报告必须同时看“交易/跳过”数，不能只看均值。

35 笔样本的结果（2026-10-31）：

| 变体 | 交易/跳过 | 均值 R | 中位 R | 胜率 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `fixed_1_2`（当前） | 35/0 | +0.385 | -0.526 | 49% | 右尾驱动，中位数为负 |
| `fixed_1p5_2` | 35/0 | +0.588 | +1.856 | 63% | 只加宽止损，胜率/中位数明显改善 |
| `fixed_1p5_3` | 35/0 | +0.802 | +2.829 | 54% | 宽止损 + 远目标，均值最高 |
| `fixed_1_3` | 35/0 | +0.528 | -1.022 | 40% | 只加宽目标、止损仍 1 ATR：不成立 |
| `fixed_1p5_partial_trail` | 35/0 | +0.676 | +1.453 | 63% | 半仓 2 ATR + 余仓 1 ATR 跟踪 |
| `fixed_1_2_reentry` | 35/0 | +0.199 | -0.579 | 40% | 收回即退出反而砍掉赢家 |
| `struct_2` | 35/0 | +0.214 | -0.607 | 43% | 边界 ∓0.25 ATR 太紧，被回抽扫掉 |
| `struct_cap1p5_2` | 25/10 | -0.006 | -0.726 | 32% | 风险上限跳过 10 笔，含赢家 |

用 episode 口径（段末为时间出场）交叉验证：`1/2` 均值 +0.383、CI [-0.065, +0.874]；
`1.5/2` 均值 +0.571、CI [+0.055, +1.101]；`1.5/3` 均值 +0.811、CI [+0.140, +1.545]。
**加宽止损是主导杠杆；但必须同时放宽目标或改为部分止盈，单纯加宽目标（1/3）不成立。**
结构止损与“收回即退出”在 35 笔上都没有通过，不能照搬 11 笔时的直觉。

以上仍是同一批样本上的机制对照；要成为证据，必须注册新的 spec（例如
`1.5/2` 的保守版与 `1.5/3` 的进攻版），重新走 70/30、FDR 与台账预算，不能直接改
`setup-v1`。

### S3 + 形态共振（诊断）

```bash
uv run python -m chart_pattern_recognition.evaluation.pattern_confluence
```

条件：S3 触发根同时存在同向、已确认、`confirmed_at_index <= trigger` 且
`trigger - confirmed <= 0`、`score >= 0.5` 的形态；写
`.data/trade-review/S3_RANGE_BREAKOUT_pattern_confluence.md/.json`。

35 笔 S3 中 11 笔共振：均值 +0.576R（全部 S3 +0.383R）、中位 +1.850R（全部 -0.608R）、
胜率 55%（全部 49%）、train +0.675 / holdout +0.403。形态分布：双顶 6、双底 3、
头肩底 1、对称三角 1。

但 n=11 < 30，报告固定标 `INSUFFICIENT`；共振子集与全部 S3 嵌套，`lift` 不是独立样本
显著性。用户举例的 ADA 2026-04-07 样本（双底 score 0.977）就是这 11 笔中的 5 笔亏损之一，
所以“形态共振”不能解释成“双底突破一定更好”。要成为假设，至少还需要 19 笔共振样本，
或扩大品种池后重新预注册。

## MTF 回抽诊断（15m 入场/出场）

```bash
uv run python -m chart_pattern_recognition.evaluation.mtf_pullback
```

样本单位是 H3 的 121 个 1h 回调机会，只替换入场与出场：

| 入场 | 成交/机会 | risk ATR | cost/R | 固定 2R | 固定 3R | 15m 结构退出 |
| --- | --- | --- | --- | --- | --- | --- |
| A 15m CHoCH | 26/121 | 9.93 | 0.02 | +0.087 | +0.125 | +0.088 |
| B 15m CHoCH + 1h 下限 | 26/121 | 9.93 | 0.02 | +0.087 | +0.125 | +0.088 |
| D 15m HL 回抽 | 23/121 | 0.93 | 0.21 | -0.363 | -0.624 | +0.673 |
| E HL 回抽 + 1h 下限 | 23/121 | 1.51 | 0.11 | -0.396 | -0.479 | +0.069 |
| C H3 原始 1h | 121/121 | 1.50 | 0.05 | -0.046 | — | — |

关键结论：

- **CHoCH 突破确认不是“小止损”**：入场离 15m swing low 太远，风险中位数 9.9 ATR；
  2R/3R 略为正，但只有 26 笔，不能当证据。
- **HL 回抽才是真正的小止损**（0.93 ATR），但胜率只有 26–30%，固定 2R/3R 明显为负；
  结构退出均值被极少数大赢家拉起（holdout +4.66 / +1.74），中位数仍是 -1.1，不稳健。
- H3 的 1h 结构本身是 -0.046R、REJECTED；15m 入场/出场无法救一个负基率的结构。

> 结论：**先找有正基率的结构，再谈 15m 定时**。在 H3 这 121 个机会上继续调 15m
> 参数属于过拟合；下一步应该做“结构基率扫描”，而不是继续加低周期规则。

## 结构基率扫描

```bash
uv run python -m chart_pattern_recognition.evaluation.structure_scan
```

同一口径：所有结构都用 `entry ∓ 1 ATR` 止损、`entry ± 2R/3R ATR` 目标、72 根 horizon，
同根先止损；写 `.data/trade-review/STRUCTURE_SCAN.md/.json`。

| 结构 | n | 2R 均值 | 2R 中位 | 2R 命中 | 2R 超额 | 3R 均值 | 3R 命中 | 3R 超额 | train/holdout 2R |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S3 区间突破 | 35 | +0.385 | -0.526 | 49% | +0.124 | +0.528 | 40% | +0.128 | +0.267 / +0.679 |
| H3 区间回调 | 121 | -0.089 | -1.047 | 33% | -0.030 | -0.133 | 24% | -0.031 | +0.024 / -0.357 |
| S1 趋势回抽 | 4255 | -0.123 | -1.070 | 33% | -0.041 | -0.094 | 26% | -0.021 | -0.099 / -0.177 |
| S2 区间反转 | 1236 | -0.247 | -1.069 | 29% | -0.081 | -0.284 | 21% | -0.066 | -0.303 / -0.115 |

> S2 行由 2026-11-03 边界完整性修正（做多不得跌破前低、做空不得涨破前高）**之前**的
> 规则生成；修正后 S2 触发集合已变化，该行只作历史记录，引用前需重跑
> `structure_scan`。见 `.memory/04-evaluation.md` 第二十九节。

结论很直接：

- **高频结构 S1/H3/S2 全部低于盈亏平衡胜率**；它们的 2R 命中率只有 29–33%，
  而 2R 的盈亏平衡约 35–38%（取决于成本/R）。不是入场差一点，是基率不够。
- **唯一为正的是 S3，但 n=35、中位数 -0.526**；它靠右尾，不是高频结构。
- 所以“找一个样本多且能盈利的结构”在这四个候选里没有答案；继续优化 15m 入场
  或 S1/H3 的止损，只是在负基率上做微调。

下一步若要继续，应该引入**新的结构候选**（例如趋势中的突破回抽、波动收缩突破、
失败突破反手），先过基率扫描，而不是继续调已有结构。

### 趋势突破回抽（新候选）

```bash
uv run python -m chart_pattern_recognition.evaluation.trend_breakout_retest
```

4h 趋势 + 1h 前 20 根整理（宽度 1.5–6 ATR）突破 + 20 根内回抽 0.5 ATR 并收盘守住；
结构止损在回抽低点/突破位外侧 0.25 ATR。样本单位是一次突破，只有回抽才成交。

| 止损 | 目标 | n | 毛均值 | 净均值 | 中位 R | 胜率 | 超额 | train / holdout |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 固定 1 ATR | 2R | 6399 | +0.041 | -0.097 | -1.081 | 35% | -0.032 | -0.095 / -0.101 |
| 结构 | 2R | 6399 | +0.034 | -0.132 | -1.077 | 35% | -0.042 | -0.122 / -0.156 |
| 固定 1 ATR | 3R | 6399 | +0.053 | -0.085 | -1.091 | 27% | -0.019 | -0.092 / -0.070 |
| 结构 | 3R | 6399 | +0.072 | -0.093 | -1.091 | 28% | -0.016 | -0.095 / -0.089 |

突破机会 8210，回抽成交 6399（fill 77.9%）。这是目前**唯一同时具备高频和正毛期望**的候选：
毛均值 +0.04–0.07R，但 0.14–0.17R 的往返成本把净期望打到 -0.085R 左右。
3R 的胜率 27–28%，距盈亏平衡只差约 1.5–2 个百分点。

所以它不是“结构无效”，而是**毛边际太小、成本太高**。下一步只有两条路：

1. 预注册一个小范围过滤器，把胜率提高 2–3 个点（趋势强度、整理宽度、回抽深度、
   regime），必须 n≥100 且 train/holdout 同号；
2. 若入场用限价/maker、滑点更低，重新按真实成本核算；不能直接假设零成本。

在这两条之一成立前，它仍是诊断，不注册为 live 假设。

### 趋势线回踩 / 突破（预注册，2026-11-10）

```bash
uv run python -m chart_pattern_recognition.evaluation.trendline_report
```

预注册 `trendline-v1`（指纹 `748a9a74ecf7c6db`）：8 品种 × 1h/4h，
2025-01-01 ~ 2026-11-01；最近两个已确认同类折点的两点趋势线；支撑升、压力降；
第二锚点确认后有效 120 根；回踩/突破 0.25 ATR；事件根收盘入场；1 ATR 止损；
2R/3R；200 根屏障；14bp 成本；每事件 5 个同方向随机对照。
规则细节见 `.memory/07-preregistration-trendline.md`。

| 假设 | 目标 | n | 均值 R | 95% CI | 事件−对照 | 成本/R | train / holdout | 品种正/总 | 判定 |
| --- | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: | --- |
| `TL_RETEST` | 2R | 1227 | −0.156 | [−0.246, −0.065] | +0.015 | 0.154 | −0.136 / −0.203 | 1/8 | FAIL |
| `TL_RETEST` | 3R | 1227 | −0.182 | [−0.290, −0.068] | −0.048 | 0.154 | −0.137 / −0.287 | 1/8 | FAIL |
| `TL_BREAK` | 2R | 1154 | −0.077 | [−0.173, +0.023] | +0.077 | 0.150 | −0.021 / −0.208 | 3/8 | FAIL |
| `TL_BREAK` | 3R | 1154 | −0.016 | [−0.141, +0.120] | +0.122 | 0.150 | +0.071 / −0.219 | 4/8 | FAIL |

- 顺势回踩（`TL_RETEST`）被证伪：置信区间整体在 0 以下，仅 1/8 品种为正。
- 突破（`TL_BREAK`）相对随机入场有 +0.08 ~ +0.12R 增量，但绝对期望仍 ≤0、
  holdout 为 −0.21R、品种广度不足，不能覆盖成本。
- 结论：两个假设都不进入 paper/live，不调参重试；若继续，只能预注册独立的新假设
  （如趋势线 × 高周期趋势过滤）。

#### 宽括号消融：10 ATR 止损

```bash
uv run python -m chart_pattern_recognition.evaluation.trendline_wide
```

同一批事件，把风险单位从 1 ATR 放大到 10 ATR，目标对应 20/30/50 ATR（2R/3R/5R），
最长 2000 根；写 `.data/trade-review/TRENDLINE_WIDE.md/.json`。

| 括号 | 假设 | 目标 | n | 均值 R | 95% CI | 事件−对照 | 成本/R | train / holdout | 品种正/总 |
| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: |
| 1 ATR | `TL_BREAK` | 2R | 1154 | −0.077 | [−0.173, +0.023] | +0.077 | 0.150 | −0.021 / −0.208 | 3/8 |
| 1 ATR | `TL_BREAK` | 3R | 1154 | −0.016 | [−0.141, +0.120] | +0.122 | 0.150 | +0.071 / −0.219 | 4/8 |
| 10 ATR | `TL_BREAK` | 2R | 1094 | +0.008 | [−0.116, +0.134] | +0.022 | 0.015 | +0.025 / −0.031 | 4/8 |
| 10 ATR | `TL_BREAK` | 3R | 1077 | +0.013 | [−0.232, +0.238] | +0.025 | 0.015 | +0.042 / −0.056 | 5/8 |
| 10 ATR | `TL_BREAK` | 5R | 1059 | −0.003 | [−0.296, +0.277] | −0.001 | 0.015 | +0.042 / −0.108 | 2/8 |

- 成本/R 从 0.15 降到 0.015，最大亏损从 −2.12R 收敛到 −1.07R，绝对均值接近零。
- 但同方向随机对照也同步改善，`事件−对照` 从 +0.077/+0.122 收窄到 +0.022/+0.025：
  改善主要来自成本下降，不是趋势线信号变强。
- CI 仍跨 0，holdout 为负，PF 约 1.01/1.02；不进入 paper/live。
- 宽括号有 60–95 笔未决，存在选择偏差；10 ATR 止损在价格上约 12% 波动，
  实际仓位是 1 ATR 方案的 1/10。

### 突破回抽过滤器扫描

```bash
uv run python -m chart_pattern_recognition.evaluation.breakout_filters
```

只测预声明维度（宽度 / 4h 趋势强度 / EMA 斜率 / 回抽深度 / 等待根数 / 波动比 / 方向 / 品种）
与 3 个二维组合；PASS 需 n≥100、train/holdout 各≥30 且均>0、超额>0。

基准：结构止损 3R，n=6399，胜率 28%，净均值 -0.093R，超额 -0.016。

| cell | n | 胜率 | 净均值 | train / holdout | 超额 |
| --- | --- | --- | --- | --- | --- |
| 窄整理 1.5–2.5 ATR | 814 | 31% | +0.016 | +0.022 / +0.001 | +0.012 |
| 空头 × 窄整理 | 440 | 33% | +0.115 | +0.158 / +0.015 | +0.038 |
| 窄整理 × 趋势 2–4 ATR | 119 | 37% | +0.280 | +0.250 / +0.348 | +0.076 |
| 回抽深度 ≥0.5 × 波动比 0.8–1.2 | 157 | 31% | +0.068 | +0.080 / +0.040 | +0.027 |

没有大边际的稳健过滤器：

- 唯一单维 PASS 是“窄整理 1.5–2.5 ATR”，但 holdout 只有 +0.001R，等于刚过线。
- “空头 × 窄整理”是唯一 n≥400 且两边为正的 cell，但 holdout 仅 +0.015R，且方向不对称。
- “窄整理 × 趋势 2–4 ATR”结果最好，但 n=119、且在多个 cell 中挑出，选择偏差明显。
- 其余维度全部为负；不存在“随便加一个过滤器就能翻正”的稳健解。

结论：**这个结构有很小的毛边际，过滤器不足以把它稳定变成净正期望**。
不注册；要么换真实执行成本（maker/限价）重算，要么换新的结构候选。

### 1d 趋势 + 4h 入场

```bash
uv run python -m chart_pattern_recognition.evaluation.trend_breakout_retest   --entry-interval 4h --trend-interval 1d
```

- 突破机会 1903，回抽成交 1519（fill 79.8%）
- 固定 1 ATR 3R：净 +0.010R，train +0.020 / holdout -0.012；结构 3R：-0.048R
- 单看基率仍只是刚过零，holdout 为负

但过滤器里出现了一个候选：

| cell | n | 胜率 | 净均值 | train / holdout | 超额 |
| --- | --- | --- | --- | --- | --- |
| 浅回抽（低点未破突破位）× 波动比 ≥1.2 | 296 | 30% | **+0.142** | +0.117 / +0.199 | +0.041 |
| 窄整理 1.5–2.5 ATR | 157 | 30% | +0.090 | +0.092 / +0.086 | +0.030 |
| 窄整理 × 趋势 ≥4 ATR | 138 | 30% | +0.075 | +0.081 / +0.062 | +0.027 |

“浅回抽 × 高波动”的稳健性：

- 8 个品种中 7 个为正（ETH -0.326 是例外）；
- 前半段 +0.171、后半段 +0.113；
- 2018（n=14）与 2025（n=46）为负，其余年份为正；
- 3R、30% 胜率、中位 -1.03，仍是右尾驱动。

这是目前最像候选的 cell，但仍是在约 30 个 cell 里挑出来的，且 holdout 已参与筛选。
**不注册 live；下一步应把它写成新 spec，用独立窗口或 walk-forward 再确认一次。**
如果独立验证仍为正，再考虑 paper。

### 结构出场对照（前高前低 / 测量幅度 / AlphaValue / 结构跟踪）

```bash
uv run python -m chart_pattern_recognition.evaluation.structural_exits
```

同一批 1519 个 1d→4h 突破事件，替换止盈止损方式（R 以入场到结构止损归一）：

| 入场 | 出场 | n | 胜率 | 净均值 | train / holdout | MFE 捕获 |
| --- | --- | --- | --- | --- | --- | --- |
| retest | 固定 3R | 1519 | 26% | -0.048 | -0.044 / -0.059 | 21% |
| retest | 前高前低 | 925 | 28% | -0.144 | -0.150 / -0.130 | 17% |
| retest | 测量幅度 | 1512 | 28% | -0.087 | -0.094 / -0.068 | 23% |
| retest | AlphaValue 反向 | 1519 | 24% | +0.094 | +0.162 / -0.065 | 9% |
| retest | 4h 结构跟踪 | 1519 | 16% | +0.212 | +0.354 / -0.120 | 10% |
| breakout | 固定 3R | 1519 | 30% | +0.070 | +0.096 / +0.009 | 24% |
| breakout | 前高前低 | 925 | 40% | -0.056 | -0.054 / -0.061 | 25% |
| breakout | 测量幅度 | 1509 | 41% | +0.068 | +0.093 / +0.010 | 33% |
| breakout | AlphaValue 反向 | 1519 | 32% | +0.188 | +0.281 / -0.029 | 13% |
| breakout | 4h 结构跟踪 | 1519 | 24% | +0.431 | +0.617 / -0.005 | 15% |

- 前高前低把胜率从 30% 抬到 40%，但净均值转负：目标太近，赚的 R 抵不过亏损单。
- 测量幅度与固定 3R 几乎等价（breakout：+0.068 vs +0.070，holdout 同为 +0.01）。
- AlphaValue 与结构跟踪全样本均值最高，但 holdout 转负、胜率 16–24%，是右尾分布。
- **结构出场只改变分布形状，不产生稳定边际**；瓶颈在入场基率，不在出场。

### FVG 限价入场 vs 市价

```bash
uv run python -m chart_pattern_recognition.evaluation.fvg_entry
```

同一批 1519 个事件：市价回抽/突破对照 + 突破根三根 FVG 的上沿 / 50% / 远边限价。
限价按 maker 计费（0.02% 入场 + taker 出场），另跑 taker 档做成本压力对照。

| 入场 | 成本 | 成交 | 胜率 | 毛均值 | 净均值 | train / holdout | risk ATR | cost/R |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| market_retest | taker | 1519 | 26% | +0.030 | -0.048 | -0.044 / -0.059 | 1.04 | 0.08 |
| market_breakout | taker | 1519 | 30% | +0.112 | +0.070 | +0.096 / +0.009 | 1.73 | 0.04 |
| fvg_edge | maker | 186 | 28% | +0.118 | +0.027 | +0.243 / -0.474 | 0.60 | 0.09 |
| fvg_ce | maker | 174 | 29% | +0.172 | +0.056 | +0.251 / -0.391 | 0.39 | 0.12 |
| fvg_full | maker | 159 | 25% | +0.006 | -0.172 | -0.081 / -0.384 | 0.22 | 0.18 |

- 只有 19% 的突破根形成三根 FVG，其中 65% 在 20 根内回补 → 净成交率 10–12%。
- 净期望全部跨 0（bootstrap CI 约 [-0.22, +0.29]）；maker 只比 taker 好 +0.05R，
  正好等于省下的手续费，**没有 alpha**。
- 同事件基准（在这 186 笔上追突破收盘）净 -0.723R、胜率 9%：**FVG 被回补本身就是
  突破失败的证据**，限价入场只是避免追高，不是找到支撑。
- 分年：只有 2020（+0.43）、2021（+0.80）为正，2023 起连续为负；holdout -0.42。
- 结论：FVG 是执行工具（省成本、避免追高），不是信号。不注册。

### FVG 触及后的反弹概率

```bash
uv run python -m chart_pattern_recognition.evaluation.fvg_hold
```

趋势方向上的 FVG（4h，1d 趋势过滤）首次被触及后，从触及收盘起 ±1 ATR 对称竞速，
30 根内先到顺势一方算“反弹”；对照 = 同趋势、同样回抽深度、但不是 FVG 触及的 K 线。

| 分组 | FVG n | 反弹率 | 缺口守住 | 对照 n | 对照反弹率 | lift |
| --- | --- | --- | --- | --- | --- | --- |
| 全部 | 9714 | 50.0% | 71.6% | 117133 | 49.9% | +0.0% |
| 多头 | 4735 | 49.7% | 74.6% | 56702 | 48.5% | +1.2% |
| 空头 | 4979 | 50.2% | 68.7% | 60431 | 51.2% | -1.0% |
| 缺口 ≥1 ATR | 844 | 50.7% | 85.4% | — | 49.8% | +0.9% |

- 11664 个 FVG 中 9714 个在 60 根内被触及（83%），28% 被收盘击穿。
- **反弹率就是抛硬币**（95% CI 49.0–51.0%），与同深度普通回抽没有差别。
- 缺口守住 71.6% 是几何假象：触及根收盘多在缺口上半部，回到近边只需一小段，
  跌到远边要穿过整个缺口——它不是 1:1 赔率，不能当胜率用。
- 中位缺口高度只有 0.29 ATR，≥1 ATR 的仅占 8.7%；4h 上的 FVG 大多是噪声。
- 阈值稳健性：0.5 ATR lift +1.0%、1 ATR +0.0%、2 ATR -0.1%；分品种 -2.1%~+2.2%，
  分年份 -1.6%~+1.8%，没有任何一致性。
- 结论：FVG 不提供方向信息；它也解释了为什么 `fvg_entry` 的净期望恰好是 0。

## P3-paper / P4：案例与监控

ETH 2026-10-27 的样本注册为 `H1_MTF_REVERSAL`，状态 `INSUFFICIENT`，只作为
case_study fixture；它可以生成 paper 卡并跑 P4 monitor，但不能生成 live 卡。

```bash
uv run python -m chart_pattern_recognition.paper_demo
```

输出交易卡（entry 2310 / stop 2278 / target 2775）、paper 标记、当前 outcome、
MFE/MAE 与浮盈 R。P4 只读 `entry_time` 之后的 K 线；同一根双触发按 stop。

live 路径由 `evidence_tier ∈ {A, B}` 硬门禁。S3 现在为 `B`，按枚举可生成 live 卡，
但它的 CI 跨 0、中位数为负、周期一致性不足；策略上仍按“小仓 / paper”对待，
不能把 Tier B 当成 A 级授权。`/api/overview` 只展示事实，不产生交易卡。

## H3_ZONE_ENTRY：趋势回调的区间入场（预注册）

`zone-entry-v1` 在 `analysis/zone_entry.py` 里写死，规则与状态判定见
`.memory/04-evaluation.md` 第二十节：

- 4h `close > EMA200` 且 EMA200 上行（只用已收盘 4h）；
- 1h 结构 `HH+HL`，腿长 2–12 ATR，回撤深度 38.2%–61.8%，未跌破腿低；
- 命中的第一根 1h 收盘入场，止损 `entry - 1.5 ATR`，目标 `leg_high + 1×腿长`。

```bash
uv run python -m chart_pattern_recognition.evaluation.zone_entry_report
```

写 `evidence/zone_entry.json`。扩展窗口后（8 品种 1h+4h，2018-01 ~ 2026-10）：

| n | 胜率 | 均值净 R | 中位 R | 95% CI | train / holdout | 品种为正 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 121 | 26.4% | -0.042 | -1.036 | [-0.347, +0.256] | +0.041 / -0.231 | 3/8 | `REJECTED` |

2023–2026 的 105 笔均值为 +0.141，扩到 2018 后变成 -0.042，并进入 kill list。
这说明 H3 的“纯趋势 + 回调区间入场”仍然没有跨窗口正期望；R:R 中位数 2.59、
86% 的样本 R:R ≥2，但胜率只有 26%，2.6R 的盈亏比不足以覆盖低胜率。
**R:R > 2 不是充分条件。**

## 交易台（P0 模拟盘）

在图表终端内接入受控执行层。P0 只支持本地模拟账户与币安 USDT-M 永续，
不接实盘/测试网。`./start.sh`（默认全部服务）会同时拉起 API、两端前端与交易运行时；
手动启动方式如下：

```bash
# 1) 研究/图表服务（交易账本只读 + commands 写入）
uv run uvicorn chart_pattern_recognition.server.app:app --port 8000

# 2) 前端
cd frontends/chart && npm run dev

# 3) 交易运行时（交易账本唯一写者，另开一个终端）
uv run cpr trader run
```

使用流程：

1. 图表顶栏点击「交易」，在交易台创建模拟账户（初始 USDT）。
2. 图表交易对输入 `BTCUSDT.P`（USDT-M 永续），周期可选 Binance 全部周期
   （1m/3m/5m/15m/30m/1h/2h/4h/6h/8h/12h/1d/3d/1w/1M）。
3. 在交易台选择策略、周期与单次名义，点击「在当前标的创建运行」。
4. 运行器每个已收盘 bar 用完整缓存历史重跑
   `strategy.signals + run_backtest`，把最后一根的目标持仓状态落到模拟账户；
   持仓、订单与权益在交易台查看。主图用圆标显示订单：多单绿色 `B`、空单红色 `S`
   （文字在圆内），平仓同色 `C`，未平仓琥珀色 `H`（holding）；每个运行行右上角的
   「图表」开关控制该实例是否显示，标记只画在当前标的的 K 线上。
5. 点击运行行的「详情」查看配置、持仓、订单、权益曲线与命令历史。

`pause` / `resume` / `close_all` 由交易运行时消费；运行时离线时命令会排队，
交易台顶部会提示「交易运行时离线」，启动 `uv run cpr trader run` 后自动执行。

P0 口径：

- 账户：`paper`，1x，USDT-M；同一账户同一标的只允许一个活跃运行；
- 周期：`SUPPORTED_INTERVALS` 全部周期；不支持 `requires_htf=True` 的策略；
- 成交：市价、bar 级，单边手续费 + 滑点，默认 14bp 往返；
- 暂不支持：实盘/测试网、资金费、强平、杠杆 > 1、挂单簿与部分成交。

主要 API：

| 方法 | 端点 | 说明 |
| --- | --- | --- |
| GET | `/api/trading/overview` | 账户/运行/活跃持仓/最近订单 |
| GET/POST | `/api/trading/accounts` | 账户列表 / 创建模拟账户 |
| GET/POST | `/api/trading/runs` | 运行列表 / 创建运行 |
| POST | `/api/trading/runs/{id}/commands` | pause / resume / close_all |
| POST | `/api/trading/accounts/{id}/kill-switch` | 账户全平并暂停 |
| GET | `/api/trading/positions` `/orders` `/equity` `/commands` | 账本查询 |

账本路径 `.data/trading/trading.db`（WAL）。研究服务只读账本，控制动作只写
`commands`；交易运行时是订单、成交、持仓与权益的唯一写者。

## 验证

```bash
uv run pytest
uv run pyright
uv run ruff check .

cd frontends/chart
npm run typecheck
npm run build
```

## 目录

```
src/chart_pattern_recognition/
  core/              # 指标/结构底座：alpha_trend_indicator、zigzag、atr、patterns、entries、exits …
  pipelines/         # 数据管道：pull、jobs、convergence_jobs、pipeline、data_probe
  analysis/          # 快照 / setup / 假设 / paper 卡 / 监控 / 回放 / 日志
  market/  strategy/  trading/  derivatives/  review/  replay/  arena/
  research/          # 研究基建：evidence / ledger / stats / 前向台账（被策略与 jobs 依赖）
  evaluation/        # 一次性评估脚本与报告 CLI（不进入运行路径）
    _archive/        # 不被引用的历史评估脚本
  server/            # FastAPI + Binance 客户端 + studies/研究面只读 API
  cli/               # 命令行入口（cpr）
frontends/chart/     # Vite + TypeScript：图表终端（指标/策略叠加）
frontends/arena/     # Vite + TypeScript：AI 股神竞技场前端
tests/               # zigzag、形态、入场、出场、setup 与 API 测试（不触网）
evidence/            # 统一证据 JSON + trials.jsonl 台账（审计台账唯一出口）
reports/             # 研究产出报告（按主题分目录）
.memory/             # 架构、领域模型、编码设计、预注册与结论（审计文档）
ops/                 # 部署附属：docker/nginx.conf、cloudflare 收集器
archive/             # 一次性历史：demos、migrations、paper_demo、money_report
```
