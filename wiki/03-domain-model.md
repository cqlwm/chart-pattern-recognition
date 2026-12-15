# 03 · 领域模型

本章只记录**代码里真实存在的对象**及其口径。更完整的设计说明在
[.memory/02-domain-model.md](../.memory/02-domain-model.md)。

---

## 1. 行情身份与时间

### 1.1 Instrument

[instruments.py](../chart_pattern_recognition/instruments.py)

```python
Instrument(market: Market, symbol: str)
```

| 字段/属性 | 说明 |
| --- | --- |
| `market` | `spot` / `usdm` / `coinm`；当前只支持前两者 |
| `symbol` | Binance 官方 symbol（大写字母数字，5–20 位） |
| `key` | `binance:{market}:{symbol}`，用于缓存、spec、台账 |
| `display_alias` | 现货 `BTCUSDT`；U 本位 `BTCUSDT.P` |

规则：

- `symbol` 自动转大写并去空格。
- `.P`、`BTCUSD_PERP` 等展示别名只在**输入/展示边界**解析；API 契约只接受
  `market + 官方 symbol`。
- `coinm` 与交割合约会抛 `UnsupportedMarketError`。

### 1.2 时间与周期

[intervals.py](../chart_pattern_recognition/intervals.py)

- 全项目 UTC+0；K 线 `time` 为 epoch 秒。
- 支持周期：`1m/3m/5m/15m/30m/1h/2h/4h/6h/8h/12h/1d/3d/1w/1M`。
- `1M` 是日历月，**不能用固定秒数**；必须使用 `bar_open/next_open/bar_close/shift_open/bars_between`。
- 月线缓存文件名为 `1month`，避免 macOS 大小写不敏感与 `1m` 冲突。

### 1.3 OHLCV DataFrame

约定列：`time`（或 `datetime`）、`open`、`high`、`low`、`close`、`volume`。
`alpha_trend_indicator` 会在副本上追加：

| 列 | 含义 |
| --- | --- |
| `alpha_value` | ATR 棘轮趋势线；前 `period` 根为 NaN |
| `trend` | 带符号的方向累积计数；符号即方向 |
| `is_breakout` | 每段方向的第一根为 `True` |

---

## 2. 结构事实

### 2.1 ZigzagPivot / ZigzagSegment

[zigzag.py:47](../chart_pattern_recognition/zigzag.py#L47-L74)

| 字段 | 含义 |
| --- | --- |
| `index` | 极值所在 K 线下标（0-based） |
| `datetime` | 极值时间；无时间列时为 `None` |
| `price` | 极值价格：空头段取 `low`，多头段取 `high` |
| `kind` | `PivotKind.LOW=-1` / `HIGH=1` |
| `confirmed` | 该段是否已闭合 |
| `confirm_index` | **可知时刻**：下一段的突破根；未闭合为 `None` |

不变式：

- 折点严格交替（LOW → HIGH → LOW …）。
- 段区间 `[start_k, start_{k+1}-1]`：含段首突破根，不含下一段突破根。
- 并列极值取最早一根。
- 最后一个未闭合段输出 `confirmed=False` 的临时折点，可能随新 K 线移动。

`ZigzagSegment` 增加 `start_index` / `end_index`，用于“腿”的区间与图上线段。

### 2.2 TrendBar

[trend_bars.py:33](../chart_pattern_recognition/trend_bars.py#L33-L45)

| 字段 | 含义 |
| --- | --- |
| `index` | 段序号（横轴） |
| `anchor_index` / `end_index` | 段起止原始下标 |
| `bar_count` | 段内原始 K 线数 |
| `open/high/low/close/volume` | 段聚合 OHLCV |
| `is_complete` | 最后一段是否已闭合 |

口径：`open = 上一翻转根收盘`，`close = 本次翻转根收盘`，`high/low` 夹取
`open/close`，`volume` 求和；翻转根归前一段。

### 2.3 PatternMatch

[patterns.py:146](../chart_pattern_recognition/patterns.py#L146-L157)

| 字段 | 含义 |
| --- | --- |
| `id` | `{kind}-{start_index}-{end_index}` |
| `kind` | 7 种形态之一 |
| `direction` | `bullish` / `bearish` / `neutral` |
| `status` | `confirmed` / `forming` |
| `forming_reason` | `unconfirmed_vertex` / `no_breakout` |
| `score` | 0–1 连续评分（几何条件 + 清晰度） |
| `start_index/end_index` | 形态覆盖区间 |
| `confirmed_at_index` | 收盘突破触发线的根；forming 为 `None` |
| `points` | 关键点（肩/头/峰/谷/颈线） |
| `guides` | 骨架线（颈线、上沿、下沿） |

形态种类：头肩顶、头肩底、双顶、双底、对称三角形、上升楔形、下降楔形。

### 2.4 MarketSnapshot

[analysis/snapshot.py:238](../chart_pattern_recognition/analysis/snapshot.py#L238-L253)

```text
MarketSnapshot
├─ version / symbol / interval
├─ as_of_index / as_of_time / last_price / alpha_value
├─ regime: RegimeSnapshot(vol, trend, atr_pct, ema_distance_atr)
├─ structure: StructureSnapshot(state, pivots, last_confirmed, forming,
│              last_high_label, last_low_label, range)
├─ levels: KeyLevel[]（price, kind, source, index, time, distance_atr）
├─ patterns: PatternFact[]（id, kind, direction, status, reason, score, …）
└─ quality: DataQuality(bars, first_time, last_time, warmup_ok, atr_ready, ema_ready)
```

`SnapshotSpec` 默认值：`version="snapshot-v2"`、`pivot_lookback=6`、`level_lookback=4`、
`pattern_lookback=4`、`pattern_max_age_bars=60`、`epsilon_atr=0.1`、`min_history_bars=20`、
`vol_window=500`、`vol_bands=(1/3, 2/3)`。

只保留：

- `confirmed=True` 且 `confirm_index <= as_of_index` 的折点；
- `end_index/confirmed_at_index <= as_of_index` 且年龄不超过 `pattern_max_age_bars` 的已确认形态。

### 2.5 SetupTrigger

[analysis/setups.py:69](../chart_pattern_recognition/analysis/setups.py#L69-L80)

| 字段 | 含义 |
| --- | --- |
| `setup_id` | `S1_TREND_PULLBACK` / `S2_RANGE_REVERSAL` / `S3_RANGE_BREAKOUT` |
| `direction` | `+1` / `-1` |
| `trigger_index` / `trigger_price` | 触发根与收盘价 |
| `state` | 触发时的结构状态 |
| `ema_side` | 价格相对 EMA200 的位置 |
| `range` | 区间上下文（仅 range 状态） |
| `atr` | 触发根 ATR |
| `distance_to_boundary_atr` | 距区间边界多少个 ATR |

### 2.6 其他结构事实

| 对象 | 模块 | 关键字段 |
| --- | --- | --- |
| `Swing` | [analysis/swings.py](../chart_pattern_recognition/analysis/swings.py) | `index/price/kind/confirm_index/amplitude_atr` |
| `StructureEvent` | [analysis/structure_events.py](../chart_pattern_recognition/analysis/structure_events.py) | `kind(bos/choch)`, `direction`, `level_price`, `break_index`, `trend_before/after` |
| `Leg` / `Structure` / `Overlap` / `StructureBreak` | [analysis/market_structure.py](../chart_pattern_recognition/analysis/market_structure.py) | `known_at`, `bias`, `overlap_ratio`, `provisional` |
| `ZigzagStructureBreak` | [analysis/structure_breakout.py](../chart_pattern_recognition/analysis/structure_breakout.py) | `level_price`, `stop_price`, `buffer_atr` |
| `DealingRange` | [analysis/dealing_range.py](../chart_pattern_recognition/analysis/dealing_range.py) | `high/low/equilibrium/premium_low/discount_high/zone` |
| `LiquidityPool` | [analysis/liquidity.py](../chart_pattern_recognition/analysis/liquidity.py) | `kind`, `price_low/high`, `swept_index`, `member_count` |
| `LiquiditySweep` | [analysis/liquidity_sweep.py](../chart_pattern_recognition/analysis/liquidity_sweep.py) | `trigger_index`, `stop_price`, `target_price`, `direction` |
| `OrderBlock` | [analysis/order_block.py](../chart_pattern_recognition/analysis/order_block.py) | 区间 `[low, high]`、`trigger_index`、结构止损 |
| `Fvg` | [analysis/fvg.py](../chart_pattern_recognition/analysis/fvg.py) | `side`, `gap_low`, `gap_high`, `formed_index`, `invalidated_index` |
| `DivergenceEvent` | [analysis/divergence.py](../chart_pattern_recognition/analysis/divergence.py) | `kind(regular/hidden)`, `role(primary/control)`, `p1/p2` |
| `FibRetraceEvent` | [analysis/fib_retrace_stats.py](../chart_pattern_recognition/analysis/fib_retrace_stats.py) | `ratio`, `bucket`, 后续同向笔刺破 |
| `StructureHealth` | [analysis/structure_health.py](../chart_pattern_recognition/analysis/structure_health.py) | `grade`, `ratio`, `amplitude_atr` |
| `RangeContext` | [analysis/range.py](../chart_pattern_recognition/analysis/range.py) | `shape/location/width_atr/touches` |
| `TrendSpeed` | [analysis/trend_speed.py](../chart_pattern_recognition/analysis/trend_speed.py) | 高点/低点斜率、宽度变化、拟合线 |
| `TrendChannel` | [analysis/trend_channel.py](../chart_pattern_recognition/analysis/trend_channel.py) | 两条线性轨道 + 破线确认 |
| `RetestEvent` | [analysis/retest.py](../chart_pattern_recognition/analysis/retest.py) | 破位后回抽守住/失败 |

所有结构事实都带 `known_at` / `confirm_index` / `as_of` 口径，**不产生收益、不写证据**。

---

## 3. 交易计划（L4c）

### 3.1 EntryPlan

[entries.py:63](../chart_pattern_recognition/entries.py#L63-L78)

| 字段 | 含义 |
| --- | --- |
| `mode` | `breakout` / `retest_neckline` / `retest_continuation` / `alpha_retest` / `alpha_resumption` |
| `pattern_id` / `kind` / `direction` | 来源形态 |
| `entry_index` / `entry_price` | 已触发的入场根与价格 |
| `neckline_price` | 颈线价 |
| `retest_index` / `retest_extreme` | 回抽根与极值 |
| `pullback_index` / `alpha_loss_index` / `resumption_index` | AlphaTrend 入场序列 |

`build_entry_plan` 只返回**已触发**入场；未触发返回 `None`，由评估层计入 fill rate。

### 3.2 ExitPlan / ExitFill / TradeResult

[exits.py:141](../chart_pattern_recognition/exits.py#L141-L185)

- `ExitPlan`：入场时确定的 `stop_price`、`tp1_price`、`tp2_price`、分层比例、
  `trail_mode`、`boundary_index`。
- `ExitFill`：`fraction/index/price/reason`，原因包括 `stop/breakeven/tp1/tp2/trail/timeout`。
- `TradeResult`：`r_gross/r_net/mfe_atr/mae_atr/exit_index/final_reason`。

`ExitSpec` 默认：1 ATR 止损下限、0.1 ATR 缓冲、2 ATR 最大止损、TP1 1 ATR、
TP2 1.8 ATR、分层 50%/30%/20%、TP1 后保本、AlphaTrend 突破跟踪、最长 60 根。

---

## 4. 策略回测契约（L4.7）

### 4.1 Strategy Protocol

[contracts.py:448](../chart_pattern_recognition/strategy/contracts.py#L448-L470)

```python
class Strategy(Protocol):
    id: str
    name: str
    description: str
    version: str
    family: str
    hypothesis_id: str
    lifecycle: Lifecycle
    intervals: tuple[str, ...]
    params: tuple[ParamSpec, ...]
    requires_htf: bool

    def signals(frame, params, *, htf=None) -> SignalFrame: ...
```

策略只产出信号，不持有仓位、不做撮合。

### 4.2 SignalFrame

[contracts.py:295](../chart_pattern_recognition/strategy/contracts.py#L295-L360)

| 字段 | 含义 |
| --- | --- |
| `entry_long/short` | 当根收盘入场 |
| `exit_long/short` | 当根收盘平仓 |
| `barriers` | 每根对应的止损/止盈/到期根 + 可选移动止损 |
| `position` | `SINGLE` 单仓翻转 / `INDEPENDENT` 每笔独立并发 |
| `frame_end` | `DROP` 丢弃帧末持仓 / `MARK_OPEN` 按最后收盘结算 |
| `cooldown_bars` | 平仓后同方向冷却根数 |
| `exit_requires_profit` | 只在毛浮盈时响应 `exit_*` |
| `limits` | 首触限价成交事件 |
| `max_concurrent` | `INDEPENDENT` 下最大并发笔数 |
| `pyramid` | 逐层加仓计划 |

互斥规则：`pyramid` 不能与 `barriers/limits/cooldown_bars/max_concurrent` 同时使用，
且必须 `position=INDEPENDENT`。

### 4.3 Barriers

[contracts.py:122](../chart_pattern_recognition/strategy/contracts.py#L122-L152)

- `stop[i]` / `target[i]`：NaN 表示没有。
- `deadline[i]`：到期根下标；-1 表示没有。
- `trail`：`TrailingStop(breakeven_r, trail_r)`。
- `trail_stop[i]`：第 i 根收盘可知的结构止损下限，从 i+1 根起生效，只收紧。

### 4.4 LimitFills / PyramidPlan

- `LimitFills`：`long/short` 标记首触根，`long_price/short_price` 为成交价；
  只表达“首触成交”，不是挂单簿。
- `PyramidPlan`：`first_notional/add_notional/max_layers`、
  `slot_mode(total/concurrent)`、`price_mode(any/better/worse)`、
  `stop_pct/take_profit_pct/target_net/max_loss_net`。

### 4.5 StrategyTrade / OpenPosition / BacktestOutcome

`StrategyTrade`（[contracts.py:384](../chart_pattern_recognition/strategy/contracts.py#L384-L416)）：

- 价格与时间：`entry/exit_index/time/price`、`bars`。
- 收益：`gross/net`（小数收益）、`pnl = notional * net`。
- 风险：`risk`（价格距离）、`r_gross/r_net`（无止损时 `None`）。
- 偏移：`mfe/mae`、`exit_kind`。

`OpenPosition`：帧末未平仓，带 `last_price/net/stop/target`，只用于展示，不计入已实现统计。

`BacktestOutcome = trades + open_positions`。

### 4.6 BacktestRun / LedgerStatus

[strategy/service.py:91](../chart_pattern_recognition/strategy/service.py#L91-L108)

```text
BacktestRun
├─ strategy / query / params
├─ stats: BacktestStats
├─ equity: EquityPoint[]
├─ trades: StrategyTrade[]（最多 2000 行）
├─ open_positions
├─ trades_truncated
├─ window: BacktestWindow
├─ ledger: LedgerStatus(spec_hash, family, attempts, budget,
│                        holdout_consumed, recorded, trial_id)
├─ tier: EvidenceTier
└─ warnings
```

---

## 5. 研究领域（L4.5c）

### 5.1 EvidenceRecord

[evaluation/evidence.py:39](../chart_pattern_recognition/evaluation/evidence.py#L39-L84)

必填：`hypothesis_id/version/family/market/tier/reason/spec_hash/data_start/data_end/n/mean/median/win_rate/ci_low/ci_high`。

可空：`baseline_n/baseline_mean/lift/p_value/p_adjusted/direction_hit/train_mean/holdout_mean/positive_symbols/total_symbols/timeframe_consistent`。

规则：无匹配基线时保持 `None`，**不得写 0**；家族特有指标放 `extras`。

### 5.2 TrialRecord

[evaluation/ledger.py:30](../chart_pattern_recognition/evaluation/ledger.py#L30-L49)

| 字段 | 说明 |
| --- | --- |
| `trial_id` | `hash(spec_hash + data_end)[:16]`，幂等 |
| `spec_hash` | 规则 + 参数 + 数据窗口 + 成本 + 引擎版本的稳定哈希 |
| `hypothesis_id` / `family` / `version` | 归属 |
| `market` / `n` / `mean` / `ci_low/high` | 结果摘要 |
| `p_adjusted` | BH-FDR 校正后 p 值（可为空） |
| `data_start/data_end/recorded_at` | 窗口与记录时间 |
| `params` / `note` | 参数与备注 |

`TrialLedger.attempts(family)` 统计 **distinct `spec_hash`**，即多重检验次数 M；
同一 spec 重跑不增加。`DEFAULT_FAMILY_BUDGET = 50`。

### 5.3 ArtifactManifest

[evaluation/manifest.py](../chart_pattern_recognition/evaluation/manifest.py)

```text
ArtifactManifest
├─ case_id / hypothesis_id / version / manifest_hash / created_at
├─ git: GitState(commit, dirty, dirty_files)
├─ environment: EnvironmentState(python_version, uv_lock_sha256)
├─ spec: SpecRef(path, sha256, spec_hashes)
├─ data: DataFingerprint(market, window, files, digest)
├─ command
└─ outputs: OutputRef(path, kind, rows, append_only, semantic_hash)
```

- `manifest_hash` 排除 `created_at`，同内容重复冻结不追加。
- 数据指纹只覆盖冻结窗口；窗口外新增 K 线不改变指纹。
- JSON/JSONL 用语义哈希（忽略 `generated_at/recorded_at`）；append-only 冻结 `rows + prefix_hash`。
- `verify_manifest` 只重算与比对，不写文件；工作区脏直接 `DIRTY_WORKTREE`。

---

## 6. 交易领域（L6）

### 6.1 账户 / 运行

[trading/models.py](../chart_pattern_recognition/trading/models.py)

| 对象 | 关键字段 |
| --- | --- |
| `Account` | `id/kind/venue/market/label/status/initial_balance/balance/credential_ref` |
| `StrategyRun` | `id/account_id/strategy_id/strategy_version/instrument/interval/params/per_order_notional/qty_step/min_notional/fee/slippage/max_bars/status/desired_state/last_bar_time/last_error` |

P0 只允许 `AccountKind.PAPER` 与 `Market.USDM`；同一账户同一标的只允许一个活跃运行
（SQLite 部分唯一索引 `idx_runs_active`）。

### 6.2 订单 / 成交 / 持仓 / 权益

| 对象 | 关键字段 |
| --- | --- |
| `Order` | `id/account_id/run_id/position_id/instrument/side/position_side/type/quantity/reference_price/status/reason/signal_bar_time` |
| `Fill` | `id/order_id/account_id/run_id/position_id/side/quantity/price/fee/slippage_cost/realized_pnl/ts` |
| `Position` | `id/account_id/run_id/instrument/position_side/quantity/entry_price/entry_fee/entry_time/status/exit_price/exit_time/exit_reason/realized_pnl/fees` |
| `EquitySnapshot` | `account_id/run_id/ts/balance/margin_used/unrealized/equity` |
| `Command` | `id/account_id/run_id/action/status/params/result/idempotency_key/requested_at/started_at/finished_at` |
| `RuntimeHeartbeat` | `run_id/status/last_bar_time/heartbeat_at/last_error` |

P0 每次开仓全量开、全量平；持仓 `unrealized_pnl(mark_price) = direction × (mark - entry) × qty`。

### 6.3 回放对象

[replay/session.py](../chart_pattern_recognition/replay/session.py)、[replay/trader.py](../chart_pattern_recognition/replay/trader.py)

| 对象 | 关键字段 |
| --- | --- |
| `ReplayFrame` | `index/time/snapshot` |
| `ReplayPosition` | `direction/entry_index/entry_time/entry_price/notional/stop/target/pnl/pnl_pct` |
| `ReplayFill` | `direction/entry/exit 时间与价格/pnl/exit_kind` |
| `ReplayAccount` | `index/realized/unrealized/equity/positions/opened/closed` |

`ReplaySession.length = len(df) - 1`：最后一根视为未收盘，不参与回放。
`ReplayTrader` 在策略模式下把 1 单位名义按 `unit_notional` 换算成 U；期初权益为 0。

---

## 7. 状态机

### 7.1 形态状态

```text
候选折点窗口
   │ 几何谓词通过
   ▼
forming ──(收盘突破触发线)──► confirmed
   │                              │
   └─ unconfirmed_vertex /        └─ confirmed_at_index 记录
      no_breakout
```

### 7.2 回测持仓

```text
空仓 ──entry_*──► 持仓 ──stop/target/deadline/exit_*──► 已平仓
  ▲                 │
  └── cooldown ─────┘
```

- `SINGLE`：反向入场同根先平旧仓再开新仓；同向重复忽略。
- `INDEPENDENT`：每笔独立屏障；`max_concurrent` 限制并发。
- `pyramid`：一轮一个方向，层数按 `slot_mode` 计数，组合止盈/止损可全平。

### 7.3 出场原因

`ExitKind`：`signal / manual / reverse / stop / target / timeout / open`。
交易账本 `ExitReason` 在此基础上增加 `command / reconcile`，并禁止把 `OPEN` 记账为平仓。

### 7.4 运行 / 命令

```text
RunStatus:     running ⇄ paused → stopped / error
DesiredState:  running / paused（重启后期望状态）
CommandStatus: pending → running → succeeded / failed
```

命令由 API 写入 `commands`，运行时 `claim_pending_commands` 原子认领并执行。

---

## 8. 不变式清单

| 不变式 | 守卫位置 |
| --- | --- |
| 四个信号数组等长 | `SignalFrame.__post_init__` |
| 同一根不能同时多空入场 | `engine._advance` 抛错 |
| 限价成交根不能同时有市价信号 | `_validate_limits` |
| `pyramid` 与 barriers/limits/cooldown 互斥 | `SignalFrame.__post_init__` |
| 分层份额之和必须为 1 | `ExitSpec.__post_init__` |
| 回测帧末 `open_positions` 不计入已实现统计 | `run_query` / `stats` |
| 快照只含 confirmed + as-of 可见 | `build_snapshot` |
| 证据无基线不写 0 | `EvidenceRecord` 文档与各报告 |
| 同一 `spec_hash` 的 holdout 只能消费一次 | `TrialLedger.guard_new_attempt` |
| 交易账本只有一个写者 | `TradingLedger` 设计 + 进程拓扑 |
| 同一根已收盘 K 线只推进一次 | `run.last_bar_time` 比较 |
| 账户内同一标的最多一个活跃运行 | SQLite `idx_runs_active` |

下一章：[分析引擎](04-analysis-engine.md)
