# 13 · 参考索引

本页是速查表：关键函数、模块职责、依赖、API、产物、术语。

---

## 1. 关键类与函数速查

### 1.1 指标与结构

| 符号 | 位置 | 说明 |
| --- | --- | --- |
| `alpha_trend_indicator(df, atr_multiple=1.0, period=8)` | [L17](../chart_pattern_recognition/alpha_trend_indicator.py#L17) | 输出 `alpha_value/trend/is_breakout` |
| `wilders_atr / sma_seeded_ema / money_flow_index` | [L38/L94/L139](../chart_pattern_recognition/indicators.py#L38) | 指标唯一算术实现 |
| `atr_series / ema_series` | [L31/L72](../chart_pattern_recognition/atr.py#L31) | ATR/EMA 出口 |
| `mfi_series` | [L31](../chart_pattern_recognition/oscillators.py#L31) | MFI 出口 |
| `build_zigzag_segments` | [L113](../chart_pattern_recognition/zigzag.py#L113) | 折点 + 段视图 |
| `build_zigzag` | [L179](../chart_pattern_recognition/zigzag.py#L179) | 只要折点 |
| `zigzag_indicator(df, ...)` | [L219](../chart_pattern_recognition/zigzag.py#L219) | 指标 + 折点 + 折线列 |
| `ZigzagPivot / ZigzagSegment / ZigzagResult` | [L47/L76/L95](../chart_pattern_recognition/zigzag.py#L47) | 折点值对象 |
| `build_trend_bars` | [L48](../chart_pattern_recognition/trend_bars.py#L48) | 方向段 → 趋势 K 线 |
| `detect_patterns` | [L228](../chart_pattern_recognition/patterns.py#L228) | 7 种经典形态 |
| `PatternKind / PatternStatus / PatternMatch` | [L26/L46/L146](../chart_pattern_recognition/patterns.py#L26) | 形态类型/状态/命中 |
| `build_entry_plan` | [L80](../chart_pattern_recognition/entries.py#L80) | 5 种入场变体 |
| `build_exit_plan / build_fixed_atr_plan / simulate_exit` | [L186/L273/L323](../chart_pattern_recognition/exits.py#L186) | 出场计划与成交模拟 |
| `run_pipeline` | [pipeline.py](../chart_pattern_recognition/pipeline.py) | L1–L4.0 拼装 |

### 1.2 快照与事实

| 符号 | 位置 | 说明 |
| --- | --- | --- |
| `prepare_inputs` | [L285](../chart_pattern_recognition/analysis/snapshot.py#L285) | 指标/折点/形态预计算 |
| `build_snapshot` | [L348](../chart_pattern_recognition/analysis/snapshot.py#L348) | as-of 过滤与快照构造 |
| `snapshot_from_frame` | [L463](../chart_pattern_recognition/analysis/snapshot.py#L463) | 从行情直接生成 |
| `snapshot_to_dict / snapshot_hash` | [L506/L564](../chart_pattern_recognition/analysis/snapshot.py#L506) | 稳定序列化/哈希 |
| `pivot_facts_at / structure_state_series` | [L576/L724](../chart_pattern_recognition/analysis/snapshot.py#L576) | 可见折点/结构序列 |
| `build_guidance` | [L85](../chart_pattern_recognition/analysis/guidance.py#L85) | 恒 `no_trade` 的指导 |
| `detect_setups` | [L83](../chart_pattern_recognition/analysis/setups.py#L83) | S1/S2/S3 |
| `build_raw_legs / build_structures / detect_structure_breakouts` | [L266/L322/L375](../chart_pattern_recognition/analysis/market_structure.py#L266) | MSF |
| `build_liquidity_pools / untapped_pools` | [L81/L174](../chart_pattern_recognition/analysis/liquidity.py#L81) | 流动性池 |
| `detect_sweep_events` | [L154](../chart_pattern_recognition/analysis/liquidity_sweep.py#L154) | 扫单 |
| `detect_fvgs / active_fvgs_by_bar` | [L87/L157](../chart_pattern_recognition/analysis/fvg.py#L87) | FVG |
| `detect_divergences` | [L137](../chart_pattern_recognition/analysis/divergence.py#L137) | 背离 |
| `simulate_barrier` | [L72](../chart_pattern_recognition/analysis/barriers.py#L72) | 屏障模拟 |
| `assert_asof_invariance` | [invariance.py](../chart_pattern_recognition/analysis/invariance.py) | 未来污染审计 |
| `build_trade_card / monitor_trade` | [trade_card.py](../chart_pattern_recognition/analysis/trade_card.py)、[paper_monitor.py](../chart_pattern_recognition/analysis/paper_monitor.py) | P3/P4 |

### 1.3 回测

| 符号 | 位置 | 说明 |
| --- | --- | --- |
| `SignalFrame / Barriers / LimitFills / PyramidPlan` | [L295/L122/L250/L171](../chart_pattern_recognition/strategy/contracts.py#L295) | 信号契约 |
| `StrategyTrade / OpenPosition / BacktestOutcome` | [L384/L418/L441](../chart_pattern_recognition/strategy/contracts.py#L384) | 成交/持仓/结果 |
| `BacktestStepper` | [L158](../chart_pattern_recognition/strategy/engine.py#L158) | 逐根状态机 |
| `run_backtest` | [L543](../chart_pattern_recognition/strategy/engine.py#L543) | 跑完整段 |
| `list_strategies / get_strategy / resolve_params` | [L85/L89/L97](../chart_pattern_recognition/strategy/registry.py#L85) | 注册表 |
| `run_query` | [L155](../chart_pattern_recognition/strategy/service.py#L155) | 回测编排 + Holdout |
| `summarize_trades / equity_curve / classify_strategy` | [L116/L201/L224](../chart_pattern_recognition/strategy/stats.py#L116) | 统计/Tier |
| `derive_status` | [L50](../chart_pattern_recognition/strategy/status.py#L50) | 研究台状态 |
| `run_suite / write_strategy_evidence` | [report.py](../chart_pattern_recognition/strategy/report.py) | 跨数据集证据 |

### 1.4 研究

| 符号 | 位置 | 说明 |
| --- | --- | --- |
| `Episode / build_episodes / build_episode` | [L71/L98/L167](../chart_pattern_recognition/evaluation/episodes.py#L71) | 三重屏障样本 |
| `summarize / compare` | [L73/L87](../chart_pattern_recognition/evaluation/stats.py#L73) | 分布/lift |
| `bh_adjust` | [L68](../chart_pattern_recognition/evaluation/setup_registry.py#L68) | BH-FDR |
| `classify_tier` | [L16](../chart_pattern_recognition/evaluation/setup_registry.py#L16) | Tier |
| `EvidenceRecord / spec_hash_of` | [L39/L99](../chart_pattern_recognition/evaluation/evidence.py#L39) | 证据行/哈希 |
| `TrialRecord / TrialLedger` | [L30/L88](../chart_pattern_recognition/evaluation/ledger.py#L30) | 台账 |
| `build_setup_dataset` | [L81](../chart_pattern_recognition/evaluation/setup_samples.py#L81) | Setup → Episode + 基线 |
| `SampleRecord / write_samples` | [L37/L164](../chart_pattern_recognition/evaluation/samples.py#L37) | 逐笔样本 |
| `build_manifest / verify_manifest` | [L221/L261](../chart_pattern_recognition/evaluation/manifest.py#L221) | 冻结/校验 |
| `walk_forward` | [L78](../chart_pattern_recognition/evaluation/walk_forward.py#L78) | 分层 walk-forward |
| `plan_batch / apply_priors` | [L135/L107](../chart_pattern_recognition/evaluation/generator.py#L135) | 批次生成 |

### 1.5 服务与执行

| 符号 | 位置 | 说明 |
| --- | --- | --- |
| `app` | [L180](../chart_pattern_recognition/server/app.py#L180) | FastAPI 实例 |
| `load_ohlcv / load_ohlcv_range` | [L64/L79](../chart_pattern_recognition/server/quotes.py#L64) | 行情读取 |
| `KlineStore` | [L73](../chart_pattern_recognition/server/klines_store.py#L73) | parquet 缓存 |
| `build_study_datasets` | [studies.py](../chart_pattern_recognition/server/studies.py) | 批量 study |
| `TradingLedger / record_execution / submit_command` | [L635/L833/L1010](../chart_pattern_recognition/trading/ledger.py#L635) | 账本 |
| `PaperBroker.open_position / close_position / equity` | [L65/L187/L278](../chart_pattern_recognition/trading/paper.py#L65) | 模拟撮合 |
| `TradingRuntime.tick / step_run / run_forever` | [L110/L158/L290](../chart_pattern_recognition/trading/runtime.py#L110) | 运行时 |
| `ReplaySession` | [L39](../chart_pattern_recognition/replay/session.py#L39) | 市场视图 |
| `ReplayTrader` | [L83](../chart_pattern_recognition/replay/trader.py#L83) | 持仓视图 |
| `main / build_parser` | [L240/L31](../chart_pattern_recognition/cli/app.py#L240) | CLI 入口 |

---

## 2. Python 模块总表

### 2.1 根模块（15）

| 模块 | 职责 |
| --- | --- |
| `alpha_trend_indicator.py` | L1 AlphaTrend 指标 |
| `atr.py` | ATR/EMA 叶子出口 |
| `oscillators.py` | MFI 叶子出口 |
| `indicators.py` | ATR/EMA/MFI 唯一算术实现 |
| `zigzag.py` | 趋势段 → 折点 |
| `trend_bars.py` | 方向段 → 趋势 K 线 |
| `patterns.py` | 经典形态识别 |
| `entries.py` | 入场变体 |
| `exits.py` | 出场计划/成交模拟 |
| `pipeline.py` | L1–L4.0 拼装 |
| `instruments.py` | 行情身份 |
| `intervals.py` | 周期与时间网格 |
| `evidence_tier.py` | Tier 词表 |
| `data_probe.py` | 衍生品端点探测 |
| `paper_demo.py` | P3/P4 demo |

### 2.2 `analysis/`（36）

| 模块 | 职责 |
| --- | --- |
| `barriers.py` | 屏障模拟 |
| `cases.py` | ETH case fixture |
| `compression.py` | 破位前压缩比 |
| `dealing_range.py` | 溢价/折价区间 |
| `decision_log.py` | 决策 JSONL |
| `divergence.py` | 背离 |
| `event.py` | PRIMARY/CONTROL |
| `fib_retrace_stats.py` | Fib 回撤统计 |
| `fvg.py` | 公允价值缺口 |
| `guidance.py` | 最小指导 |
| `hypotheses.py` | 假设注册 |
| `invariance.py` | as-of 审计 |
| `labels.py` | HH/HL/LH/LL/EQH/EQL/NA |
| `liquidity.py` | 流动性池 |
| `liquidity_sweep.py` | 扫单 |
| `market_structure.py` | MSF |
| `order_block.py` | 订单块 |
| `paper_monitor.py` | paper 监控 |
| `pools.py` | 对侧摆动点池 |
| `price_zigzag.py` | 价格-only ZigZag |
| `range.py` | 区间上下文 |
| `retest.py` | 破位回抽 |
| `setups.py` | S1/S2/S3 |
| `snapshot.py` | as-of 快照 |
| `structure_breakout.py` | 折点 BOS/CHoCH |
| `structure_events.py` | 摆动点 BOS/CHoCH |
| `structure_health.py` | SHI v1 |
| `structure_stats.py` | 三笔结构/包含 |
| `structure_transition.py` | SHI v2 转移表 |
| `swings.py` | 分形摆动点 |
| `time_patterns.py` | 时段规律 |
| `trade_card.py` | paper/live 卡 |
| `trend_channel.py` | 趋势通道 |
| `trend_speed.py` | 趋势速度 |
| `trendline.py` | 两点趋势线 |
| `zone_entry.py` | H3 区间入场 |

### 2.3 `evaluation/`（67）

**底座**：`episodes.py`、`stats.py`、`setup_samples.py`、`rule_stats.py`、`walk_forward.py`、
`history.py`、`corpus.py`。

**证据/台账/审计**：`evidence.py`、`ledger.py`、`samples.py`、`spec.py`、`generator.py`、
`setup_registry.py`、`manifest.py`、`reviews.py`。

**证据报告**：`setup_report.py`、`zone_entry_report.py`、`liquidity_sweep_report.py`、
`order_block_report.py`、`smc_lth_report.py`、`divergence_report.py`、`generated_report.py`、
`range_ablation.py`。

**预注册/诊断**：`msf_break_report.py`、`msf_incremental_report.py`、`retest_report.py`、
`compression_report.py`、`level_bos_direction_report.py`、`perp_bos_funding_report.py`、
`structure_breakout_report.py`、`structure_scan.py`、`trend_breakout_retest.py`、
`breakout_filters.py`、`structural_exits.py`、`trailing_exits.py`、`pct_brackets.py`、
`exit_variants.py`、`pattern_confluence.py`、`mtf_pullback.py`、`fvg_entry.py`、`fvg_hold.py`、
`trendline_report.py`、`trendline_wide.py`、`fib_retrace_report.py`、`structure_stats_report.py`、
`shi_transition_report.py`、`shi_walkforward.py`、`convergence_base_rate.py`、
`convergence_forward.py`、`perp_bos_forward.py`、`time_pattern_report.py`、`trend_baseline.py`、
`boundary_momentum.py`、`range_false_break.py`、`smc_ob_v2.py`、`excess_r.py`、
`alpha_breakout_1m_session.py`、`alpha_breakout_5m.py`、`alpha_breakout_structure.py`、
`alpha_ema200_pyramid.py`、`alpha_htf_pyramid_oos.py`、`entry_exit_matrix.py`、
`entry_exit_report.py`、`pattern_exits.py`、`pattern_report.py`、`walk_forward_report.py`、
`trade_review.py`。

### 2.4 `strategy/`（17 + 21 builtins）

核心：`contracts.py`、`engine.py`、`registry.py`、`service.py`、`data.py`、`stats.py`、
`status.py`、`report.py`、`htf.py`、`levels.py`、`money_management.py`、`money_report.py`、
`errors.py`。

报告：`alpha_breakout_no_overlap_report.py`、`alpha_breakout_no_overlap_levels_report.py`、
`alpha_double_break_fvg_report.py`、`alpha_zigzag_fvg_pullback_report.py`。

`builtins/`：`alpha_accel_rebound`、`alpha_breakout_no_overlap`、`alpha_double_break`（V1–V6）、
`alpha_double_break_fvg`、`alpha_ema200_pyramid`、`alpha_fade`、`alpha_fade_pyramid`、
`alpha_flip`、`alpha_htf_pyramid`、`alpha_regime_fade`、`alpha_segment`、`alpha_trend_pyramid`、
`alpha_zigzag_fvg_pullback`、`breakout_trend`、`daily_bias_structure`、`htf_pullback`（V1–V3）、
`setups`、`smc`、`smc_structure_fvg`、`symmetric_triangle`、`trendline`、`zone`。

### 2.5 `server/`（15）

| 模块 | 职责 |
| --- | --- |
| `app.py` | FastAPI 主应用与主路由 |
| `schemas.py` | 主 DTO |
| `quotes.py` | 行情三层缓存读取 |
| `klines_store.py` | parquet 缓存/缺口 |
| `binance.py` | Binance 公共客户端 |
| `cache.py` | 进程内 TTL + 单飞 |
| `keepalive.py` | 连接保活 |
| `studies.py` | 批量指标组装 |
| `research.py` | 研究只读 |
| `audit.py` | 审计 API |
| `review.py` | 复盘 API |
| `trading.py` | 交易 API |
| `trading_schemas.py` | 交易 DTO |
| `replay.py` | 回放会话服务 |
| `replay_schemas.py` | 回放 DTO |

### 2.6 `trading/`（8）

`enums.py`、`models.py`、`ledger.py`、`paper.py`、`runtime.py`、`service.py`、`feed.py`、
`errors.py`。

### 2.7 `replay/`、`review/`、`cli/`、`migrations/`

- `replay/`：`session.py`（市场视图）、`trader.py`（持仓视图）。
- `review/`：`dataset.py`、`metrics.py`、`annotations.py`、`models.py`、`enums.py`、`ids.py`。
- `cli/`：`app.py`、`commands.py`、`loader.py`、`view.py`、`render.py`、`triangle.py`、
  `timeparse.py`、`plotext_chart.py`、`errors.py`。
- `migrations/`：`instruments.py`（旧裸 symbol → `market/symbol`）。

---

## 3. 前端模块总表

### 3.1 入口/基础

`main.ts`、`api.ts`、`types.ts`、`instrument.ts`、`timeframes.ts`、`prefs.ts`、
`workspaceState.ts`、`layout.ts`、`themedSelect.ts`、`addMenu.ts`、`timeframeMenu.ts`、
`settingsDialog.ts`、`confirmDialog.ts`、`clipboard.ts`。

### 3.2 图表

`chart.ts`、`chartWorkspace.ts`、`floatingChart.ts`、`chartContextMenu.ts`、`chartSync.ts`、
`patternLayer.ts`、`smcLayer.ts`、`sessionLayer.ts`、`structureHealthLayer.ts`、
`trendSpeedLayer.ts`、`tradeMarkerLayer.ts`、`reviewLayer.ts`、`selectionLayer.ts`、
`selectionOverlay.ts`、`trendChart.ts`、`trendChannel.ts`、`trendAxis.ts`、`trendReadout.ts`、
`priceAxisTip.ts`、`timeAxis.ts`。

### 3.3 指标/策略/交易

`indicators.ts`、`indicatorInstances.ts`、`indicatorStudies.ts`、`indicatorRender.ts`、
`indicatorReadouts.ts`、`studyWorkspace.ts`、`strategyResults.ts`、`strategyMarkers.ts`、
`tradeMarkers.ts`、`tradeRows.ts`、`tradeReport.ts`、`tradingPanel.ts`、`tradingApi.ts`、
`tradingFormat.ts`、`backtestApi.ts`、`researchApi.ts`。

### 3.4 绘图/回放/复盘

`drawings.ts`、`drawingController.ts`、`drawingLayer.ts`、`measure.ts`、`positionTool.ts`、
`rangeSelection.ts`、`replay.ts`、`replayPanel.ts`、`replayApi.ts`、`replayChart.ts`、
`review.ts`、`reviewApi.ts`、`reviewIntervals.ts`。

### 3.5 其他

`markerMerge.ts`、`priceFormat.ts`、`numberFormat.ts`、`sessions.ts`、`style.css`、
`index.html`、`vite-env.d.ts`。

---

## 4. API 速查

| 方法 | 路径 | 关键参数 |
| --- | --- | --- |
| GET | `/api/chart` | `market*`, `symbol`, `interval`, `limit`, `start`, `end`, `pattern_min_score` |
| GET | `/api/trend-bars` | + `atr_period`, `atr_multiple` |
| POST | `/api/studies` | `market/symbol/interval/limit/start/end/studies[]` |
| GET | `/api/analysis` | 同 chart（无 start/end） |
| GET | `/api/strategies` | — |
| POST | `/api/backtest` | `strategy_id/symbol/market/interval/params/bars/segment/...` |
| POST | `/api/replay/session` | `mode/strategy_id/account_notional/bars/...` |
| POST | `/api/replay/step` | `session_id/index/manual[]` |
| DELETE | `/api/replay/session/{id}` | — |
| GET | `/api/research/strategies` | — |
| GET | `/api/research/overview` | — |
| GET | `/api/research/trials` | — |
| GET | `/api/audit/cases` | — |
| GET | `/api/audit/cases/{id}` | — |
| POST | `/api/audit/cases/{id}/freeze` | — |
| POST | `/api/audit/cases/{id}/verify` | — |
| POST | `/api/audit/cases/{id}/reviews` | `manifest_hash/status/findings/...` |
| GET | `/api/review/datasets` | — |
| GET | `/api/review/datasets/{id}/trades` | — |
| GET | `/api/review/datasets/{id}/trades/{trade}/metrics` | `interval` |
| POST | `/api/review/datasets/{id}/annotations` | `trade_id/reviewed/skipped/process/note` |
| GET/POST | `/api/trading/accounts` | `include_archived` / `label/initial_balance/kind/market` |
| GET/POST | `/api/trading/runs` | `account_id` / `CreateRunRequest` |
| POST | `/api/trading/runs/{id}/commands` | `action/idempotency_key` |
| POST | `/api/trading/accounts/{id}/kill-switch` | `idempotency_key` |
| GET | `/api/trading/positions` | `account_id/run_id/active/limit` |
| GET | `/api/trading/orders` | `account_id/run_id/limit` |
| GET | `/api/trading/equity` | `account_id*/run_id/limit` |
| GET | `/api/trading/commands` | `account_id/run_id/limit` |
| GET | `/api/trading/overview` | — |
| GET | `/api/trading/health` | — |

`*` = 必填。

---

## 5. 依赖关系

```text
alpha_trend_indicator ──► atr ──► indicators
                     └──► oscillators ──► indicators

zigzag ──► alpha_trend_indicator
patterns ──► zigzag(值对象)
entries ──► patterns
exits ──► patterns
pipeline ──► zigzag + atr + evaluation/episodes
trend_bars ──► alpha_trend_indicator

analysis/snapshot ──► zigzag + atr + patterns + analysis/range
analysis/setups ──► snapshot + range
analysis/guidance ──► snapshot
analysis/barriers ──► 无
analysis/swings ──► zigzag(值对象)
analysis/structure_events ──► swings
analysis/structure_breakout ──► zigzag
analysis/market_structure ──► structure_stats
analysis/liquidity ──► swings
analysis/liquidity_sweep ──► swings + barriers
analysis/order_block ──► swings + barriers
analysis/fvg ──► 无
analysis/divergence ──► swings + labels + zigzag
analysis/price_zigzag ──► swings + zigzag
analysis/trendline / trend_channel / trend_speed ──► zigzag
analysis/zone_entry ──► atr
analysis/invariance / decision_log ──► snapshot

strategy/contracts ──► 无
strategy/engine ──► contracts
strategy/levels ──► zigzag
strategy/htf ──► zigzag + analysis
strategy/data ──► server/klines_store(continuous_start)
strategy/service ──► engine + registry + data + stats + evaluation/{ledger,evidence}
strategy/stats ──► contracts + evaluation/stats
strategy/status ──► evaluation/{evidence,ledger}
builtins ──► alpha_trend_indicator / zigzag / analysis/* / contracts

evaluation/episodes ──► analysis/barriers + zigzag
evaluation/stats ──► 无（纯统计）
evaluation/setup_samples ──► setups + episodes
evaluation/setup_registry ──► evidence
evaluation/samples ──► episodes + setup_samples
evaluation/manifest ──► evidence
evaluation/history ──► server/binance（唯一跨层例外）

server/app ──► analysis/* + patterns + strategy/* + replay + server/*
server/quotes ──► klines_store + binance + cache + keepalive
server/trading ──► trading/{ledger,service}
trading/feed ──► server/quotes + klines_store
trading/runtime ──► strategy/{engine,registry} + paper + ledger

cli ──► server(数据层) + analysis/snapshot + patterns + zigzag
replay/session ──► analysis/snapshot
replay/trader ──► strategy/{engine,contracts}
review/* ──► instruments/intervals（不触网）
```

---

## 6. 产物索引

| 路径 | 生产者 | 说明 |
| --- | --- | --- |
| `evidence/setup_evidence.json` | `setup_report.py` | S1/S2/S3 |
| `evidence/zone_entry.json` | `zone_entry_report.py` | H3 |
| `evidence/liquidity_sweep.json` | `liquidity_sweep_report.py` | SMC1 |
| `evidence/order_block.json` | `order_block_report.py` | SMC2 |
| `evidence/smc_lth.json` | `smc_lth_report.py` | LTH |
| `evidence/divergence.json` | `divergence_report.py` | 背离 |
| `evidence/range_ablation.json` | `range_ablation.py` | 探索分层 |
| `evidence/generated_batch.json` | `generated_report.py` | 生成批次 |
| `evidence/trials.jsonl` | 各证据报告 / `run_query` holdout | 台账 |
| `evidence/samples/*.jsonl` | 各证据报告 | 逐笔样本 |
| `evidence/cases.json` | 人工维护 | 审计案件 |
| `evidence/manifests/*.jsonl` | 审计 API | 冻结指纹 |
| `evidence/audits.jsonl` | 审计 API | 人工审计 |
| `.data/trade-review/*.md/.json` | 诊断脚本 | 报告 |
| `.data/trade-review/*_LEDGER.jsonl` | 前向脚本 | paper 台账 |
| `.data/review/{dataset}/annotations.jsonl` | 复盘 API | 标注 |
| `.data/trading/trading.db` | 交易运行时 | 账本 |
| `.data/klines/**/*.parquet` | 行情层 | K 线缓存 |

---

## 7. 术语表

| 术语 | 含义 |
| --- | --- |
| AlphaTrend | ATR 通道 + MFI 方向的棘轮线 |
| ATR | Wilder 平均真实波幅；风险单位 |
| Zigzag | 趋势段极值连成的折线 |
| 折点 / Pivot | 段内极值；`confirm_index` 才可知 |
| as-of | 只用某根及之前的数据 |
| forming | 未确认形态，可能被未来改写 |
| Setup | 折点上的可证伪假设（S1/S2/S3） |
| Episode | 一段结构的假设性交易（三重屏障） |
| MFE/MAE | 最大有利/不利偏移 |
| R | 以入场到止损距离归一的风险单位 |
| 屏障 | 止损/止盈/时间三档 |
| Tier | 证据结论等级 |
| M | 多重检验次数（distinct spec_hash） |
| Holdout | 后 30% 时间窗，只能消费一次 |
| FDR | Benjamini-Hochberg 多重检验校正 |
| Manifest | 代码/数据/产物的稳定指纹 |
| Paper | 本地模拟盘 |
| 单写者 | 交易账本只有运行时写 |
| SMC | 流动性/订单块/结构突破 |
| MSF | 市场结构框架（笔/三笔结构/重叠） |
| FVG | 公允价值缺口 |
| SHI | 结构健康度 |
| H3 | 4h 趋势 + 1h 回调区间入场 |

---

## 8. 规模与统计

| 指标 | 数值 |
| --- | --- |
| 生产 Python 行数 | 约 77,899 |
| 测试 Python 行数 | 约 45,179 |
| 测试文件 | 175 |
| 测试函数 | 约 2,074 |
| 前端 TS 行数 | 约 26,579 |
| 前端测试 | 24 |
| 内置策略 | 33 |
| HTTP 端点 | 30 |
| `.memory` 文档 | 41 |
| `evidence/` 证据 JSON | 8 类 + 台账/样本/审计 |

---

## 9. 相关文档

- 用户手册：[README.md](../README.md)
- CLI 手册：[CLI/README.md](../CLI/README.md)
- 工程规范：[AGENTS.md](../AGENTS.md)
- 架构设计：[.memory/01-system-architecture.md](../.memory/01-system-architecture.md)
- 领域模型：[.memory/02-domain-model.md](../.memory/02-domain-model.md)
- 编码设计：[.memory/03-coding-design.md](../.memory/03-coding-design.md)
- 评估方法：[.memory/04-evaluation.md](../.memory/04-evaluation.md)
- 研究日志：[.memory/05-research-log.md](../.memory/05-research-log.md)
- 预注册：`.memory/06`–`.memory/41`

返回：[Wiki 首页](README.md)
