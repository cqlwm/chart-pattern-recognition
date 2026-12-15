# 10 · 前端终端

`web/` 是一个**无框架**的 TypeScript 单页应用：Vite 构建，lightweight-charts v5 渲染，
所有业务计算在 Python 侧，前端只做展示、交互与本地状态。

```text
index.html（顶栏 / 侧栏 / 抽屉 / 图例 / 底部结果）
   │
main.ts（应用编排，约 3,500 行）
   ├─ ChartWorkspace ── ChartPane ── ChartView（lightweight-charts）
   ├─ DrawingController + DrawingLayer
   ├─ AddMenu / 指标实例 / studies 同步
   ├─ 策略回测 / 结果抽屉
   ├─ TradingPanel / ReplayPanel / ReviewController
   └─ prefs / workspaceState / sessions / layout（纯逻辑，可 Node 测试）
```

---

## 1. 构建与运行

[web/package.json](../web/package.json)

| 命令 | 行为 |
| --- | --- |
| `npm run dev` | Vite 开发服务器（5173），`/api` 代理到 `127.0.0.1:8000` |
| `npm run build` | `tsc --noEmit && vite build` |
| `npm run preview` | 预览构建产物（4173），同样代理 `/api` |
| `npm run typecheck` | `tsc --noEmit` |
| `npm run test` | 依次执行 24 个 `node src/*.test.ts` |

[vite.config.ts](../web/vite.config.ts)：

- `server.port=5173`、`preview.port=4173`。
- `/api` 代理到 `http://127.0.0.1:8000`，`changeOrigin=true`。
- Rollup 入口 `index.html`。

[tsconfig.json](../web/tsconfig.json)：`strict`、`noUnusedLocals/Parameters`、
`noUncheckedIndexedAccess`、`verbatimModuleSyntax`、`allowImportingTsExtensions`、`noEmit`。

依赖只有 `lightweight-charts ^5.2.1`；开发依赖 `typescript ^7`、`vite ^8`。

---

## 2. 应用编排：main.ts

[main.ts](../web/src/main.ts) 是前端唯一的大型编排文件，按关注点可分为：

| 关注点 | 代表函数/区域 |
| --- | --- |
| 启动与恢复 | 模块底部 `restorePrefs()`、`applyTrendInputs()`、`activatePane()`、`load()`、`initStrategies()` |
| 行情加载 | `load()`、`loadActivePane()`、`loadPane()`、`applyPaneChart()` |
| 历史补齐 | `loadMoreHistory()`、`earlierHistoryStart()` / `historyExtends()` |
| 自动刷新 | `canAutoRefresh()`、`scheduleAutoRefresh()`、`runAutoRefresh()`、`refreshPane()` |
| 分析面板 | `renderAnalysis()`、`renderQuality()`、`renderLevels()`、`renderReasons()`、`renderScenarios()` |
| 形态面板 | `renderPatterns()`、`applyFilter()`、`createPatternItem()` |
| 趋势模式 | `loadTrend()`、`renderTrend()`、`switchChartMode()`、`applyModeUi()` |
| 自选列表 | `renderWatchlist()`、`refreshWatchlistQuotes()`、`addCurrentToWatchlist()` |
| 指标实例 | `addIndicator()`、`removeIndicator()`、`applyIndicatorsToPane()`、`syncPaneStudies()` |
| 图例 | `renderLegend()`、`applyIndicatorReadouts()`、`openIndicatorSettings()` |
| 策略 | `runStrategy()`、`addStrategy()`、`rerunStrategies()`、`openStrategySettings()`、`focusTrade()` |
| 绘图 | `DrawingController` 接线、`renderDrawingsOnPane()`、`renderDrawingsOnAllPanes()` |
| 回放/交易/复盘 | `ReplayPanel`、`TradingPanel`、`ReviewController` 接线 |
| 持久化 | `persistIndicators()`、`persistStrategies()`、`restorePrefs()` |

启动顺序（模块底部）：

```text
restorePrefs()
applyTrendInputs()
updateLayoutUi()
activatePane(workspace.active)
setSidePanel("none")
applyModeUi()
setAutoRefresh(loadAutoRefresh())
initStrategies()        // 拉取策略注册表
refreshTrials()         // 研究台账
if (!review.openFromHash()) load()
```

`load()` 会：

1. 解析 symbol/interval，保存偏好。
2. 清空选区。
3. 趋势模式走 `loadTrend()`；时间模式对每个可见面板 `Promise.all(loadPane(...))`。
4. 活动面板额外加载 analysis 与重跑策略。
5. 重新计时自动刷新。

`loadPane()`：

- 构造 `ChartQuery`（market/symbol/interval/limit/patternMinScore）。
- `fetchChart` + `fetchAnalysis`（活动面板）。
- `applyPaneChart()` 渲染、更新 header、活动面板全局态。
- 应用指标、异步 `syncPaneStudies()`。
- 绘图与选区只对活动面板处理。

---

## 3. 图表层

### 3.1 ChartView

[chart.ts](../web/src/chart.ts)（约 46KB）

封装 lightweight-charts 的创建、数据更新、叠加层与交互：

| 能力 | 方法 |
| --- | --- |
| 渲染主图 | `render(data)` |
| 指标叠加 | `setOverlayLine`、`syncOverlays`、`setOverlayVisible`、`removeOverlay` |
| 标记 | `syncMarkerContributions` |
| 成交量 | `setVolume` |
| 形态 | `focusPattern`、`clearPattern` |
| 策略/交易/复盘 | `setStrategyOverlays`、`setTradingOverlay`、`setReviewOverlay` |
| SMC/时段/结构健康/趋势速度 | `setSmcVisible`、`setSessionVisible`、`setStructureHealth`、`setTrendSpeedVisible` |
| 坐标换算 | `timeToX`、`priceToY`、`timeAtX`、`priceAtY`、`snapDrawingPoint` |
| 视图 | `fitContent`、`visibleTimeWindow`、`setVisibleTimeWindow`、`firstBarTime`、`lastBarTime` |
| 事件 | `subscribeCrosshairTime`、`subscribeVisibleTimeWindow`、`subscribeLayout` |
| 回放 | `setReplayPinned` |
| 生命周期 | `dispose` |

内部持有多个专用 layer：`PatternLayer`、`ReviewLayer`、`SmcLayer`、`SessionLayer`、
`StructureHealthLayer`、`TradeMarkerLayer`、`TrendSpeedLayer`。

### 3.2 多图工作区

[chartWorkspace.ts](../web/src/chartWorkspace.ts)、[layout.ts](../web/src/layout.ts)

- 布局：`1x1` / `2x1` / `1x2` / `2x2`，最多 4 个面板。
- `ChartWorkspace`：布局、面板 DOM、`ChartView` 实例、活动面板、跨面板联动。
- `ChartPane`：每个面板的 instrument/interval/data/query/analysis/studyWorkspace/seq/loading。
- 新面板默认周期阶梯：以活动周期为锚点，两图取“高两级 + 当前”，四图取
  “高两级 + 当前 + 低两级 + 低三级”。
- 同步：十字光标、时间范围、指标显示；`setSync()` / `alignTimeRanges()`。
- 工作区状态持久化在 `cpr.workspace.v1`。

### 3.3 浮窗与跨周期

[floatingChart.ts](../web/src/floatingChart.ts)、[rangeSelection.ts](../web/src/rangeSelection.ts)

- 主图拖出时间/价格矩形 → 选择目标周期 → 浮窗显示同段目标周期 K 线。
- 浮窗先取 120 根前置上下文算指标，再锁定可视范围。
- 选区过短时至少展示 6 根目标周期 K 线。
- 目标周期超过 4,500 根时禁用并提示缩小选区。
- 可复制 Zigzag 结构（起止时间/价格/标签/段高段低，TSV）。

### 3.4 绘图

[drawings.ts](../web/src/drawings.ts)、[drawingController.ts](../web/src/drawingController.ts)、
[drawingLayer.ts](../web/src/drawingLayer.ts)

工具：`measure`、`long-position`、`short-position`、`trend-line`、`ray`、`extended-line`、
`horizontal-ray`、`horizontal-line`、`vertical-line`、`cross-line`、`arrow`、`rectangle`。

- `drawings.ts`：数据模型、工具规格、屏幕几何、命中检测、规范化（纯函数）。
- `drawingController.ts`：左侧工具栏、两次单击定点、选择/拖动/删除；
  工具模式用透明捕获层接管手势；光标模式在捕获阶段做命中检测。
- `drawingLayer.ts`：canvas 渲染、磁吸、拖动中的临时几何。
- 作用域：`cpr.drawings.v2:{market}:{symbol}:{interval}`；v1 自动迁移。
- 磁吸开关 `cpr.drawing-magnet.v1`。

### 3.5 时段与轴

- [sessions.ts](../web/src/sessions.ts)：Asia/London/New York/London close 时段窗口、
  高低点、裁剪；`sessionLayer.ts` 绘制。
- [timeAxis.ts](../web/src/timeAxis.ts)：时间刻度与跨周期映射。
- [trendAxis.ts](../web/src/trendAxis.ts)：趋势 K 线横轴（段序号）。
- [priceFormat.ts](../web/src/priceFormat.ts) / [numberFormat.ts](../web/src/numberFormat.ts)：价格与百分比格式。

---

## 4. 指标与 studies

### 4.1 指标目录

[indicators.ts](../web/src/indicators.ts)

| id | 名称 | 来源 | 可多实例 |
| --- | --- | --- | --- |
| `alpha_trend` | AlphaTrend | study | 是 |
| `zigzag` | Zigzag | study | 是 |
| `trend_channel` | 趋势通道 | study | 是 |
| `structure_health` | 结构健康度 | study | 是 |
| `smc` | SMC | layer | 否 |
| `session` | 时段 | layer | 否 |
| `ema` | EMA | local（前端计算） | 是 |
| `volume` | 成交量 | local | 否 |

### 4.2 实例模型

[indicatorInstances.ts](../web/src/indicatorInstances.ts)

```ts
IndicatorInstance { instanceId, def, params, visible }
StoredIndicatorInstance { instanceId, defId, params, visible }
```

- 最多 20 个实例（`MAX_INDICATOR_INSTANCES`）。
- `sanitizeIndicatorParams`、`parseStoredIndicatorInstances`、`restoreIndicatorInstances`。
- v1 → v2 迁移：`migrateLegacyIndicatorStates`。
- 持久化：`cpr.indicators.v2`（旧 `cpr.indicators.v1` 首次读取自动迁移）。

### 4.3 studies 同步

[indicatorStudies.ts](../web/src/indicatorStudies.ts)、[studiesApi.ts](../web/src/studiesApi.ts)

- 只把 `source=study` 的实例转成 `{kind, period, atr_multiple}`。
- 按 `kind:period:atr_multiple(6 位小数)` 去重；隐藏实例也保留，避免切换显隐重新请求。
- 请求窗口参数必须与产生当前 chart 的 `ChartQuery` 完全一致。
- `studyWorkspace.ts` 缓存每个面板的 datasets；`indexStudyDatasets`、`studiesWindowMatches`。
- `indicatorRender.ts` 把 study 数据转成叠加线与标记；`indicatorReadouts.ts` 给图例实时读数。

---

## 5. 策略结果

[strategyResults.ts](../web/src/strategyResults.ts)、[strategyMarkers.ts](../web/src/strategyMarkers.ts)、
[backtestApi.ts](../web/src/backtestApi.ts)

- `fetchStrategies()` 读 `/api/strategies`；`runBacktest()` 读 `/api/backtest`。
- 结果抽屉三个页签：
  - 概览：净收益、胜率、均值/中位、CI、回撤、多空拆分、成本、R 指标。
  - 交易：交易清单，支持复制完整报告（`tradeReport.ts`）、跳转图表（`focusTrade`）。
  - 研究记录：`fetchTrials()` 读 `/api/research/trials`，按当前策略族过滤。
- 策略参数、回测窗口、成本、显隐、选中项持久化在 `cpr.strategies.v1`。
- 结果本身不落盘。
- 图表标记：`strategyMarkers.ts` 把成交/持仓转成 marker；`tradeMarkerLayer.ts` 绘制。

---

## 6. 交易台

[tradingPanel.ts](../web/src/tradingPanel.ts)、[tradingApi.ts](../web/src/tradingApi.ts)、
[tradingFormat.ts](../web/src/tradingFormat.ts)

- 创建模拟账户、选择策略/周期/单次名义、创建运行。
- 运行列表：状态、在线、持仓、盈亏、图表开关、详情。
- 详情：配置、持仓、订单、权益曲线、命令历史。
- 账户级 kill switch。
- 主图订单标记：多 `B` 绿、空 `S` 红、平 `C`、未平 `H` 琥珀。
- 运行时离线提示；命令排队。
- 格式化纯函数在 `tradingFormat.ts`，可 Node 测试。

---

## 7. 回放与复盘

### 7.1 回放

[replayPanel.ts](../web/src/replayPanel.ts)、[replay.ts](../web/src/replay.ts)、
[replayApi.ts](../web/src/replayApi.ts)、[replayChart.ts](../web/src/replayChart.ts)

- 创建会话（manual/strategy）、播放/暂停/变速/跳转、手动买卖、改止损/止盈。
- `ReplayPlayer` 管理计时器与速度；`createBrowserTimer` 可注入测试。
- `replayChart.ts` 把帧数据映射成图表数据。
- 回放时图表锁定，不随自动刷新移动。

### 7.2 复盘台

[review.ts](../web/src/review.ts)、[reviewApi.ts](../web/src/reviewApi.ts)、
[reviewLayer.ts](../web/src/reviewLayer.ts)、[reviewIntervals.ts](../web/src/reviewIntervals.ts)

- 左侧队列 / 中间主图 / 右侧详情；复用主图 `ChartView`。
- 数据集、交易队列、单笔指标、人工标注。
- 可切换复盘周期；`reviewLayer` 绘制入场/出场/MAE/MFE。
- 快捷键只在复盘模式激活且焦点不在输入控件时接管。
- 入口可由 hash 打开（`review.openFromHash()`），便于分享。

---

## 8. 本地状态

[prefs.ts](../web/src/prefs.ts) 统一管理 localStorage；不可用时静默降级。

| Key | 内容 |
| --- | --- |
| `cpr.prefs.v1` | 上次 symbol/market/interval |
| `cpr.view.v1:{scope}` | 每个面板的 `barSpacing/rightOffset` |
| `cpr.watchlist.v1` | 自选列表与顺序（上限 20） |
| `cpr.pattern-strictness.v1` | 形态最低评分（默认 0.45） |
| `cpr.drawings.v2:{scope}` | 绘图（v1 迁移） |
| `cpr.drawing-magnet.v1` | 磁吸 |
| `cpr.auto-refresh.v1` | 自动刷新开关（默认开） |
| `cpr.chart-mode.v1` | 时间/趋势模式 |
| `cpr.trend-params.v1` | 趋势 K 线周期/倍数/显示未完成 |
| `cpr.indicators.v2` | 指标实例（v1 迁移） |
| `cpr.strategies.v1` | 策略参数/窗口/成本/显隐 |
| `cpr.workspace.v1` | 多图布局与面板状态 |

`workspaceState.ts` 负责解析/校验工作区状态；`layout.ts` 是纯布局模型。

---

## 9. 模块清单

### 9.1 入口与编排

`main.ts`、`addMenu.ts`、`timeframeMenu.ts`、`themedSelect.ts`、`settingsDialog.ts`、
`confirmDialog.ts`、`clipboard.ts`、`instrument.ts`。

### 9.2 图表与叠加

`chart.ts`、`chartWorkspace.ts`、`floatingChart.ts`、`chartContextMenu.ts`、`chartSync.ts`、
`patternLayer.ts`、`smcLayer.ts`、`sessionLayer.ts`、`structureHealthLayer.ts`、
`trendSpeedLayer.ts`、`tradeMarkerLayer.ts`、`reviewLayer.ts`、`selectionLayer.ts`、
`selectionOverlay.ts`、`trendChart.ts`、`trendChannel.ts`、`trendAxis.ts`、`trendReadout.ts`。

### 9.3 指标

`indicators.ts`、`indicatorInstances.ts`、`indicatorStudies.ts`、`indicatorRender.ts`、
`indicatorReadouts.ts`、`studyWorkspace.ts`。

### 9.4 策略与交易

`strategyResults.ts`、`strategyMarkers.ts`、`tradeMarkers.ts`、`tradeRows.ts`、
`tradeReport.ts`、`tradingPanel.ts`、`tradingApi.ts`、`tradingFormat.ts`、`backtestApi.ts`、
`researchApi.ts`。

### 9.5 回放/复盘

`replay.ts`、`replayPanel.ts`、`replayApi.ts`、`replayChart.ts`、`review.ts`、`reviewApi.ts`、
`reviewIntervals.ts`。

### 9.6 基础工具

`api.ts`、`prefs.ts`、`workspaceState.ts`、`layout.ts`、`sessions.ts`、`drawings.ts`、
`drawingController.ts`、`drawingLayer.ts`、`measure.ts`、`positionTool.ts`、`rangeSelection.ts`、
`markerMerge.ts`、`priceAxisTip.ts`、`priceFormat.ts`、`numberFormat.ts`、`timeAxis.ts`、
`timeframes.ts`、`types.ts`、`vite-env.d.ts`。

---

## 10. 测试

24 个 Node 测试文件，覆盖纯逻辑：

| 测试 | 覆盖 |
| --- | --- |
| `layout.test.ts` | 布局档位、周期阶梯 |
| `chartSync.test.ts` | 历史起点与跨面板同步 |
| `workspaceState.test.ts` | 工作区状态解析/回退 |
| `tradeReport.test.ts` | 交易复制文本 |
| `timeAxis.test.ts` | 时间轴映射 |
| `strategyMarkers.test.ts` | 策略标记 |
| `tradeMarkers.test.ts` | 订单标记 |
| `tradeRows.test.ts` | 交易表格行 |
| `sessions.test.ts` | 时段窗口 |
| `indicatorReadouts.test.ts` | 图例读数 |
| `indicatorInstances.test.ts` | 实例创建/迁移/上限 |
| `indicatorStudies.test.ts` | study 规格/去重/窗口匹配 |
| `indicatorRender.test.ts` | 叠加线渲染数据 |
| `markerMerge.test.ts` | 标记合并 |
| `trendChannel.test.ts` | 趋势通道几何 |
| `trendAxis.test.ts` | 趋势轴 |
| `trendReadout.test.ts` | 趋势读数 |
| `tradingFormat.test.ts` | 交易格式化 |
| `themedSelect.test.ts` | 下拉组件 |
| `reviewInterval.test.ts` | 复盘周期候选 |
| `drawings.test.ts` | 绘图几何/命中 |
| `positionTool.test.ts` | 仓位工具 |
| `replay.test.ts` | 播放器/动作 |
| `replayChart.test.ts` | 回放图表映射 |

这些文件用 Node 原生 TS 支持直接执行（`node src/x.test.ts`），不依赖浏览器或测试框架。
`style.css` 约 100KB，集中管理主题变量与布局。

---

## 11. 扩展前端

| 想加 | 改哪里 |
| --- | --- |
| 新指标（前端本地） | `indicators.ts` 的 `INDICATORS` + `chart.ts` 叠加 + `indicatorRender.ts` |
| 新 study 指标 | 后端 `StudyKind` + `types.ts` + `indicatorStudies.ts` + `indicatorRender.ts` |
| 新图层 | 新建 `*Layer.ts`，在 `ChartView` 组合，`render()` 中更新 |
| 新面板 | 新建模块，在 `main.ts` 接线，`index.html` 加 DOM |
| 新绘图工具 | `drawings.ts` 的 `DRAWING_TOOLS` + 几何/命中 + `drawingLayer.ts` |
| 新持久化 | `prefs.ts` 加 key + 读写函数 + `workspaceState.ts` 校验 |

原则：**纯逻辑与 DOM 分离**；能放在 `*.test.ts` 里测的，不要塞进 `main.ts`。

下一章：[测试与质量](11-testing-quality.md)
