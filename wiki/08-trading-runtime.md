# 08 · 交易运行时

`chart_pattern_recognition/trading/` 是 L6 执行层：**paper 账户 + SQLite 账本 +
closed-bar 运行时 + 控制面**。P0 只做本地模拟盘，不接实盘/测试网。

核心设计：**账本唯一写者**。

```text
API（研究/图表服务）                   交易运行时（独立进程）
  ├─ 读：TradingReader                   ├─ 读行情（server.quotes）
  ├─ 写：accounts                        ├─ strategy.signals + run_backtest
  └─ 写：commands                        ├─ PaperBroker 撮合
                                         └─ 写 orders/fills/positions/equity/heartbeat
                    └──────────────┬──────────────┘
                                   ▼
                     .data/trading/trading.db（WAL）
```

---

## 1. 模块职责

| 模块 | 职责 |
| --- | --- |
| [enums.py](../chart_pattern_recognition/trading/enums.py) | 账户/运行/订单/持仓/命令/出场原因枚举 |
| [models.py](../chart_pattern_recognition/trading/models.py) | 落库领域对象（frozen dataclass） |
| [ledger.py](../chart_pattern_recognition/trading/ledger.py) | SQLite schema、事务化写入、只读查询 |
| [paper.py](../chart_pattern_recognition/trading/paper.py) | 1x 保证金 bar 级模拟撮合 |
| [runtime.py](../chart_pattern_recognition/trading/runtime.py) | closed-bar 运行时、命令、心跳、对账 |
| [service.py](../chart_pattern_recognition/trading/service.py) | 用例层：创建账户/运行、参数校验、提交命令 |
| [feed.py](../chart_pattern_recognition/trading/feed.py) | 行情适配器：复用 `.data/klines`，只返回已收盘 |
| [errors.py](../chart_pattern_recognition/trading/errors.py) | `TradingError(code, message)` 及子类 |

`service.py` **不 import FastAPI**；API 只做 DTO 转换。

---

## 2. 数据库

### 2.1 模式

[ledger.py:49](../chart_pattern_recognition/trading/ledger.py#L49-L196)

| 表 | 主键/索引 | 内容 |
| --- | --- | --- |
| `accounts` | `id` | 账户类型/市场/余额/状态/凭证引用 |
| `strategy_runs` | `id`；部分唯一索引 `idx_runs_active(account_id, instrument) WHERE status IN ('running','paused')` | 运行配置、参数、成本、状态、`last_bar_time` |
| `positions` | `id`；部分唯一索引 `idx_positions_open(account_id, instrument) WHERE status='open'` | 逻辑持仓，全量开/全量平 |
| `orders` | `id`；索引 `(run_id, created_at)` | 订单事实，含拒单 |
| `fills` | `id`；索引 `(run_id, ts)` | 成交事实，价格含滑点 |
| `commands` | `id`；部分唯一索引 `idx_commands_idem(idempotency_key)` | 控制命令 |
| `equity_snapshots` | 自增 + 索引 `(account_id, ts)` | 权益曲线 |
| `runtime_heartbeats` | `run_id` | 运行器心跳/最后错误 |

连接参数：

- 写连接：`journal_mode=WAL`、`synchronous=NORMAL`、`busy_timeout=5000`、`user_version=1`。
- 读连接：`query_only=ON`、`busy_timeout=5000`。
- 写操作用进程内锁 + `BEGIN IMMEDIATE` 事务。

### 2.2 写入边界

| 写入者 | 允许写 |
| --- | --- |
| API | `accounts`、`commands` |
| 运行时 | `orders`、`fills`、`positions`、`equity_snapshots`、`runtime_heartbeats`、`strategy_runs` 状态 |
| 两者 | `strategy_runs` 创建（API）、状态更新（运行时/命令） |

`TradingReader` 只读；`TradingLedger` 是 `TradingReader` 子类，增加写方法。
`record_execution(plan)` 在一个事务里写订单、成交、持仓、账户余额，任一步失败全部回滚。

### 2.3 幂等

- `commands.idempotency_key` 唯一索引；重复提交返回已有命令。
- `claim_pending_commands` 原子认领 `pending` → `running`。
- `TrialRecord` 的幂等不属于这里，见 [06](06-research-evaluation.md)。

---

## 3. PaperBroker

[paper.py](../chart_pattern_recognition/trading/paper.py)

### 3.1 开仓

```text
quantity = floor(per_order_notional / reference_price, qty_step)
notional = quantity × reference_price
fill_price = reference_price × (1 ± slippage)
entry_fee = fill_price × quantity × fee
available = balance − margin_used
required = notional + entry_fee
```

拒单原因：

| 原因 | 条件 |
| --- | --- |
| `QUANTITY_ROUNDED_TO_ZERO` | 数量按 `qty_step` 向下取整后为 0 |
| `MIN_NOTIONAL` | `notional < min_notional` |
| `INSUFFICIENT_MARGIN` | 可用保证金不足 |

开仓成功：写 `orders`（FILLED）、`fills`、`positions`（OPEN），账户余额扣 `entry_fee`。

### 3.2 平仓

```text
fill_price = reference_price × (1 ∓ slippage)
gross = direction × (fill_price − entry_price) × quantity
exit_fee = fill_price × quantity × fee
realized_pnl = gross − entry_fee − exit_fee
```

- 全量平仓；重复平仓抛 `POSITION_NOT_OPEN`。
- 持仓不属于该运行抛 `POSITION_SCOPE_MISMATCH`。
- 平仓成功：`positions` 变 CLOSED，写订单/成交，账户余额加 `gross − exit_fee`。

### 3.3 权益

```text
margin_used = Σ entry_price × quantity
unrealized  = Σ direction × (mark − entry) × quantity
equity      = balance + unrealized
```

缺失标记价按入场价处理（浮盈 0）。

### 3.4 P0 口径

- 1x 保证金，不做杠杆/强平/资金费。
- 市价单，bar 级；开仓/平仓价均含滑点。
- 手续费按成交名义单边计。
- 每次开仓全量开、全量平；不支持部分成交/挂单簿。

---

## 4. 运行时

[runtime.py](../chart_pattern_recognition/trading/runtime.py)

### 4.1 启动

```python
runtime = TradingRuntime(ledger, feed=QuotesFeed(), poll_seconds=2.0)
runtime.run_forever()
```

`startup()`：

- `reset_stale_commands()`：上次进程遗留的 `running` 命令标记失败。
- 按 `desired_state` 恢复运行状态（running/paused）。

### 4.2 每轮 tick

```text
tick(now)
 ├─ claim_pending_commands(limit=20) → execute_command
 └─ 对每个 running run：
       evaluate_run(run, now)
         ├─ feed.closed_bars(instrument, interval, max_bars)
         ├─ 校验列、长度 ≥ min_bars(60)、最后一根已收盘
         ├─ last_bar_time 幂等跳过
         └─ step_run(run, frame)
       upsert_heartbeat
```

`run_forever`：`startup()` → 循环 `tick()` + `sleep(poll_seconds)`。

### 4.3 step_run：意图对账

```text
strategy.signals(frame, params)
run_backtest(frame, signals, instrument, cost)
取最后一根：
  ├─ exit_trade（本根平仓且非 OPEN）
  ├─ new_entry（本根新开仓）
  └─ still_open（上一根起仍在场）
```

对账逻辑：

1. 账本已有持仓：
   - 回测本根平仓且方向/入场时间匹配 → 按 `ExitKind` 映射 `ExitReason` 平仓；
   - 回测已无该持仓 → 按 `RECONCILE` 平仓；
   - 否则继续持有。
2. 无持仓且有新入场 → `PaperBroker.open_position`。
3. 回测有更早的未平仓但账本没接上 → 警告“missed entry”，等待下一次信号。
4. `append_equity` 写权益快照。
5. 返回 `RunEvaluation(actions/warnings/position/equity)`。

这样 paper 与回测共用同一信号函数与出场状态机，不存在第二套实现。

### 4.4 命令

| 命令 | 行为 |
| --- | --- |
| `pause` | 运行状态 → paused，`desired_state=paused` |
| `resume` | 运行状态 → running，`desired_state=running`，清空错误计数 |
| `close_all` | 平掉该 run 的持仓，然后 paused |
| `kill_switch` | 平掉 run 或账户全部持仓并暂停 |

执行失败：命令标记 `failed`，错误写入 `result`，不抛给调用方。

### 4.5 失败处理

| 情况 | 行为 |
| --- | --- |
| 未知策略 / 参数非法 / HTF 不支持 | 永久错误 → `RunStatus.ERROR` |
| 其他异常 | 累计失败；连续 ≥ 3 次 → `ERROR` |
| 单 run 失败 | 不终止进程；写 `last_error` 与心跳 |
| 行情不足 / 列缺失 / 时间非递增 | `TradingValidationError`，计入失败 |

### 4.6 行情 feed

[feed.py](../chart_pattern_recognition/trading/feed.py)

```python
QuotesFeed().closed_bars(instrument, interval, limit)
  → server.quotes.load_ohlcv(...)
  → klines_store.drop_forming(frame, interval, now)
```

只返回已收盘 K 线；与图表/回测共用同一份缓存。

---

## 5. 应用服务

[trading/service.py](../chart_pattern_recognition/trading/service.py)

### 5.1 创建账户

- 只允许 `AccountKind.PAPER`；`testnet/live` → `ACCOUNT_KIND_UNSUPPORTED`。
- 只允许 `Market.USDM`；其他 → `MARKET_UNSUPPORTED`。
- `initial_balance > 0`。

### 5.2 创建运行

校验顺序：

1. 账户存在且 ACTIVE，否则 404/409。
2. 账户是 paper。
3. 市场是 usdm。
4. `interval ∈ SUPPORTED_INTERVALS`（全部周期）。
5. 策略存在且 `requires_htf=False`。
6. 参数通过 `resolve_params`。
7. 名义/步长/最小名义/成本/max_bars 合法。
8. 该账户该标的没有未平仓持仓（否则 `POSITION_ALREADY_OPEN`）。
9. 写入 `strategy_runs`；同账户同标的活跃运行受唯一索引约束。

> 交易台允许 Binance 全部周期；`strategy.intervals` 只用于回测与证据范围。
> 路由 docstring 的“只允许 1h/4h”是旧文案。

### 5.3 命令

- `submit_command` 只接受 `pause/resume/close_all`；`kill_switch` 走账户端点。
- 带 `idempotency_key` 时重复提交返回已有命令。

---

## 6. 交易 API

见 [07 §2.4](07-server-api.md#24-交易11)。补充语义：

| 端点 | 语义 |
| --- | --- |
| `GET /accounts` | 附带 `available/margin_used/equity` |
| `POST /accounts` | 只建 paper/usdm |
| `GET /runs` | `online` 由心跳 30 秒内推导 |
| `POST /runs` | 见 §5.2 |
| `POST /runs/{id}/commands` | 写 `commands`，运行时轮询认领 |
| `POST /accounts/{id}/kill-switch` | 账户级全平并暂停 |
| `GET /positions` | `active=true` 只看未平仓 |
| `GET /orders` | 含拒单 |
| `GET /equity` | 账户或单 run 曲线 |
| `GET /commands` | 命令审计 |
| `GET /overview` | 首屏聚合；`online_runs` |
| `GET /health` | 账本是否存在、在线运行数 |

心跳超过 30 秒视为离线（`_ONLINE_SECONDS = 30.0`）。

---

## 7. 前端交易台

[tradingPanel.ts](../web/src/tradingPanel.ts)、[tradingApi.ts](../web/src/tradingApi.ts)、
[tradingFormat.ts](../web/src/tradingFormat.ts)

- 创建模拟账户、选择策略/周期/单次名义、创建运行。
- 运行行显示状态、在线、持仓、盈亏；「详情」展示配置、持仓、订单、权益曲线、命令历史。
- 主图用圆标显示订单：多单绿 `B`、空单红 `S`、平仓同色 `C`、未平仓琥珀 `H`。
- 「图表」开关控制该运行是否显示标记；标记只画在当前标的 K 线上。
- 运行时离线时顶部提示；命令会排队，运行时启动后自动执行。

---

## 8. 启动方式

```bash
# 本地（start.sh 已包含）
uv run cpr trader run
uv run cpr trader run --db .data/trading/trading.db --poll 2

# 容器
# app 容器的 entrypoint.sh 同时启动 uvicorn 与 cpr trader run
```

`--db` 默认 `.data/trading/trading.db`，`--poll` 默认 2 秒。

---

## 9. P0 非目标

- 实盘 / 测试网 / API Key 管理。
- 资金费、强平、杠杆 > 1。
- 挂单簿、部分成交、限价单生命周期。
- 多账户风控、组合保证金。
- 需要上位周期的策略（`requires_htf=True`）。

这些是 P1 之后的能力；当前枚举/表结构已为扩展预留（`AccountKind`、`OrderType`、
`ExitReason` 等）。

---

## 10. 排障清单

| 现象 | 检查 |
| --- | --- |
| 前端提示“交易运行时离线” | `cpr trader run` 是否运行；`/api/trading/health` |
| 命令一直 pending | 运行时是否在 tick；`claim_pending_commands` 是否报错 |
| 运行 error | `runs.last_error`；是否用了 HTF 策略/未知参数 |
| 有信号但没开仓 | 保证金是否足够、`min_notional`、`qty_step` 取整是否为 0 |
| 持仓与回测不一致 | 是否漏了某个 bar；`last_bar_time` 是否推进；`RECONCILE` 记录 |
| 账户余额异常 | `fills` 的 fee/slippage/realized_pnl；`equity_snapshots` |

下一章：[回放、复盘与 CLI](09-replay-review-cli.md)
