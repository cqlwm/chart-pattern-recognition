# AI 股神竞技场（Arena，P0 观赛前端切片）

## 定位

- 共用现有量化后端，**另开一套独立前端** `frontends/arena/`，做成“电竞赛事转播台 + 养成游戏”。
- 多 AI 各自持有模拟账户，在 Binance USDT-M 永续上自主交易、复盘、破产打工；用户只围观。
- 本阶段（P0）只交付三块核心观赛页面与只读 API：
  - 竞技场首页 `#/`
  - 选手详情 `#/agent/{agent_id}`
  - 排行榜 `#/leaderboard?period=day|week|season`
- 真正的 tick 引擎、下单撮合、工具网关与 AI Worker 在后续阶段实现；P0 的 API 读取独立游戏库，
  首次为空时自动写入确定性的演示数据，仅用于前端展示，不进入研究台账或证据目录。

## 分层与模块

| 层 | 模块 | 职责 |
| --- | --- | --- |
| 领域枚举 | `src/chart_pattern_recognition/arena/enums.py` | 选手状态、打工职业、事件类型、决策动作、周期、订单状态、平仓原因 |
| 领域对象 | `src/chart_pattern_recognition/arena/models.py` | `Season / Agent / PeriodStat / EquityPoint / Position / Order / Trade / Decision / Review / WorkState / Event` |
| 存储 | `src/chart_pattern_recognition/arena/store.py` | 独立 SQLite `.data/arena/arena.db`；整包替换写入 + 只读查询；事件查询联表带出选手名与代表色 |
| 演示数据 | `src/chart_pattern_recognition/arena/demo.py` | `build_demo_dataset(now)` 生成确定性演示数据集（净值曲线、持仓、挂单、成交、决策、复盘、事件、打工状态） |
| 服务 | `src/chart_pattern_recognition/arena/service.py` | 排名、排名变化、净值竞速、高光、打工进度、强平距离、详情聚合；不依赖 FastAPI |
| HTTP | `src/chart_pattern_recognition/server/arena/`（`router.py` / `schemas.py` / `presenters.py`） | `/api/arena/*` 路由、Pydantic DTO 与 View→DTO 映射 |
| 前端 | `frontends/arena/` | 独立 Vite + TypeScript + lightweight-charts 应用，默认端口 5174，代理 `/api` 到 8000 |

## 领域口径

### 枚举

| 枚举 | 值 |
| --- | --- |
| `AgentStatus` | `trading` / `holding` / `reviewing` / `working` / `bankrupt` |
| `WorkJob` | `brick` / `delivery` / `mining` / `coding` |
| `EventKind` | `trade_open` / `trade_close` / `liquidation` / `work_start` / `work_end` / `review` / `rank_change` / `milestone` |
| `LeaderboardPeriod` | `day` / `week` / `season` |
| `DecisionAction` | `open_long` / `open_short` / `close` / `hold` / `no_trade` / `cancel` / `review` |
| `ArenaOrderStatus` | `open` / `filled` / `canceled` / `rejected` |
| `ArenaExitReason` | `target` / `stop` / `signal` / `timeout` / `liquidation` / `manual` |

买卖方向、持仓方向、订单类型复用 `trading/enums.py` 的 `OrderSide` / `PositionSide` / `OrderType`，
不重复定义。

### 关键计算

- 排名：同一 `period` 内按 `pnl_pct` 降序；并列时按 `equity` 降序、`id` 升序。
- `rank_change = previous_rank - rank`，正数表示上升，负数表示下降。
- 选手卡片默认使用 `season` 周期的收益与排名，`daily_pnl_pct` 取 `day` 周期。
- 打工进度：`elapsed = clamp(now - started_at, 0, ends_at - started_at)`；
  `progress_pct = elapsed / duration * 100`；`earned = wage_per_hour * elapsed / 3600`；
  `total_wage = wage_per_hour * duration / 3600`；`remaining_seconds = max(0, ends_at - now)`。
- 持仓派生：`notional = entry_price * quantity`；`margin = notional / leverage`；
  `unrealized_pct = unrealized_pnl / margin * 100`；
  `liquidation_distance_pct = |mark_price - liquidation_price| / mark_price * 100`。
- 下个 tick：`next_tick_at = (now // tick_seconds + 1) * tick_seconds`，时间统一 UTC epoch 秒。
- 选手卡片 `position_summary`：取第一个持仓，格式如 `BTCUSDT 多 5x`；无持仓为 `null`。
- 卡片 `liquidation_distance_pct`：所有持仓中距强平最近的一笔；无持仓为 `null`。

### 高光（首页底部）

- `best`：`day` 周期收益最高；`worst`：`day` 周期收益最低；
- `drawdown`：`season` 周期最大回撤最大；
- `comeback`：最近一条 `work_end` 事件，展示复工选手。

## 数据库表（`.data/arena/arena.db`）

```
arena_season(id PK, name, day, started_at, tick_seconds)
arena_agents(id PK, name, initials, color, model, persona, tagline, status,
             initial_balance, balance, equity, streak, created_at)
arena_period_stats(agent_id, period, pnl, pnl_pct, max_drawdown_pct,
                   win_rate, profit_factor, trades_count, previous_rank,
                   PRIMARY KEY(agent_id, period))
arena_equity_points(id PK AUTOINCREMENT, agent_id, ts, equity)
arena_benchmark_points(id PK AUTOINCREMENT, ts, equity)
arena_positions(id PK, agent_id, symbol, side, leverage, quantity, entry_price,
                mark_price, liquidation_price, unrealized_pnl, opened_at)
arena_orders(id PK, agent_id, symbol, side, position_side, order_type, price,
             quantity, status, reduce_only, created_at, filled_at)
arena_trades(id PK, agent_id, symbol, side, leverage, quantity, entry_price,
             exit_price, pnl, pnl_pct, opened_at, closed_at, exit_reason)
arena_decisions(id PK, agent_id, ts, action, symbol, summary, reason,
                snapshot_hash, tool_calls_json, no_trade_reason)
arena_reviews(id PK, agent_id, ts, period, title, content, tags_json, result_pct)
arena_work_states(agent_id PK, job, started_at, ends_at, wage_per_hour)
arena_events(id INTEGER PK AUTOINCREMENT, ts, kind, agent_id, symbol, message)
```

不变式：

1. 游戏库与 `trading.db`、收敛库、研究证据、前向验证台账完全隔离；只读复用行情与计算模块。
2. 所有查询按 `agent_id` 隔离；跨选手不得看到彼此的持仓、订单、成交、决策与复盘。
3. 时间戳一律 UTC epoch 秒；展示层做本地化格式。
4. `arena_events` 为 append-only；事件查询按 `ts DESC, id DESC` 排序。
5. 演示数据只写入游戏库，不代表真实策略收益，不进入任何研究结论。

## API 契约（`/api/arena/*`）

| 接口 | 用途 |
| --- | --- |
| `GET /overview` | 首页：赛季与下个 tick、汇总、Top 8、选手卡片、净值竞速、实时战报、高光 |
| `GET /leaderboard?period=day|week|season` | 排行榜；默认 `season`，非法周期 422 |
| `GET /agents/{agent_id}` | 选手详情；不存在返回 404 |

- `server/arena/` 提供 `configure(db_path, now_fn)` 供测试注入；首次访问且库为空时自动播种演示数据。
- API 只读，不提供下单、重置、干预入口。

## 前端 `frontends/arena/`

- 技术栈：Vite + 原生 TypeScript + `lightweight-charts`，与现有 `frontends/chart/` 同源但完全独立，端口 5174。
- 部署：保持两个独立前端 app；`Dockerfile`（`arena-web-build` → `arena_web`）、`docker-compose.yml`
  （`arena-frontend` 服务，`ARENA_FRONTEND_PORT` 默认 5174）与 `start.sh`（`--services` 含 `arena-frontend` 时启动 5174）均已纳入。
- 路由：hash 路由；`#/` 竞技场首页、`#/agent/{id}` 选手详情、`#/leaderboard` 排行榜。
- 视觉：暗色电竞转播台风格，选手固定代表色与首字母头像；状态徽章区分交易/持仓/复盘/打工/破产；
  涨绿跌红（币安习惯）；用户无手动交易入口。
- 首页布局：左侧 Top 8 榜单、中间净值竞速图 + 高光 + 选手卡片墙、右侧实时战报。
  净值竞速图默认展示 Top 5 + 用户关注的选手；关注状态存 `localStorage`。
- 选手详情：头部身份与核心指标、打工面板（若打工中）、净值曲线对比 BTC 基准、持仓与挂单、
  成交时间线、决策流（含工具调用与 `no_trade` 理由）、复盘卡片、选手事件。
- 排行榜：今日/本周/赛季切换；前三名领奖台 + 全量榜单；点击行进入选手详情。
- 前端纯逻辑模块（格式化、路由解析、竞速序列选择、关注存储）必须有 Node 测试，测试方式与 `frontends/chart/` 一致。

## P1：Tick 引擎、工具网关与 AI Worker（2026-12-18）

### 模块

| 模块 | 职责 |
| --- | --- |
| `arena/config.py` | `ArenaConfig`：标的池、初始资金、taker/maker 费率、滑点、杠杆上限、维持保证金率、资金费、时薪 |
| `arena/roster.py` | 10 位 AI 选手身份（id/名称/首字母/颜色/模型/人设/口头禅）；演示数据与实盘初始化共用 |
| `arena/bootstrap.py` | `initialize_live`：清空演示数据，建立 live 赛季、账户、初始统计、配置与历史 1m K 线 |
| `arena/engine.py` | `ArenaEngine.process_tick`：撮合、风控、资金费、强平、破产、打工、统计与净值快照 |
| `arena/feed.py` | `MarketBar`、`TickFeed` 协议与 `BinanceTickFeed`（复用 `market.quotes` 已收盘 1m K 线；资金费失败回退配置默认值） |
| `arena/runner.py` | `ArenaRunner`：轮询行情、补跑缺失 1m tick、调用引擎；`cpr arena run` 使用 |
| `arena/gateway.py` | `ArenaToolGateway`：AI 工具的业务实现（快照、K 线聚合、下单、撤单、平仓、决策、复盘、打工） |
| `arena/llm.py` | `LLMClient` 协议、OpenAI 兼容 `/chat/completions` 客户端、工具 schema 与消息类型 |
| `arena/worker.py` | `ArenaAgentWorker`（LLM 工具循环）、`HttpToolGatewayClient`、`ScriptedTrader` 演示策略 |
| `arena/serialize.py` | 领域对象 → JSON 兼容结构（供工具结果与 HTTP 响应使用） |
| `server/arena/` 扩展 | 工具端点与请求 schema；与读接口共用游戏库配置 |

### 交易与账本口径

- **tick**：1 分钟已收盘 K 线；`tick_time = bar.ts + 60`；所有标的同一 `ts`。重复 tick 拒绝。
- **市场单**：AI 在 tick 之间提交后进入 `arena_orders`（`status=open`），下一 tick 以该根 `open` 成交：
  buy 加滑点、sell 减滑点，收 taker 0.05%；`slippage_cost = |fill - open| * qty`。
- **限价单**：GTC 挂单，逐 tick 用 `high/low` 判断触达；跳空穿过时按更优的 `open` 成交；收 maker 0.02%，无滑点。
- **仓位**：同一 `(agent, symbol)` 单向净持仓；同向加仓按数量加权更新 `entry_price`，要求杠杆与现有仓位一致；
  反向订单不超过现有数量时平仓/部分平仓；超过则拒绝，避免隐式反手。
- **保证金**：简化逐仓；`margin = entry_price * quantity / leverage`；杠杆 1–5x；
  新开/加仓要求 `balance - Σmargin >= 新 margin + fee`；开仓费直接从 `balance` 扣除。
- **平仓盈亏**：`gross = direction * (exit - entry) * qty`；`exit_fee = exit_notional * fee_rate`；
  平仓时 `balance += gross - exit_fee`；交易记录 `pnl = gross - exit_fee - 按数量分摊的 entry_fee`，`pnl_pct = pnl / 分摊 margin * 100`。
- **止盈止损**：随开仓单附带 `stop_loss` / `take_profit`；同根同时触及时止损优先；
  止损按触发价成交并收 taker 费，止盈按触发价成交并收 maker 费；跳空穿过止损按更差的 `open` 成交。
- **强平价**：`long = entry * (1 - (1 - mmr) / leverage)`，`short = entry * (1 + (1 - mmr) / leverage)`，`mmr = 0.5%`；
  `low <= liq`（多）或 `high >= liq`（空）时按强平价（跳空则 `open`）平仓，收 taker 费，写 `liquidation` 事件与 `LIQUIDATION` 交易。
- **资金费**：`tick_time` 落在 00:00 / 08:00 / 16:00 UTC 时结算；`balance += -direction * notional * rate`；
  费率来自 feed，缺省用 `default_funding_rate = 0.0001`。
- **破产**：结算后 `equity = balance + Σunrealized <= 0` → 平掉剩余持仓、撤销挂单、`balance = max(0, equity)`、
  `status = bankrupt`，写 `liquidation` 事件。破产后只能打工。
- **打工**：AI 通过工具提交 `arena_work_requests`（职业 + 时长 60–86400 秒）；下一 tick 若选手仍破产则进入
  `working`，按 `last_paid_at` 逐 tick 累计工资（默认 200 USDT/小时）计入 `balance`；到 `ends_at` 结束，
  状态回到 `trading/holding`，写 `work_end` 事件。打工期间订单被拒绝。
- **状态派生**：`working/bankrupt` 由引擎维护；其余有持仓为 `holding`，空仓为 `trading`。
- **统计**：每 tick 更新 `arena_period_stats`（day/week/season）的 `pnl/pnl_pct/max_drawdown_pct/win_rate/profit_factor/trades_count`；
  `previous_rank` 取上一 tick 排名，`rank_change = previous_rank - rank`；净值曲线与 BTC 基准曲线追加点并保留最近 48 小时。

### 数据模式与初始化

- `arena_state(id=1, data_mode, world_time, last_bar_time, benchmark_start, updated_at)`；`data_mode` 为 `demo` 或 `live`。
- 服务端默认游戏库路径可用环境变量 `ARENA_DB_PATH` 覆盖（默认 `.data/arena/arena.db`），便于多环境/端到端验证。
- 演示数据不写 `arena_state`；`ArenaRunner` 检测到库为空、无 state 或 `data_mode=demo` 时自动调用 `initialize_live`
  清空演示数据并建立 live 赛季（也可显式 `cpr arena run --reset`）。
- live 初始化拉取最近 `history_bars`（默认 1440）根 1m 收盘 K 线写入 `arena_bars`；`world_time = 最后一根 ts + 60`，
  `last_bar_time = 最后一根 ts`，之后只处理更新的 tick。
- 新增表：`arena_state`、`arena_bars(symbol, ts, open, high, low, close, volume)`、
  `arena_agent_configs`、`arena_work_requests`；新增列：`arena_positions.entry_fee/stop_loss/take_profit`、
  `arena_orders.filled_price/fee/slippage_cost/stop_loss/take_profit/reason`、`arena_trades.fee`、
  `arena_work_states.last_paid_at`。旧库通过 `PRAGMA table_info` 自动补列。

### 工具网关 API

| 接口 | 说明 |
| --- | --- |
| `GET /api/arena/tools/snapshot?agent_id=` | 当前世界时间、账户/持仓/挂单/打工状态、各标的最新 1m bar 与近 20 根摘要；`symbols[]` 含 `market_cap_usd` 与 `circulating_supply` |
| `GET /api/arena/tools/klines?symbol=&interval=&limit=` | 从 `arena_bars` 聚合的 as-of 已收盘 K 线；支持 1m–4h |
| `POST /api/arena/agents/{id}/orders` | 提交市价/限价单（quantity 或 notional，可选 leverage、reduce_only、stop_loss、take_profit） |
| `DELETE /api/arena/agents/{id}/orders/{order_id}` | 撤销未成交挂单 |
| `POST /api/arena/agents/{id}/close` | 生成 reduce_only 市价平仓单（默认全平） |
| `POST /api/arena/agents/{id}/decisions` | 记录决策（含 `no_trade` 理由与快照哈希） |
| `POST /api/arena/agents/{id}/reviews` | 写入 AI 复盘并生成 `review` 事件 |
| `POST /api/arena/agents/{id}/work` | 破产后申请打工（职业 + 时长） |

- 工具写入只做参数/状态校验与入队（挂单、决策、复盘、打工请求）；仓位、成交、强平、工资结算由 tick 引擎唯一写入。
- `snapshot_hash` 由网关按当前 `world_time` + 最新收盘 bar + 持仓生成，供决策审计。
- 市值上下文经 `ArenaToolGateway(market_cap_provider=...)` 注入；HTTP 路由默认使用
  `market.current_market_cap`（Binance 流通量主源、CoinGecko Demo 兜底、UTC 日快照缓存在
  `.data/market_cap/`），获取失败时字段为 `None`；`snapshot_hash` 不包含市值字段。
- 所有工具结果返回 JSON 兼容字典；错误映射：不存在 404、状态冲突 409、参数非法 422。

### AI Worker

- `cpr arena worker --agent <id>`：独立进程；轮询快照 `world_time`，出现新 tick 时运行一次 LLM 工具循环。
- LLM 接口采用 OpenAI 兼容 `/chat/completions`（`base_url`、`api_key`、`model` 可配置），工具用 function calling；
  单 tick 最多 `max_steps` 步，工具结果以 JSON 回填消息；未调用 `record_decision` 时由 Worker 补写 `no_trade`。
- 工具集：`get_snapshot`、`get_klines`、`place_order`、`cancel_order`、`close_position`、
  `record_decision`、`write_review`、`start_work`。
- `--provider scripted`：无需 API Key 的确定性演示策略（基于 15m 动量与选手序号偏置开仓，带止损止盈；破产自动打工），
  用于本地跑通引擎与 Worker；生产接入真实 LLM 使用 `--provider openai` 或默认配置。
- 配置存 `arena_agent_configs`（provider/model/base_url/api_key_env/system_prompt/enabled/cadence_ticks），
  CLI 参数可覆盖；API Key 只从环境变量读取，不落库。

### CLI

```
uv run cpr arena run [--db .data/arena/arena.db] [--poll 2] [--symbols BTCUSDT,ETHUSDT,...] [--once] [--reset]
uv run cpr arena worker --agent agent_01 [--api-base http://127.0.0.1:8000] [--provider openai|scripted] [--once]
```

## P2：LLM 提供商/模型注册表与配置页（2026-12-18）

### 定位

- 前端新增配置页 `#/config`，让用户配置 LLM 提供商、提供商下的多个模型、每位选手的模型与运行参数，
  以及 tick 引擎/赛季参数。
- **API Key 仍只从环境变量读取，不落库**；配置只保存 `api_key_env` 环境变量名，API 返回 `api_key_available` 布尔值。

### 领域对象与表

| 对象 | 核心字段 |
| --- | --- |
| `ProviderConfig` | `id / name / base_url / api_key_env / enabled / temperature / timeout_seconds / updated_at` |
| `LLMModel` | `provider_id / id / model_name / display_name / enabled / temperature / sort_order / updated_at` |
| `AgentConfig` | `agent_id / provider / model / system_prompt / enabled / cadence_ticks / temperature / max_steps` |

- 表：`arena_providers(id PK, ...)`、`arena_models(provider_id, id, PRIMARY KEY(provider_id, id))`、
  `arena_settings(key PK, value_json, updated_at)`；`arena_agent_configs` 增加 `temperature REAL`、`max_steps INTEGER DEFAULT 6`。
- 配置表不随 `replace_dataset` / `clear_all` 清空；引擎配置以 `arena_settings.key='engine'` 存 `ArenaConfig` JSON。
- 首次打开游戏库时播种默认注册表（`config_seeded` 标记避免删除后自动复活）：
  - `openai`（`https://api.openai.com/v1`，`OPENAI_API_KEY`）：`gpt-4o-mini`、`gpt-4o`、`o3-mini`；
  - `deepseek`（`https://api.deepseek.com/v1`，`DEEPSEEK_API_KEY`）：`deepseek-chat`、`deepseek-reasoner`；
  - 每位选手默认 `openai / gpt-4o-mini`，`enabled=true`、`cadence_ticks=1`、`max_steps=6`、`temperature=null`。
- 配置解析优先级：`temperature` 选手覆盖 > 模型覆盖 > 提供商默认；`system_prompt` 为空时使用内置默认提示词；
  删除被选手引用的提供商或模型返回 409。

### 配置 API（`/api/arena/config`）

| 接口 | 用途 |
| --- | --- |
| `GET /api/arena/config` | 提供商（含模型与 `api_key_available`）、选手配置（含有效温度/就绪状态/默认提示词）、引擎配置与默认值 |
| `PUT /api/arena/config/providers/{id}` | 新增/更新提供商（名称、base_url、api_key_env、启用、默认温度、超时） |
| `DELETE /api/arena/config/providers/{id}` | 删除提供商及其模型；被选手引用时 409 |
| `PUT /api/arena/config/providers/{provider_id}/models/{model_id}` | 新增/更新模型（model_name、展示名、启用、温度覆盖、排序） |
| `DELETE /api/arena/config/providers/{provider_id}/models/{model_id}` | 删除模型；被选手引用时 409 |
| `PUT /api/arena/config/agents/{agent_id}` | 配置选手的提供商/模型、启用、cadence_ticks、max_steps、温度覆盖与自定义提示词；同步更新选手展示模型名 |
| `PUT /api/arena/config/engine` | 更新引擎/赛季参数（标的池、初始资金、费率、滑点、杠杆上限、维持保证金率、资金费、时薪、历史根数、曲线保留点数、打工时长范围） |

### 引擎与 Worker 接入

- `cpr arena run` 启动时读取 `arena_settings` 中保存的引擎配置（无则用 `ArenaConfig()` 默认值）；
  保存引擎参数后需重启 tick 引擎，涉及初始资金/标的池/历史根数的修改需重置赛季（`--reset`）。
- `cpr arena worker` 从注册表解析选手 → 提供商 → 模型，读取 `base_url / api_key_env / temperature / timeout_seconds /
  max_steps / cadence_ticks / system_prompt`；CLI 的 `--model / --base-url / --api-key-env / --max-steps` 仍可覆盖。
- `--provider scripted` 绕过 LLM 配置；`--provider auto` 在解析出的 `api_key_env` 缺失时回退 scripted。
- 服务端工具网关（`/api/arena/tools/*`）同样读取持久化引擎配置，与引擎口径一致。

### 前端配置页

- 路由 `#/config`，顶部导航新增「配置」；页面分三块：
  1. 提供商与模型：左侧提供商列表（含 API Key 环境变量状态），右侧编辑表单与模型表格（新增/编辑/删除）；
  2. 选手模型配置：10 位选手卡片，选择提供商与旗下模型，配置启用、cadence、max_steps、温度覆盖与提示词，展示就绪告警；
  3. 引擎/赛季参数：费率与滑点以百分比输入、资金费间隔以小时输入、打工时长以分钟/小时输入，保存后提示重启/重置生效。
- 纯逻辑（单位换算、校验、模型筛选、就绪判断）放在 `configModel.ts` 并由 Node 测试覆盖。
