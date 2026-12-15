# 07 · HTTP 服务与 API

后端是一个 FastAPI 应用：`chart_pattern_recognition.server.app:app`。
它负责行情读取、指标/形态/快照计算、策略回测、回放会话、研究/审计/复盘/交易只读接口。
**页面不直接访问 Binance**，所有计算都在 Python 侧完成。

---

## 1. 应用装配

[server/app.py:180](../chart_pattern_recognition/server/app.py#L180-L189)

```python
app = FastAPI(title="Chart Pattern Recognition API", version="0.1.0", lifespan=_lifespan)
app.include_router(audit_router)    # /api/audit
app.include_router(review_router)   # /api/review
app.include_router(trading_router)  # /api/trading
```

- `lifespan` 启动时开启 Binance 连接保活，关闭时停止保活并关闭共享 HTTP 客户端。
- 没有 CORS 中间件：开发由 Vite 代理 `/api`，生产由 nginx 反代。
- 没有静态文件托管：前端独立构建/托管。
- 路由处理器只做参数校验、调用领域函数、DTO 转换；业务逻辑在 `analysis/`、`strategy/`、
  `evaluation/`、`trading/`。

### 1.1 启动命令

```bash
uv run uvicorn chart_pattern_recognition.server.app:app --reload --port 8000
```

---

## 2. 端点总表（30 个）

### 2.1 主路由（9）

| 方法 | 路径 | 处理器 | 用途 |
| --- | --- | --- | --- |
| GET | `/api/chart` | `get_chart` | K 线 + 折点 + 形态 + SMC + 趋势速度 |
| GET | `/api/trend-bars` | `get_trend_bars` | 趋势 K 线（横轴为段序号） |
| POST | `/api/studies` | `post_studies` | 批量指标实例数据 |
| GET | `/api/analysis` | `get_analysis` | as-of 快照 + P1 指导 |
| GET | `/api/strategies` | `get_strategies` | 策略注册表与参数元数据 |
| POST | `/api/backtest` | `post_backtest` | 跑一次回测 |
| POST | `/api/replay/session` | `post_replay_session` | 创建逐根回放会话 |
| POST | `/api/replay/step` | `post_replay_step` | 推进回放 |
| DELETE | `/api/replay/session/{session_id}` | `delete_replay` | 结束会话 |

### 2.2 审计（5）

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/audit/cases` | 案件列表：指纹、最近审计、是否过期 |
| GET | `/api/audit/cases/{case_id}` | 单案件：声明、当前 manifest、审计历史 |
| POST | `/api/audit/cases/{case_id}/freeze` | 冻结代码/数据/产物 |
| POST | `/api/audit/cases/{case_id}/verify` | 只重算哈希并比对 |
| POST | `/api/audit/cases/{case_id}/reviews` | 追加人工审计 |

### 2.3 复盘（4）

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/review/datasets` | 数据集列表 |
| GET | `/api/review/datasets/{dataset_id}/trades` | 交易队列 |
| GET | `/api/review/datasets/{dataset_id}/trades/{trade_id}/metrics` | 单笔指标（可指定 `interval`） |
| POST | `/api/review/datasets/{dataset_id}/annotations` | 保存人工标注 |

### 2.4 交易（12）

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/trading/accounts` | 账户列表（含可用保证金/权益） |
| POST | `/api/trading/accounts` | 创建模拟账户 |
| GET | `/api/trading/runs` | 运行列表（`online` 由心跳推导） |
| POST | `/api/trading/runs` | 创建运行 |
| POST | `/api/trading/runs/{run_id}/commands` | pause / resume / close_all |
| POST | `/api/trading/accounts/{account_id}/kill-switch` | 账户级全平并暂停 |
| GET | `/api/trading/positions` | 持仓（`active=true` 只看未平仓） |
| GET | `/api/trading/orders` | 订单流水（含拒单） |
| GET | `/api/trading/equity` | 权益曲线 |
| GET | `/api/trading/commands` | 命令审计 |
| GET | `/api/trading/overview` | 交易台首屏聚合 |
| GET | `/api/trading/health` | 账本是否存在、在线运行数 |

> 交易路由的实际周期校验是 `SUPPORTED_INTERVALS` 全部周期（见
> [trading/service.py:87](../chart_pattern_recognition/trading/service.py#L87-L98)）。
> 路由 docstring 中“只允许 1h/4h”是旧描述，以 service 代码与 README 为准。

---

## 3. 核心端点语义

### 3.1 `GET /api/chart`

[app.py:252](../chart_pattern_recognition/server/app.py#L252-L297)

| 参数 | 约束 | 默认 |
| --- | --- | --- |
| `market` | **必填** `spot` / `usdm` | — |
| `symbol` | 5–20 位官方 symbol | `BTCUSDT` |
| `interval` | `SUPPORTED_INTERVALS` | `1h` |
| `limit` | 50–1000 | 500 |
| `start` | epoch 秒；单独给出时忽略 `limit`，覆盖 `[start, 最新]`，上限 50,000 根 | — |
| `end` | 必须与 `start` 一起；闭区间，最多 5,000 根 | — |
| `pattern_min_score` | 0–1 | `0.45` |

响应 `ChartResponse`：

```text
symbol / interval / market
bars: Bar[]                        # time, open, high, low, close, volume
pivots: Pivot[]                    # 全局 period=8, atr_multiple=1.0
patterns: Pattern[]                # 含 points/guides/status/score
smc: SmcDTO                        # structure/dealing_range/liquidity/as_of_time
trend_speed: TrendSpeedDTO | null
stale / last_bar_time / data_age_seconds / warning
```

注意：

- 不接受 `.P` 别名；缺 `market` / `futures` / `coinm` → 422。
- 服务端以倒数第二根 K 线为已收盘边界；突破只认收盘。
- 指标实例数据不在这里返回，由 `/api/studies` 计算。
- 当前 `ChartResponse` 不含 `signals` 字段；`README.md` 中的 `signals` 示例是历史版本，
  以 `server/schemas.py` 的模型为准。

### 3.2 `GET /api/trend-bars`

| 参数 | 约束 |
| --- | --- |
| `market/symbol/interval/limit` | 同上 |
| `atr_period` | 2–200，默认 8 |
| `atr_multiple` | 0.1–10，默认 1.0 |

响应 `TrendBarsResponse`：`bars: TrendBarDTO[]`，横轴是段序号，时间只作元数据；
最后一段 `is_complete=false`。

### 3.3 `POST /api/studies`

[schemas.py:271](../chart_pattern_recognition/server/schemas.py#L271-L283)

```json
{
  "market": "spot",
  "symbol": "BTCUSDT",
  "interval": "1h",
  "limit": 1000,
  "studies": [
    {"kind": "alpha_trend", "period": 8, "atr_multiple": 1.0},
    {"kind": "zigzag", "period": 20, "atr_multiple": 2.0},
    {"kind": "trend_channel", "period": 8, "atr_multiple": 1.0},
    {"kind": "structure_health", "period": 8, "atr_multiple": 1.0}
  ]
}
```

- 最多 32 个 study。
- `period` 2–200，`atr_multiple` 0.1–10。
- 同一 `(period, atr_multiple)` 只算一次，不同 `kind` 共享。
- 响应包含 `window`（`first_time/last_time/bars/settled_time`），前端必须与 chart bars 对齐。

### 3.4 `GET /api/analysis`

参数同 `/api/chart`（无 `start/end`）。

响应：

```text
snapshot: MarketSnapshotDTO   # regime/structure/levels/patterns/quality
guidance: GuidanceDTO         # action 恒 no_trade + reasons + scenarios
```

- 只读，不写决策日志。
- 只含已确认折点与已确认形态。
- `action` 恒为 `no_trade`；不返回 entry/stop/target/size。

### 3.5 `POST /api/backtest`

[schemas.py:754](../chart_pattern_recognition/server/schemas.py#L754-L777)

```json
{
  "strategy_id": "alpha_breakout_flip",
  "symbol": "BTCUSDT",
  "market": "usdm",
  "interval": "1h",
  "params": {"invert": 0},
  "bars": 5000,
  "segment": "full",
  "start": null,
  "end": null,
  "marker_start": null,
  "marker_end": null,
  "acknowledge_holdout": false,
  "fee": 0.0005,
  "slippage": 0.0002
}
```

- `bars` 默认 5000；`start/end` 给出时按闭区间读取并忽略 `bars`。
- `segment`：`full` / `train` / `holdout`。
- `acknowledge_holdout` 必须为 true 才能跑 holdout。
- `marker_start/end` 只影响图表标注，不影响统计窗口。
- 响应 `BacktestResponse`：`window/metrics/equity/trades/open_positions/trades_truncated/ledger/tier/tier_reason/warnings/account`。

错误映射：

| 情况 | 状态码 |
| --- | --- |
| 未知策略 / 语料缺失 | 404 |
| Holdout 未确认 / spec 已消费 / 预算耗尽 | 409 |
| 参数非法 / 值错误 | 422 |
| Binance 上游失败 | 502 |

### 3.6 回放

创建：

```json
{
  "symbol": "BTCUSDT",
  "market": "usdm",
  "interval": "1h",
  "mode": "manual",          // manual | strategy
  "strategy_id": null,
  "params": {},
  "account_notional": 10000,
  "bars": 5000,
  "start": null,
  "end": null,
  "fee": 0.0005,
  "slippage": 0.0002
}
```

- `manual` 不能带 `strategy_id`；`strategy` 必须带。
- 会话存内存，`ReplaySessionStore` 有容量上限与 TTL。
- 推进：给 `index` 则前进到该根（不能回退），否则推进一根并应用 `manual`。
- 手动动作：`open_long/open_short/close_long/close_short/close_all/set_stop/set_target`。
- 每帧返回 `snapshot + account`（持仓、开平仓、已实现/未实现/权益）。

### 3.7 研究

| 端点 | 读取 | 说明 |
| --- | --- | --- |
| `/api/research/strategies` | `evidence/*.json` + `trials.jsonl` | 策略 + `derive_status` 标签 |
| `/api/research/overview` | 同上 | Tier 计数、全局 M、family 预算 |
| `/api/research/trials` | `trials.jsonl` | 台账；`m_global` 是 FDR 应使用的 M |

只读，不写文件。

### 3.8 审计 / 复盘 / 交易

- 审计：见 [06 §8](06-research-evaluation.md#8-审计l48)；freeze/reviews 是 append-only 写，
  verify 是 hash-only 读。
- 复盘：`server/review.py` 通过模块级 `ReviewService` 注入；测试可直接替换，不触网。
- 交易：API 只写 `accounts` / `commands`；订单/成交/持仓/权益由运行时写。

---

## 4. 行情数据层

### 4.1 读取顺序

[server/quotes.py:1](../chart_pattern_recognition/server/quotes.py#L1-L20)

```text
内存 TTL 缓存（10s，单飞）
   ↓ miss
磁盘 parquet（只含已收盘）
   ↓ 缺口
Binance 补齐（尾部 2 根 / 缺口分页）
```

- 同 key 并发请求共用一次上游调用。
- 拉取失败不写缓存，下次立即重试。
- 稳态下每次只拉 2 根尾部（最后一根已收盘 + 当前未收盘）。
- 交易所确认无数据的历史空洞补拉为空 → 窗口起点后移到最后一个空洞之后，不合成数据。

### 4.2 磁盘布局

[server/klines_store.py](../chart_pattern_recognition/server/klines_store.py)

```text
.data/klines/{market}/{symbol}_{interval}.parquet
.data/klines/{market}/{symbol}_{interval}.meta.json   # earliest_verified
```

- 只存已收盘 K 线（`open_time + interval_sec <= now`）。
- 月线文件名 `1month`。
- 覆盖判断不是简单 `[min,max]`，而是按相邻 `time` 间距扫描中间缺口。
- 头部缺口记录 `earliest_verified`，避免每次请求白发空页。
- `session()` 对同一 key 的“读覆盖 → 补拉 → 写回”串行化。
- 写入时丢弃未收盘行，保留最新 `max_bars` 根。

### 4.3 Binance 客户端

[server/binance.py](../chart_pattern_recognition/server/binance.py)

- 现货 `/api/v3/klines`，U 本位 `/fapi/v1/klines`；无需 API Key。
- 网络错误、非 JSON、字段不足、空数组统一收敛为 `BinanceError`。
- 交易对不存在（code -1121）抛 `UnknownSymbolError`。
- 共享 `httpx.Client`；连接保活每 4 秒 ping 活跃市场，5 分钟无请求停止。

### 4.4 缓存与保活

| 模块 | 作用 |
| --- | --- |
| [cache.py](../chart_pattern_recognition/server/cache.py) | 线程安全 TTL 缓存 + 单飞语义 |
| [keepalive.py](../chart_pattern_recognition/server/keepalive.py) | 活跃期内 ping，避免 TCP/TLS 被回收 |

---

## 5. DTO 组织

[server/schemas.py](../chart_pattern_recognition/server/schemas.py) 约 90 个 Pydantic 模型，
与 `web/src/types.ts` 一一对应。

| 分组 | 代表模型 |
| --- | --- |
| 图表 | `Bar`、`Pivot`、`Pattern`、`SmcDTO`、`TrendSpeedDTO`、`ChartResponse` |
| 趋势 K 线 | `TrendBarDTO`、`TrendBarsResponse` |
| studies | `StudiesRequest`、`AlphaTrendStudyDTO`、`ZigzagStudyDTO`、`TrendChannelStudyDTO`、`StructureHealthStudyDTO`、`StudiesResponse` |
| 分析 | `MarketSnapshotDTO`、`GuidanceDTO`、`AnalysisResponse` |
| 策略 | `StrategyRowDTO`、`StrategyListResponse`、`StrategyParamDTO` |
| 回测 | `BacktestRequest`、`BacktestStatsDTO`、`BacktestTradeDTO`、`BacktestResponse`、`LedgerStatusDTO` |
| 研究 | `StrategyDeskResponse`、`ResearchOverviewResponse`、`ResearchTrialsResponse` |
| 审计 | `AuditCaseSummaryDTO`、`AuditFreezeResponse`、`AuditVerifyResponse`、`AuditReviewRequest` |
| 复盘 | `ReviewDatasetDTO`、`ReviewTradeDTO`、`ReviewMetricsDTO`、`ReviewAnnotationRequest` |

交易 DTO 独立在 [server/trading_schemas.py](../chart_pattern_recognition/server/trading_schemas.py)，
回放 DTO 在 [server/replay_schemas.py](../chart_pattern_recognition/server/replay_schemas.py)。
所有请求模型 `extra="forbid"`，未知字段直接 422。

---

## 6. 错误处理与状态码

| 场景 | 状态码 | 抛出点 |
| --- | --- | --- |
| 参数/窗口非法、未知字段 | 422 | Pydantic / `_validate_interval` / `_validate_range` |
| 未知策略、语料缺失、回放会话不存在 | 404 | `UnknownStrategyError` / `CorpusNotFoundError` / `ReplaySessionNotFound` |
| Holdout 未确认、spec 已消费、预算耗尽 | 409 | `HoldoutRejectedError` / `LedgerBudgetExceeded` |
| 交易状态冲突（账户归档、重复持仓、运行状态） | 409 | `TradingConflict` |
| 交易参数非法 | 422 | `TradingValidationError` |
| Binance 上游失败 | 502 | `BinanceError` |
| 审计案件被 blocked | 409 | `BlockedCaseError` |

`GET /api/chart` 等的 `market` 缺失或非法由 FastAPI 返回 422；`market=coinm` 由
`Instrument.require_supported()` 拒绝。

---

## 7. 并发与性能

| 约束 | 值/机制 |
| --- | --- |
| 图表单次最大根数 | 50,000 |
| 闭区间请求最大根数 | 5,000 |
| `limit` 范围 | 50–1,000 |
| studies 数量 | ≤ 32 |
| 行情内存缓存 TTL | 10 秒 |
| 回放会话 | 内存表 + TTL/容量上限 |
| 回测交易返回 | 最近 2,000 笔 |
| 权益曲线 | 最多 300 点（策略层） |
| nginx 读超时 | 300 秒（回测/大窗口） |

---

## 8. 扩展 API 的步骤

1. 在 `server/schemas.py`（或独立 `*_schemas.py`）定义请求/响应 DTO。
2. 在对应 router 写薄处理器，只做参数转换与领域调用。
3. 领域逻辑放 `analysis/` / `strategy/` / `evaluation/` / `trading/`，不要在路由里算指标。
4. 补 `tests/test_server*.py` 或 `test_*_api.py`，用 `TestClient` + 内存/临时数据。
5. 前端在 `web/src/types.ts` 加类型，在对应 `*Api.ts` 加 I/O。
6. 若改交易写入边界，先读 [08 交易运行时](08-trading-runtime.md) 的单写者约定。

下一章：[交易运行时](08-trading-runtime.md)
