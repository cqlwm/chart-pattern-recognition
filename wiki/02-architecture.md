# 02 · 整体架构

## 1. 分层模型

项目用 `L*` 编号标记层级，编号越高越靠近展示/执行，依赖只允许**从高到低**。

| 层级 | 职责 | 主要实现 | 是否落盘 |
| --- | --- | --- | --- |
| L0 输入 | OHLCV 行情（high/low/close/volume 必填，时间可选） | 调用方 `pandas.DataFrame` | 磁盘 parquet |
| L0.1 数据探测 | 只读探测 Binance 衍生品端点可用性 | [data_probe.py](../chart_pattern_recognition/data_probe.py) | 可选 JSON |
| L1 指标 | 波动率自适应趋势线与方向状态 | [alpha_trend_indicator.py](../chart_pattern_recognition/alpha_trend_indicator.py) | 否 |
| L2 信号 | 现有策略的信号 + 持仓状态机 | [strategy/](../chart_pattern_recognition/strategy/) | 回测不落盘；交易落 SQLite |
| L3 结构 | 趋势段 → Zigzag 折点 | [zigzag.py](../chart_pattern_recognition/zigzag.py) | 否 |
| L3.5b 结构事实 | 原始笔、三笔结构、SMC、FVG、流动性等 | [analysis/](../chart_pattern_recognition/analysis/) | 否 |
| L3.7 趋势 K 线 | 方向段 → 单根 OHLCV | [trend_bars.py](../chart_pattern_recognition/trend_bars.py) | 否 |
| L4.0 评估 | 段 → Episode（三重屏障、MFE/MAE、regime） | [evaluation/episodes.py](../chart_pattern_recognition/evaluation/episodes.py) | 样本/证据 |
| L4a 规则形态 | 折点 + ATR + 收盘价的确定性几何谓词 | [patterns.py](../chart_pattern_recognition/patterns.py) | 否 |
| L4b 相似性 | 结构窗口 → kNN（**规划中，未实现**） | — | — |
| L4c 交易计划 | 入场变体、结构止损、分层止盈、成交模拟 | [entries.py](../chart_pattern_recognition/entries.py)、[exits.py](../chart_pattern_recognition/exits.py) | 否 |
| L4.5 分析与决策 | as-of 快照、Setup、指导、假设、paper 卡、决策日志 | [analysis/](../chart_pattern_recognition/analysis/) | 决策日志 JSONL |
| L4.5c 证据 | setup 样本、基线、CI/置换/FDR、kill list | [evaluation/](../chart_pattern_recognition/evaluation/) | `evidence/` |
| L4.6 回放审计 | 未来污染验证 as-of 不变性 | [analysis/invariance.py](../chart_pattern_recognition/analysis/invariance.py) | 否 |
| L4.7 策略回测 | 策略注册表 + 统一撮合 + 统计 | [strategy/](../chart_pattern_recognition/strategy/) | 台账（仅 holdout） |
| L4.8 审计 | 案件、产物指纹、校验、人工审计 | [evaluation/manifest.py](../chart_pattern_recognition/evaluation/manifest.py)、[server/audit.py](../chart_pattern_recognition/server/audit.py) | `evidence/manifests/` |
| L4.9 复盘台 | 外部仓位 → 逐笔指标与标注 | [review/](../chart_pattern_recognition/review/) | `.data/review/` |
| L4.10 逐根回放 | 市场视图 + 持仓视图 → 逐帧 | [replay/](../chart_pattern_recognition/replay/) | 否（会话在内存） |
| L5 展示 | 行情获取、HTTP API、图表页面 | [server/](../chart_pattern_recognition/server/)、[web/](../web/) | 缓存 |
| L5.1 CLI | 只读命令行 | [cli/](../chart_pattern_recognition/cli/) | 仅 `data fetch` 补缓存 |
| L6 交易执行 | paper 账户、账本、撮合、closed-bar 运行时 | [trading/](../chart_pattern_recognition/trading/) | SQLite |

> L3.5（量化腿 `legs.py`）与 L3.6（相似性编码 `structure.py`）在 `.memory` 中仍标注“规划中”，
> 当前代码库**没有**这两个文件。L4b 同理。阅读 `analysis/market_structure.py` 时不要把
> MSF 的“原始笔/三笔结构”与规划中的量化腿混淆。
>
> 早期 L2“信号层”已并入 `strategy/`：策略只产出 `SignalFrame`，持仓/撮合在
> `strategy/engine.py`。因此本表中 L2 与 L4.7 指向同一个包，不是两套实现。

---

## 2. 依赖方向

### 2.1 核心规则

```text
web ──HTTP──► server ──► strategy ──► evaluation
                 │            │            │
                 │            └──► analysis│
                 ▼                         │
              patterns ◄── zigzag ◄── alpha_trend_indicator
                 │            │
                 ▼            ▼
              entries ──► exits

cli ──► server(数据层) / analysis / patterns / strategy(只读)
trading ──► strategy(契约/引擎) + server(行情 feed)
```

硬性约束（源码 `.memory/01-system-architecture.md` 与 import 实际检查）：

| 规则 | 说明 |
| --- | --- |
| L1 不得 import `zigzag` | 指标层保持单向：`zigzag` 依赖指标，指标不依赖结构；`strategy/`（L4.7）可只读依赖 `zigzag` / `analysis/` |
| L1–L3.6 不得 import L4 与 `server` | 结构层不反向依赖评估/展示 |
| `analysis/` 不得被 L1–L4c 依赖，且不得 import `server/` | 分析层是叶子之上的事实层 |
| `patterns.py` 只依赖 `zigzag` 值对象、numpy、标准库 | 不 import `evaluation` / `server` |
| `exits.py` 不 import `server` / `evaluation` | 成交模拟保持纯函数 |
| `strategy/` 不得 import `server/` | 回测行情由 `strategy/data.py` 直接读 parquet |
| `server/app.py` 单向依赖 `strategy/` | API 适配层，不反向污染策略 |
| `cli/` 可 import `server` 数据层与只读 API | CLI 不写 `evidence/`、不追加台账 |
| `evaluation/history.py` 可 import `server.binance` | 唯一跨层例外，复用行情客户端 |
| `strategy/data.py` 可 import `server.klines_store.continuous_start` | 复用“空洞后移起点”纯函数 |

### 2.2 典型 import 链

```text
server/app.py
 ├─ server/quotes.py ──► server/klines_store.py ──► server/binance.py
 ├─ analysis/snapshot.py ──► zigzag.py ──► alpha_trend_indicator.py
 │                        └─► patterns.py
 ├─ analysis/guidance.py ──► analysis/snapshot.py
 ├─ strategy/service.py ──► strategy/{registry,engine,data,stats}.py
 │                        └─► evaluation/{ledger,evidence}.py
 ├─ server/studies.py ──► zigzag.py + analysis/trend_channel.py
 ├─ server/replay.py ──► replay/{session,trader}.py
 └─ server/trading.py ──► trading/{ledger,service}.py
```

`strategy/engine.py` 只依赖 `strategy/contracts.py` 与 numpy/pandas，是**唯一一份持仓状态机**；
所有策略只负责产出布尔信号数组，不复制撮合逻辑。

---

## 3. 运行时拓扑

### 3.1 本地开发（`./start.sh`）

```text
┌─────────────────────────────────────────────────────────────┐
│ 浏览器 http://127.0.0.1:5173                                │
│   Vite dev server ──/api 代理──► 127.0.0.1:8000             │
└───────────────┬─────────────────────────────────────────────┘
                │
┌───────────────▼──────────────┐     ┌────────────────────────┐
│ [back] uvicorn               │     │ [trader] cpr trader run│
│  FastAPI 8000                │     │  交易账本唯一写者      │
│  行情/图表/回测/交易只读 API │     │  .data/trading/*.db    │
└──────────────┬───────────────┘     └───────────┬────────────┘
               │ 只写 commands / accounts        │ 写 orders/fills/positions/equity
               └──────────────┬──────────────────┘
                              ▼
                     .data/trading/trading.db
```

- `start.sh` 为每个服务建立独立进程组；任一退出则全部回收。
- 后端 `--reload`；前端 `npm run dev`；交易运行时无热更新。
- 首次运行自动 `npm install`；`uv run` 自动同步 Python 依赖。

源码：[start.sh](../start.sh)

### 3.2 Docker（`./start.sh --docker`）

```text
┌──────────────────────────┐        ┌──────────────────────────┐
│ app 容器                 │        │ web 容器                 │
│  entrypoint.sh           │        │  nginx :80               │
│   ├─ uvicorn :8000       │◄───────┤  /api/ → app:8000        │
│   └─ cpr trader run      │        │  /     → dist/           │
└──────────┬───────────────┘        └──────────────────────────┘
           │ bind mount
     ./.data:/app/.data
     ./evidence:/app/evidence
```

- 前端在构建阶段由 `node:24-alpine` 产出静态文件，运行阶段由 nginx 托管。
- `app` 健康检查 `GET /api/strategies`，`web` 依赖 `service_healthy`。
- 容器内 API 与交易运行时同容器但独立进程；账本仍只有交易运行时写入。

源码：[Dockerfile](../Dockerfile)、[docker-compose.yml](../docker-compose.yml)、
[docker/entrypoint.sh](../docker/entrypoint.sh)、[docker/nginx.conf](../docker/nginx.conf)

---

## 4. 数据流

### 4.1 图表请求

```text
GET /api/chart?market=spot&symbol=BTCUSDT&interval=1h&limit=500
  │
  ├─ server/quotes.load_ohlcv
  │    ├─ 内存 TTL 缓存（10s，单飞）
  │    ├─ 磁盘 parquet（只含已收盘）+ 缺口检测
  │    └─ Binance 补拉（尾部 2 根 / 缺口分页）
  │
  ├─ alpha_trend_indicator(df)            → alpha_value/trend/is_breakout
  ├─ zigzag_indicator(df)                 → pivots + zigzag 列
  ├─ atr_series / ema_series              → ATR / EMA200
  ├─ detect_patterns(pivots, atr, close)  → PatternMatch[]
  ├─ detect_structure_events(swings)      → BOS/CHoCH
  ├─ dealing_range + build_liquidity_pools
  └─ trend_speed(pivots)                  → 通道斜率/宽度
  ▼
ChartResponse（bars/pivots/patterns/smc/trend_speed）
```

绘图数据与指标实例数据分离：`/api/chart` 只返回全局默认折点与形态；
AlphaTrend / Zigzag / 趋势通道 / 结构健康度的**实例参数**由 `POST /api/studies` 计算。

### 4.2 as-of 决策

```text
GET /api/analysis
  └─ snapshot_from_frame(df, symbol, interval, as_of_index=len-2)
        ├─ prepare_inputs：指标/折点/形态
        ├─ build_snapshot：只保留 confirmed + confirm_index <= as_of
        └─ build_guidance：恒 no_trade + 理由 + 情景
             ▼
      AnalysisResponse(snapshot + guidance)
```

`snapshot_to_dict` 是稳定序列化，`snapshot_hash` 对其规范 JSON 取 SHA-256。
`analysis/invariance.py` 会把 as-of 之后的 K 线替换为极端值，要求快照逐字段不变。

### 4.3 策略回测

```text
POST /api/backtest
  └─ strategy/service.run_query
        ├─ registry.get_strategy + resolve_params
        ├─ server/quotes 加载与图表同一份 frame（CLI 则读 strategy/data.py 的 parquet）
        ├─ 70/30 切分（train/holdout/full）
        ├─ strategy.signals(frame, params, htf)
        ├─ engine.run_backtest(frame, signals, instrument, cost)
        ├─ stats.summarize_trades + equity_curve
        ├─ classify_strategy → EvidenceTier
        └─ 仅 holdout：TrialLedger.append(TrialRecord)
             ▼
      BacktestResponse(metrics/equity/trades/open_positions/ledger/tier/warnings)
```

### 4.4 模拟交易

```text
POST /api/trading/runs             → 写 strategy_runs（API 允许）
POST /api/trading/runs/{id}/commands → 写 commands（API 允许）
                 │
                 ▼
cpr trader run（唯一写者）
  tick()
    ├─ claim_pending_commands → pause/resume/close_all/kill_switch
    └─ 对每个 running run：
          QuotesFeed.closed_bars → strategy.signals + run_backtest
          → 最后一根目标持仓 vs 当前账本持仓
          → PaperBroker.open_position / close_position
          → record_execution（订单/成交/持仓/余额原子写入）
          → append_equity + heartbeat
```

### 4.5 研究流水线

```text
evaluation/xxx_report.py（离线 CLI）
  ├─ 读 .data/klines/**/*.parquet
  ├─ 生成事件（analysis/* 或 patterns.py）
  ├─ 屏障模拟 / Episode / 对照组
  ├─ evaluation/stats.py（bootstrap、置换、lift）
  ├─ evaluation/setup_registry.py（Tier + BH-FDR）
  ├─ 写 evidence/xxx.json + evidence/samples/*.jsonl
  └─ 追加 evidence/trials.jsonl（distinct spec_hash 计 M）
```

---

## 5. 关键架构决策

### 5.1 as-of 与因果性

- 任何“当时能看到什么”的判断使用 `confirm_index` / `settled_index`，不使用极值 `index`。
- 快照只收已确认折点与已确认形态；forming 值可能被未来 K 线改写。
- 回放市场视图对整段行情只做一次 `prepare_inputs`，每帧只做可见性过滤；
  与原位截断重算逐位一致（由 `tests/test_snapshot_replay.py` 守门）。

### 5.2 唯一状态机

- 回测/回放/实盘共用一个 `BacktestStepper`：
  `run_backtest` 是把它跑到底；`ReplayTrader` 是薄壳；交易运行时也调用 `run_backtest`。
- 新增策略只实现 `Strategy.signals` 并登记 `_BUILTINS`，不改引擎、不改 API。

### 5.3 保守成交假设

- 同根同时触及止损与止盈 → 按**止损**成交（无分笔数据）。
- 屏障按屏障价成交（乐观），用 MFE/MAE 观察偏差。
- 入场根不判屏障；限价成交根不判屏障。
- 到期根先判止损/止盈，未触发按收盘超时。
- 帧末未平仓：`DROP` 丢弃统计但返回持仓用于展示；`MARK_OPEN` 按最后收盘结算并标记 `OPEN`。

### 5.4 单写者与幂等

- 交易账本只有一个写者（运行时）；API 只写 `accounts` / `commands`。
- 命令 `idempotency_key` 唯一索引；`claim_pending_commands` 原子认领。
- 运行时按 `last_bar_time` 幂等跳过同一根已收盘 K 线。
- 台账 `TrialRecord.trial_id = hash(spec_hash + data_end)`，重复写入跳过。

### 5.5 缓存与限流

- 行情内存缓存 10 秒 TTL + 单飞；并发同 key 只打一次上游。
- 磁盘只存已收盘 K 线；按相邻时间间距检测缺口；头部空洞核实一次后记录 `earliest_verified`。
- 连接保活每 4 秒 ping 活跃市场，5 分钟无请求自动停止。
- `/api/chart` 单次最多 50,000 根；闭区间请求最多 5,000 根；`limit` 50–1,000。

### 5.6 错误处理

- 领域异常：`StrategyError`、`TradingError(code, message)`、`CliError(code)`、`ReplaySessionNotFound`。
- API 映射：未知策略/语料 404；Holdout/预算/状态冲突 409；参数/区间非法 422；上游失败 502。
- 交易运行时单 run 失败不终止进程；连续 3 次失败或永久错误 → `RunStatus.ERROR`。
- CLI 统一在 `app.main` 捕获，退出码 0/1/2/3/4。

### 5.7 为什么不把指标计算放前端

- 前端只做展示层 EMA/成交量与几何绘制；AlphaTrend/Zigzag/形态/回测都在 Python 侧完成。
- 保证图表、回测、证据、CLI 看到的是同一份实现与同一帧数据。

---

## 6. 模块协作示例：一次“看图 → 回测 → 研究”

1. 用户输入 `BTCUSDT.P`，前端解析为 `{market:"usdm", symbol:"BTCUSDT"}`。
2. `/api/chart` 返回 K 线、折点、形态、SMC、趋势速度。
3. 用户添加 AlphaTrend(20,2) 实例 → `POST /api/studies` 返回对应数据集。
4. 用户选择 `alpha_breakout_flip` → `POST /api/backtest`：
   - 默认 `segment=full`，只展示、不写台账，带 warning；
   - 切到 `holdout` 需 `acknowledge_holdout=true`，消费一次并写 `TrialRecord`。
5. 结果抽屉展示指标、权益曲线、交易清单；「研究记录」页签读 `/api/research/trials`。
6. 离线脚本 `evaluation/setup_report.py` 生成证据与样本；`/api/research/*` 只读展示。
7. 审计：`POST /api/audit/cases/{id}/freeze` 冻结 manifest；`verify` 只重算哈希。

---

## 7. 扩展点

| 想扩展 | 应该改哪里 | 不应该改哪里 |
| --- | --- | --- |
| 新指标 | 新增叶子模块 + `/api/studies` 的 `StudyKind` + 前端 `INDICATORS` | 不要把指标塞进 `zigzag.py` |
| 新形态 | `patterns.py` 的 matcher + `PatternKind` + `PATTERN_NAMES` | 不要在策略里重复几何判断 |
| 新结构事实 | `analysis/` 新模块，纯函数、ATR 由调用方传入 | 不要 import `evaluation` / `server` |
| 新策略 | `strategy/builtins/` + 登记 `_BUILTINS` | 不要复制撮合逻辑 |
| 新证据报告 | `evaluation/*_report.py`，复用 `stats/evidence/ledger` | 不要手工填 Tier |
| 新交易场所 | `trading/` 新增 Broker 实现 + 枚举 | 不要让 API 直接写订单/持仓 |
| 新前端面板 | `web/src/` 独立模块 + `main.ts` 接线 | 不要把业务计算放 DOM 事件里 |

下一章：[领域模型](03-domain-model.md)
