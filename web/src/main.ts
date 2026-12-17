import "./style.css";

import {
  fetchChart,
  fetchOverview,
  fetchTrendBars,
  type ChartQuery,
} from "./api";
import { ActiveChartSession } from "./activeChartSession";
import { ActiveViewSync } from "./activeViewSync";
import {
  AutoRefreshController,
  type AutoRefreshSeconds,
} from "./autoRefresh";
import { AutoRefreshMenuController } from "./autoRefreshMenu";
import { createConvergenceSettingsDialog, createSettingsDialog } from "./dialogs";
import { queryAppElements } from "./elements";
import { createFeedbackUi } from "./feedback";
import { createResultsPanel } from "./resultsPanel";
import {
  DEFAULT_STRATEGY_BARS,
  type ActiveStrategy,
} from "./strategyModel";
import { StrategyDesk } from "./strategyDesk";
import { createTrendSpeedPanel } from "./trendSpeed";
import { AddMenu } from "./addMenu";
import { fetchStrategies, runBacktest } from "./backtestApi";
import { ChartController } from "./chartController";
import { ChartModeUi } from "./chartModeUi";
import { ChartWorkspace, type ChartPane } from "./chartWorkspace";
import { ConfirmDialog } from "./confirmDialog";
import type { ContentDraftContext } from "./contentDraft";
import { fetchConvergenceCandidates } from "./convergenceApi";
import { inferPricePrecision } from "./priceFormat";
import { DrawingController } from "./drawingController";
import { FloatingChartWindow } from "./floatingChart";
import { IndicatorController } from "./indicatorController";
import {
  instanceDisplayName,
  type IndicatorInstance,
} from "./indicatorInstances";
import { getIndicator } from "./indicators";
import { LegendView } from "./legendView";
import {
  displayAlias,
  marketLabel,
  parseAlias,
  type Instrument,
} from "./instrument";
import { ShareCardDialog } from "./shareCardDialog";
import { submitSocialPost } from "./socialApi";
import { SocialPanel } from "./socialPanel";
import { PanePresenter } from "./panePresenter";
import { PatternListController } from "./patternList";
import { ReviewMode } from "./reviewMode";
import { SidePanelRouter } from "./sidePanelRouter";
import { WatchlistController } from "./watchlistController";
import { createLayoutMenu } from "./layoutMenu";
import { ConvergencePanel } from "./convergencePanel";
import { MarketOverviewPanel } from "./overviewPanel";
import {
  createChartViewStateStore,
  createDrawingStateStore,
  drawingScopeKey,
  loadAutoRefreshInterval,
  loadChartMode,
  loadDrawingMagnet,
  loadPrefs,
  loadTrendParams,
  loadWorkspaceState,
  saveAutoRefreshInterval,
  saveDrawingMagnet,
  savePrefs,
} from "./prefs";
import {
  RangeSelectionController,
  type RangeSelection,
} from "./rangeSelection";
import { fetchTrials } from "./researchApi";
import { ReviewController } from "./review";
import { SelectionOverlay } from "./selectionOverlay";
import {
  DEFAULT_ACCOUNT_SETTINGS,
  DEFAULT_FEE_PERCENT,
  DEFAULT_RANGE_MODE,
  DEFAULT_SLIPPAGE_PERCENT,
} from "./settingsDialog";
import { fetchStudies } from "./studiesApi";
import { TimeframeMenu } from "./timeframeMenu";
import {
  MAX_RANGE_BARS,
  INTERVALS,
  intervalSeconds,
  type Interval,
} from "./timeframes";
import { enhanceSelects, observeThemedSelects } from "./themedSelect";
import { TradingPanel } from "./tradingPanel";
import { ReplayPanel } from "./replayPanel";
import { sliceChartForReplay } from "./replayChart";
import { TrendChartView } from "./trendChart";
import { formatZigzagStructure } from "./zigzagStructure";
import { defaultWorkspaceState } from "./workspaceState";
import type {
  BacktestTrade,
  ChartResponse,
} from "./types";

// 样式表已注入，移除首屏占位，显示应用
document.documentElement.classList.remove("app-booting");

const appElements = queryAppElements();
const {
  form,
  symbolInput,
  intervalSelect,
  chartGrid,
  chartHeader,
  trendContainer,
  trendReadout,
  chartSymbol,
  chartInterval,
  chartMarket,
  chartModeBadge,
  chartStatus,
  chartStatusText,
  shareCardButton,
  shareCard,
  viewSwitch,
  trendControls,
  trendPeriodInput,
  trendMultipleInput,
  trendIncompleteToggle,
  trendJumpLatest,
  side,
  appRoot,
  panelWatchlist,
  panelOverview,
  panelConvergence,
  panelSocial,
  panelSpeed,
  panelPatterns,
  panelTrading,
  panelReplay,
  addIndicatorButton,
  addStrategyButton,
  autoRefreshToggle,
  autoRefreshMenu,
  autoRefreshOptions,
  autoRefreshCountdown,
  rangeToolButton,
  rangeHint,
  rangeCapture,
  rangeSelectionEl,
  drawingToolbar,
  drawingCapture,
  drawingHint,
  drawingVisibility,
  confirmRoot,
  confirmTitle,
  confirmDesc,
  confirmOk,
  confirmCancel,
  confirmBackdrop,
  timeframeMenuRoot,
  timeframeSummary,
  timeframeList,
  timeframeHint,
  timeframeClose,
  timeframeCopy,
  floatingRoot,
  floatingHead,
  floatingSymbol,
  floatingIntervalEl,
  floatingRange,
  floatingChartHost,
  floatingStatus,
  floatingIntervalSelect,
  floatingParentToggle,
  floatingParentLabel,
  floatingClose,
  floatingCount,
} = appElements;

enhanceSelects(document);
observeThemedSelects();

const initialPrefs = loadPrefs();
const initialInstrument: Instrument =
  initialPrefs === null
    ? { market: "spot", symbol: "BTCUSDT" }
    : { market: initialPrefs.market, symbol: initialPrefs.symbol };
const initialInterval: Interval =
  initialPrefs !== null && INTERVALS.includes(initialPrefs.interval as Interval)
    ? (initialPrefs.interval as Interval)
    : "1h";

let workspace: ChartWorkspace;
workspace = new ChartWorkspace(
  {
    grid: chartGrid,
    viewStore: createChartViewStateStore(),
    notify: (message) => feedback.showToast(message),
    onReadouts: (pane, values) => {
      if (pane.id === workspace.active.id) {
        legendView.applyReadouts(values);
      }
    },
    onPaneCreate: (pane) => {
      void controller.loadPane(pane, { rerun: false });
    },
    onLoadMore: (pane) => {
      void controller.loadMoreHistory(pane);
    },
    onIntervalChange: (pane, interval) => {
      if (!reviewMode.isActive) {
        return controller.handlePaneIntervalChange(pane, interval);
      }
      // 复盘模式只允许活动面板切周期，由复盘按新周期重载当前交易。
      if (pane.id !== workspace.active.id) {
        return false;
      }
      chartSession.setInterval(interval);
      intervalSelect.value = interval;
      review.setInterval(interval as Interval);
      return true;
    },
    onActiveChange: (pane) => activatePane(pane),
    sharedOverlays: {
      rangeSelection: rangeSelectionEl,
      rangeCapture,
      drawingCapture,
    },
  },
  loadWorkspaceState() ?? defaultWorkspaceState(initialInstrument, initialInterval),
);
const chartSession = new ActiveChartSession(workspace.active);

const results = createResultsPanel({
  onSelectStrategy: (id) => strategyDesk.select(id),
  onSelectTrade: (trade) => {
    void strategyDesk.focusTrade(trade);
  },
  onClose: () => strategyDesk.closeResults(),
});

const settings = createSettingsDialog();

let pendingSelection: RangeSelection | null = null;

const feedback = createFeedbackUi({
  hasData: () => chartSession.data !== null,
});
const trendSpeedPanel = createTrendSpeedPanel();

const reviewMode = new ReviewMode();
const autoRefreshUi = new AutoRefreshMenuController(
  {
    toggle: autoRefreshToggle,
    menu: autoRefreshMenu,
    options: autoRefreshOptions,
    countdown: autoRefreshCountdown,
  },
  {
    isLocked: () => reviewMode.isActive,
    onSelect: (seconds) => setAutoRefreshInterval(seconds),
  },
);
autoRefreshUi.bindTriggers();
const autoRefresh = new AutoRefreshController({
  canRefresh: () => canAutoRefresh(),
  refresh: async () => {
    await controller.refreshForTimer();
  },
  setTimer: (callback, delayMs) => window.setTimeout(callback, delayMs),
  clearTimer: (handle) => window.clearTimeout(handle),
  onCountdown: (seconds) => autoRefreshUi.setCountdown(seconds),
  onRefreshed: () => autoRefreshUi.playRefreshAnimation(),
});

const controller = new ChartController(
  {
    workspace,
    session: chartSession,
    feedback,
    fetchChart,
    fetchTrendBars,
    resolveSymbol: handleSymbol,
    isLocked: () => reviewMode.isActive,
    patternMinScore: () => patternListController.minScore,
    applyPane: (pane, data, rerun, query) =>
      applyPaneChart(pane, data, rerun, query),
    abortReplay: () => {
      void replayPanel.abort();
    },
    onLoadStart: (instrument, mode) => {
      clearAllSelection();
      savePrefs({ ...instrument, interval: chartSession.interval });
      workspace.setInstrument(instrument);
      setCurrentInstrument(instrument);
      if (mode === "time") {
        syncTopbarFromActive();
      }
    },
    scheduleAutoRefresh: () => autoRefresh.schedule(),
    runAutoRefreshTask: (task) => autoRefresh.runTask(task),
    applyModeUi: (mode) => chartModeUi.applyModeUi(mode),
    applyTrendInputs: (params) => chartModeUi.applyTrendInputs(params),
    showTrend: (data, resetView, syncScope) => {
      if (syncScope) {
        setCurrentInstrument({ market: data.market, symbol: data.symbol });
        tradingPanel.instrumentChanged();
        chartSession.setInterval(data.interval);
      }
      chartModeUi.syncTrendHeader(data);
      chartModeUi.renderTrend(data, controller.params, resetView);
    },
    setTrendStatus: (text, tone) => chartModeUi.setStatus(text, tone),
    showTimeMode: (data) => {
      chartModeUi.syncTimeHeader(data);
      requestAnimationFrame(() => {
        for (const pane of workspace.visiblePanes()) {
          pane.view.refreshLayout();
        }
      });
    },
    onActiveIntervalChanged: (pane, interval) => {
      intervalSelect.value = interval;
      savePrefs({ ...pane.instrument, interval });
    },
    setTimer: (callback, delayMs) => window.setTimeout(callback, delayMs),
    clearTimer: (handle) => window.clearTimeout(handle),
  },
  {
    mode: loadChartMode(),
    trendParams: loadTrendParams(),
  },
);
const legendView = new LegendView(
  {
    activePane: () => chartSession.activePane,
    visiblePanes: () => workspace.visiblePanes(),
  },
  document,
);

const indicatorController = new IndicatorController({
  workspace,
  fetchStudies,
  showToast: (message) => feedback.showToast(message),
  isAutoRefreshRunning: () => autoRefresh.isRunning,
  onLegendChanged: () => renderLegend(),
  openSettings: (instance) => openIndicatorSettings(instance),
});

const strategyChartPort = {
  get data() {
    return chartSession.data;
  },
  get instrument() {
    return chartSession.instrument;
  },
  get interval() {
    return chartSession.interval;
  },
  firstBarTime: () => chartSession.view.firstBarTime(),
  lastBarTime: () => chartSession.view.lastBarTime(),
  focusTrade: (trade: BacktestTrade) => chartSession.view.focusTrade(trade),
  hasBarTime: (time: number) => chartSession.view.hasBarTime(time),
};

const strategyDesk = new StrategyDesk({
  workspace,
  chart: strategyChartPort,
  results,
  isReviewActive: () => reviewMode.isActive,
  showToast: (message) => feedback.showToast(message),
  showError: (message) => feedback.showError(message),
  onLegendChanged: () => renderLegend(),
  openSettings: (strategy) => openStrategySettings(strategy),
  onCatalogLoaded: (rows) => addMenu.setStrategies([...rows]),
  onCatalogError: (message) => addMenu.setStrategyError(message),
  fetchStrategies,
  runBacktest,
  fetchTrials,
  loadContextWindow: (instrument, interval, start) =>
    controller.loadContextWindow(instrument, interval, start),
});

const watchlistController = new WatchlistController(
  appElements.watchlist,
  {
    currentInstrument: () => chartSession.instrument,
    onSelect: (instrument) => {
      symbolInput.value = displayAlias(instrument);
      void controller.load();
    },
    notify: (message) => feedback.showToast(message),
  },
);
const patternListController = new PatternListController(
  appElements.patterns,
  {
    focusPattern: (pattern) => chartSession.view.focusPattern(pattern),
    clearPattern: () => chartSession.view.clearPattern(),
    reloadPatterns: () => void controller.reloadPatterns(),
  },
);

const panePresenter = new PanePresenter({
  onPaneUpdated: (pane, data) => {
    if (pane.id !== workspace.active.id) {
      return;
    }
    chartSession.updateActiveData(pane, data);
    setCurrentInstrument(pane.instrument);
    syncTopbarFromActive();
  },
  applyIndicators: (pane) => indicatorController.applyToPane(pane),
  syncStudies: (pane, data, query) => {
    void indicatorController.syncStudies(pane, data, query);
  },
});

const activeViewSync = new ActiveViewSync({
  isReviewActive: () => reviewMode.isActive,
  syncHeader: (data) => chartModeUi.syncTimeHeader(data),
  renderPatterns: (patterns, preserveSelection) =>
    patternListController.render(patterns, preserveSelection),
  renderTrendSpeed: (speed) => trendSpeedPanel.render(speed),
  renderLegend: () => renderLegend(),
  hideResults: () => results.hide(),
  updateWorkspace: () => strategyDesk.updateWorkspace(),
  rerunStrategies: () => strategyDesk.rerunStrategies(),
  showLoadingStatus: () => workspace.active.setStatus("加载中…", "busy"),
});

const addMenu = new AddMenu({
  ...appElements.picker,
  isActive: (kind, id) => {
    if (kind === "indicator") {
      const def = getIndicator(id);
      return def === null || !indicatorController.canAdd(def);
    }
    return strategyDesk.has(id);
  },
  onAddIndicator: (indicator) => {
    indicatorController.add(indicator);
  },
  onAddStrategy: (strategy) => {
    strategyDesk.add(strategy);
  },
});

const selectionOverlay = new SelectionOverlay({
  root: rangeSelectionEl,
  timeToX: (time) => chartSession.view.timeToX(time),
  priceToY: (price) => chartSession.view.priceToY(price),
  barSpacing: () => chartSession.view.barSpacing(),
  subscribe: (callback) => chartSession.view.subscribeLayout(callback),
});

const rangeSelection = new RangeSelectionController({
  container: chartGrid,
  capture: rangeCapture,
  hint: rangeHint,
  getBars: () => chartSession.data?.bars ?? [],
  getInterval: () => chartSession.interval,
  logicalAtX: (x) => chartSession.view.logicalAtX(x),
  priceAtY: (y) => chartSession.view.priceAtY(y),
  setInteractionEnabled: (enabled) => chartSession.view.setInteractionEnabled(enabled),
  setRect: (from, to, top, bottom) => {
    const bars = chartSession.data?.bars ?? [];
    const start = bars[Math.min(from, to)];
    const end = bars[Math.max(from, to)];
    if (start === undefined || end === undefined) {
      return;
    }
    selectionOverlay.show(start.time, end.time, top, bottom);
  },
  clearRange: () => selectionOverlay.hide(),
  onSelect: (selection) => {
    openTimeframeMenu(selection);
  },
  onCancel: () => {
    clearSelectionVisuals();
  },
  onModeChange: (active) => {
    rangeToolButton.classList.toggle("active", active);
    rangeHint.hidden = !active;
  },
});

const timeframeMenu = new TimeframeMenu({
  root: timeframeMenuRoot,
  summary: timeframeSummary,
  list: timeframeList,
  hint: timeframeHint,
  close: timeframeClose,
  copyButton: timeframeCopy,
  buildStructureText: () => {
    if (pendingSelection === null || chartSession.data === null) {
      return "";
    }
    return formatZigzagStructure(
      chartSession.data.symbol,
      chartSession.data.interval,
      pendingSelection,
      chartSession.data.pivots,
      chartSession.view.pricePrecision(),
    );
  },
  onSelect: (interval) => {
    openFloatingChart(interval);
  },
  onCancel: () => {
    clearSelectionVisuals();
  },
});

const floatingChart = new FloatingChartWindow({
  root: floatingRoot,
  head: floatingHead,
  symbolEl: floatingSymbol,
  intervalEl: floatingIntervalEl,
  rangeEl: floatingRange,
  chartHost: floatingChartHost,
  status: floatingStatus,
  intervalSelect: floatingIntervalSelect,
  parentToggle: floatingParentToggle,
  parentLabel: floatingParentLabel,
  closeButton: floatingClose,
  count: floatingCount,
  onClose: () => {
    clearSelectionVisuals();
  },
});

const drawingStore = createDrawingStateStore();
const confirmDialog = new ConfirmDialog({
  root: confirmRoot,
  title: confirmTitle,
  message: confirmDesc,
  confirmButton: confirmOk,
  cancelButton: confirmCancel,
  backdrop: confirmBackdrop,
});
const tradingPanel = new TradingPanel(panelTrading, {
  currentInstrument: () => chartSession.instrument,
  onOverlay: (overlay) => chartSession.view.setTradingOverlay(overlay),
  confirm: (request) => confirmDialog.open(request),
});
tradingPanel.mount();
const overviewPanel = new MarketOverviewPanel(panelOverview, {
  currentInstrument: () => chartSession.instrument,
  load: (instrument, signal) =>
    fetchOverview(
      { market: instrument.market, symbol: instrument.symbol },
      signal,
    ),
});
overviewPanel.mount();
let convergencePanelRef: ConvergencePanel | null = null;
const convergenceSettingsDialog = createConvergenceSettingsDialog(() => {
  void convergencePanelRef?.refresh();
});
const convergencePanel = new ConvergencePanel(panelConvergence, {
  openCandidate: (candidate) => {
    if (candidate.market !== "spot" && candidate.market !== "usdm") {
      return;
    }
    const instrument: Instrument = {
      market: candidate.market,
      symbol: candidate.symbol,
    };
    setActiveInterval(candidate.interval);
    symbolInput.value = displayAlias(instrument);
    void controller.load();
  },
  openSettings: () => {
    void convergenceSettingsDialog.open();
  },
  confirm: (request) => confirmDialog.open(request),
});
convergencePanelRef = convergencePanel;
convergencePanel.mount();
const socialPanel = new SocialPanel(panelSocial);
socialPanel.mount();

function setCurrentInstrument(instrument: Instrument): void {
  chartSession.setInstrument(instrument);
  overviewPanel.instrumentChanged();
}

const replayPanel = new ReplayPanel(panelReplay, {
  scope: () =>
    chartSession.instrument === null || chartSession.data === null
      ? null
      : {
          instrument: chartSession.instrument,
          interval: chartSession.interval,
          data: chartSession.data,
        },
  onFrame: (data, frame) => {
    chartSession.view.setReplayPinned(true);
    chartSession.view.render(sliceChartForReplay(data, frame.index));
  },
  onEnd: () => {
    const pane = chartSession.activePane;
    const data = pane.data;
    if (data === null) {
      return;
    }
    pane.view.render(data);
    indicatorController.applyToPane(pane);
    if (pane.query !== null) {
      void indicatorController.syncStudies(pane, data, pane.query);
    }
  },
  onActiveChange: (active) => {
    if (!active) {
      chartSession.view.setReplayPinned(false);
      autoRefresh.schedule();
    }
    appRoot.classList.toggle("replay-active", active);
  },
});
void replayPanel.mount();
const panelRouter = new SidePanelRouter(
  {
    side,
    appRoot,
    tradingToggle: appElements.sidePanel.tradingToggle,
    panels: {
      overview: panelOverview,
      convergence: panelConvergence,
      patterns: panelPatterns,
      watchlist: panelWatchlist,
      speed: panelSpeed,
      trading: panelTrading,
      replay: panelReplay,
      social: panelSocial,
    },
    rails: appElements.sidePanel.rails,
  },
  {
    onWatchlistOpen: () => {
      watchlistController.render();
      void watchlistController.refresh();
    },
    onPatternsOpen: () => patternListController.applyFilter(),
    onTradingActive: (active) => {
      if (active) {
        tradingPanel.start();
      } else {
        tradingPanel.stop();
      }
    },
    onOverviewActive: (active) => {
      if (active) {
        overviewPanel.start();
      } else {
        overviewPanel.stop();
      }
    },
    onConvergenceActive: (active) => {
      if (active) {
        convergencePanel.start();
      } else {
        convergencePanel.stop();
      }
    },
    onSocialActive: (active) => {
      if (active) {
        socialPanel.start();
      } else {
        socialPanel.stop();
      }
    },
    onReplayLeave: () => {
      void replayPanel.abort();
    },
    onTrendSpeedVisible: (visible) => chartSession.view.setTrendSpeedVisible(visible),
  },
);
let drawingScope: string | null = null;
const drawingController = new DrawingController({
  chartHost: workspace.active.chartHost,
  capture: drawingCapture,
  toolbar: drawingToolbar,
  hint: drawingHint,
  visibilityPanel: drawingVisibility,
  viewport: {
    timeToX: (time) => chartSession.view.timeToXExtrapolated(time),
    timeAtX: (x) => chartSession.view.timeAtXExtrapolated(x),
    priceToY: (price) => chartSession.view.priceToY(price),
    priceAtY: (y) => chartSession.view.priceAtY(y),
    pricePrecision: () => chartSession.view.pricePrecision(),
    snapPoint: (x, y) => chartSession.view.snapDrawingPoint(x, y),
    plotWidth: () => chartSession.view.plotWidth(),
    plotHeight: () => chartSession.view.plotHeight(),
    setInteractionEnabled: (enabled) => chartSession.view.setInteractionEnabled(enabled),
    setDrawings: (state) => chartSession.view.setDrawings(state),
    setDrawingsVisible: (visible) => chartSession.view.setDrawingsVisible(visible),
  },
  onChange: (drawings) => {
    if (drawingScope !== null) {
      drawingStore.save(drawingScope, drawings);
    }
    renderDrawingsOnInactivePanes();
  },
  onModeChange: (active) => {
    if (!active) {
      return;
    }
    addMenu.close();
    if (rangeSelection.isActive) {
      rangeSelection.cancel();
    }
  },
  confirm: (message) =>
    confirmDialog.open({
      title: "清空绘图",
      message,
      confirmLabel: "清空",
    }),
  initialMagnet: loadDrawingMagnet(),
  onMagnetChange: saveDrawingMagnet,
});

const review = new ReviewController({
  workspace: appElements.workspace,
  chartView: chartSession.view,
  renderChart: (data, query) =>
    applyPaneChart(workspace.active, data, false, query),
  enter: () => {
    reviewMode.enter(
      chartSession.instrument === null
        ? null
        : { instrument: chartSession.instrument, interval: chartSession.interval },
    );
    appRoot.classList.add("review-active");
    workspace.setFocused(true);
    panelRouter.show("none");
    results.hide();
    addMenu.close();
    if (rangeSelection.isActive) {
      rangeSelection.cancel();
    }
    drawingController.deactivate();
  },
  exit: () => {
    const target = reviewMode.exit();
    appRoot.classList.remove("review-active");
    workspace.setFocused(false);
    if (target.instrument !== null) {
      symbolInput.value = displayAlias(target.instrument);
    }
    setActiveInterval(target.interval);
    void controller.load();
  },
  notify: (message) => feedback.showToast(message),
  patternMinScore: () => patternListController.minScore,
  isDrawingActive: () =>
    drawingController.isDrawingMode() || rangeSelection.isActive,
});

/** 清空选区、周期菜单和框选状态，不主动关闭浮窗。 */
function clearSelectionVisuals(): void {
  pendingSelection = null;
  timeframeMenu.close();
  rangeSelection.clear();
  rangeToolButton.classList.remove("active");
  rangeHint.hidden = true;
}

/** 关闭浮窗并清空选区；浮窗的 onClose 会回到 clearSelectionVisuals。 */
function clearAllSelection(): void {
  if (floatingChart.isOpen) {
    floatingChart.close();
  } else {
    clearSelectionVisuals();
  }
}

function openTimeframeMenu(selection: RangeSelection): void {
  pendingSelection = selection;
  const anchor = workspace.active.chartHost.getBoundingClientRect();
  const endX = chartSession.view.coordinateAtTime(selection.endTime) ?? anchor.width - 80;
  timeframeMenu.open({
    selection,
    currentInterval: chartSession.interval,
    anchor,
    endX,
    maxBars: MAX_RANGE_BARS,
    priceDigits: chartSession.view.pricePrecision(),
  });
}

function openFloatingChart(interval: string): void {
  const selection = pendingSelection;
  const data = chartSession.data;
  if (selection === null || data === null) {
    return;
  }
  if (floatingChart.isOpen) {
    floatingChart.close();
  }
  // close 会触发 clearSelectionVisuals；这里恢复新选区的矩形。
  pendingSelection = selection;
  selectionOverlay.show(
    selection.startTime,
    selection.endTime,
    selection.highPrice,
    selection.lowPrice,
  );
  const anchor = workspace.active.chartHost.getBoundingClientRect();
  const endX = chartSession.view.coordinateAtTime(selection.endTime) ?? anchor.width - 80;
  floatingChart.open({
    market: data.market,
    symbol: data.symbol,
    selection,
    mainInterval: data.interval,
    initialInterval: interval,
    parentPivots: data.pivots,
    parentInterval: data.interval,
    anchor,
    anchorX: endX,
  });
}

function setActiveInterval(interval: string): void {
  if (!INTERVALS.includes(interval as Interval)) {
    return;
  }
  if (!workspace.setPaneInterval(workspace.active.id, interval, false)) {
    return;
  }
  chartSession.setInterval(interval);
  intervalSelect.value = interval;
}

const chartModeUi = new ChartModeUi(
  {
    body: document.body,
    chartGrid,
    chartHeader,
    trendContainer,
    trendReadout,
    chartSymbol,
    chartInterval,
    chartMarket,
    chartModeBadge,
    chartStatus,
    chartStatusText,
    viewSwitch,
    trendControls,
    trendPeriodInput,
    trendMultipleInput,
    trendIncompleteToggle,
    trendJumpLatest,
  },
  {
    isTrendMode: () => controller.mode === "trend",
    visiblePanes: () => workspace.visiblePanes(),
    feedback,
    setDrawingEnabled: (enabled) => drawingController.setEnabled(enabled),
    closeLayoutMenu: () => layoutMenu.setOpen(false),
    cancelRangeSelection: () => rangeSelection.cancel(),
    clearAllSelection: () => clearAllSelection(),
    closeAddMenu: () => addMenu.close(),
    hideResults: () => results.hide(),
    showEmptySidePanel: () => panelRouter.show("none"),
    requestFrame: (callback) => requestAnimationFrame(callback),
    createTrendView: () =>
      new TrendChartView({
        container: trendContainer,
        readout: trendReadout,
        jumpLatest: trendJumpLatest,
      }),
  },
);

function restorePrefs(): void {
  syncTopbarFromActive();
}

function handleSymbol(): Instrument | null {
  const parsed = parseAlias(symbolInput.value);
  if (!parsed.ok) {
    feedback.showError(parsed.message);
    return null;
  }
  symbolInput.value = parsed.value.alias;
  return { market: parsed.value.market, symbol: parsed.value.symbol };
}

function syncTopbarFromActive(): void {
  symbolInput.value = displayAlias(workspace.active.instrument);
  intervalSelect.value = workspace.active.interval;
}

/** 自动刷新只在图表就绪、且没有进行中的交互时执行，避免打断绘图/框选或与手动加载打架。 */
function canAutoRefresh(): boolean {
  const hasData =
    controller.mode === "trend"
      ? controller.currentTrendData !== null
      : chartSession.data !== null;
  return (
    hasData &&
    !feedback.isLoading &&
    !reviewMode.isActive &&
    !document.hidden &&
    !workspace.visiblePanes().some((pane) => pane.loading) &&
    !rangeSelection.isActive &&
    !drawingController.isDrawingMode() &&
    !replayPanel.active
  );
}

function setAutoRefreshInterval(seconds: AutoRefreshSeconds): void {
  autoRefreshUi.setSelected(seconds);
  saveAutoRefreshInterval(seconds);
  autoRefresh.setInterval(seconds);
}

/** 渲染单个面板与依赖它的指标；只有活动面板才刷新侧栏、策略与状态栏。 */
function applyPaneChart(
  pane: ChartPane,
  data: ChartResponse,
  rerun: boolean,
  query: ChartQuery,
): void {
  const sameScope = panePresenter.apply(pane, data, query);
  if (pane.id !== workspace.active.id) {
    renderDrawingsOnPane(pane);
    return;
  }

  savePrefs({ ...pane.instrument, interval: data.interval });
  drawingController.setEnabled(controller.mode === "time");
  drawingController.setInterval(data.interval);
  const nextDrawingScope = drawingScopeKey(data);
  if (nextDrawingScope !== drawingScope) {
    drawingScope = nextDrawingScope;
    drawingController.setDrawings(drawingStore.load(nextDrawingScope));
    renderDrawingsOnAllPanes();
  }
  drawingController.refresh();
  if (pendingSelection !== null) {
    if (pendingSelection.interval !== data.interval) {
      clearSelectionVisuals();
    } else {
      const from = data.bars.findIndex(
        (bar) => bar.time === pendingSelection?.startTime,
      );
      const to = data.bars.findIndex(
        (bar) => bar.time === pendingSelection?.endTime,
      );
      if (from >= 0 && to >= 0) {
        selectionOverlay.show(
          pendingSelection.startTime,
          pendingSelection.endTime,
          pendingSelection.highPrice,
          pendingSelection.lowPrice,
        );
      } else {
        clearSelectionVisuals();
      }
    }
  }
  tradingPanel.instrumentChanged();
  watchlistController.updateActive();
  activeViewSync.renderData(data, sameScope, rerun);
}

/** 活动面板切换：同步全局别名、重挂绘图控制器并刷新侧栏。 */
function activatePane(pane: ChartPane): void {
  chartSession.setActivePane(pane);
  setCurrentInstrument(pane.instrument);
  syncTopbarFromActive();
  if (rangeSelection.isActive) {
    rangeSelection.cancel();
  }
  clearSelectionVisuals();
  savePrefs({ ...pane.instrument, interval: pane.interval });
  drawingController.setChartHost(pane.chartHost);
  drawingController.setInterval(pane.interval);
  if (drawingScope !== null) {
    drawingController.setDrawings(drawingStore.load(drawingScope));
  }
  renderDrawingsOnAllPanes();
  review.setChartView(pane.view);
  chartSession.view.setInteractionEnabled(controller.mode === "time");
  rangeToolButton.disabled = chartSession.data === null;
  tradingPanel.instrumentChanged();
  watchlistController.updateActive();

  for (const other of workspace.visiblePanes()) {
    if (other.id !== pane.id) {
      other.view.setStrategyOverlays([]);
      other.view.setTradingOverlay(null);
      other.view.setReviewOverlay(null);
    }
  }

  if (chartSession.data !== null) {
    activeViewSync.renderData(chartSession.data, true, true);
  } else {
    activeViewSync.renderEmpty();
  }
  requestAnimationFrame(() => pane.view.refreshLayout());
}

/** 非活动面板只读渲染同一份绘图；选中态与草稿只属于活动面板。 */
function renderDrawingsOnPane(pane: ChartPane): void {
  const drawings = drawingController.getDrawings().filter(
    (drawing) =>
      drawing.visibleIntervals === null ||
      drawing.visibleIntervals.includes(pane.interval as Interval),
  );
  pane.view.setDrawings({
    drawings,
    selectedId: null,
    draft: null,
    stepSeconds: intervalSeconds(pane.interval),
    priceDigits: pane.view.pricePrecision(),
  });
  pane.view.setDrawingsVisible(drawingController.isVisible);
}

function renderDrawingsOnAllPanes(): void {
  for (const pane of workspace.visiblePanes()) {
    if (pane.id === workspace.active.id) {
      drawingController.refresh();
    } else {
      renderDrawingsOnPane(pane);
    }
  }
}

function renderDrawingsOnInactivePanes(): void {
  for (const pane of workspace.visiblePanes()) {
    if (pane.id !== workspace.active.id) {
      renderDrawingsOnPane(pane);
    }
  }
}

function renderLegend(): void {
  legendView.render([
    ...indicatorController.legendRows(),
    ...strategyDesk.legendRows(),
  ]);
}

function openIndicatorSettings(instance: IndicatorInstance): void {
  settings.open({
    kind: "indicator",
    title: instanceDisplayName(
      instance.def,
      indicatorController.instances,
      instance.instanceId,
    ),
    description: instance.def.description,
    params: instance.def.params,
    values: instance.params,
    onSubmit: (values) => {
      indicatorController.updateParams(instance.instanceId, values);
    },
  });
}

function openStrategySettings(strategy: ActiveStrategy): void {
  settings.open({
    kind: "strategy",
    title: strategy.row.name,
    description: strategy.row.description,
    params: strategy.row.params,
    values: strategy.params,
    extra: {
      bars: strategy.bars,
      segment: strategy.segment,
      feePercent: strategy.feePercent,
      slippagePercent: strategy.slippagePercent,
      rangeMode: strategy.rangeMode,
      rangeStart: strategy.rangeStart,
      rangeEnd: strategy.rangeEnd,
      account: strategy.account,
    },
    defaultExtra: {
      bars: DEFAULT_STRATEGY_BARS,
      segment: "full",
      feePercent: DEFAULT_FEE_PERCENT,
      slippagePercent: DEFAULT_SLIPPAGE_PERCENT,
      rangeMode: DEFAULT_RANGE_MODE,
      rangeStart: "",
      rangeEnd: "",
      account: { ...DEFAULT_ACCOUNT_SETTINGS },
    },
    onSubmit: (values, extra) => {
      const segment = extra.segment ?? "full";
      if (
        segment === "holdout" &&
        !window.confirm("Holdout 只能消费一次，确认继续？")
      ) {
        return;
      }
      strategyDesk.applySettings(strategy.row.id, values, extra);
    },
  });
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (reviewMode.isActive) {
    return;
  }
  void controller.load();
});

for (const interval of INTERVALS) {
  const option = document.createElement("option");
  option.value = interval;
  option.textContent = interval;
  intervalSelect.append(option);
}

intervalSelect.addEventListener("change", () => {
  const interval = intervalSelect.value;
  if (interval === workspace.active.interval) {
    return;
  }
  workspace.setPaneInterval(workspace.active.id, interval, true);
});

const layoutMenu = createLayoutMenu({
  currentLayout: () => workspace.currentLayout,
  syncState: () => workspace.syncState,
  isLocked: () => reviewMode.isActive,
  onLayout: (layout) => workspace.setLayout(layout),
  onSync: (patch) => workspace.setSync(patch),
});

for (const button of viewSwitch.querySelectorAll<HTMLButtonElement>("button")) {
  button.addEventListener("click", () => {
    const mode = button.dataset["view"];
    if (mode === "time" || mode === "trend") {
      controller.switchMode(mode);
    }
  });
}

function handleTrendParamsInput(): void {
  controller.updateTrendParams(
    Number(trendPeriodInput.value),
    Number(trendMultipleInput.value),
    trendIncompleteToggle.checked,
  );
}

for (const input of [trendPeriodInput, trendMultipleInput]) {
  input.addEventListener("change", handleTrendParamsInput);
}
trendIncompleteToggle.addEventListener("change", handleTrendParamsInput);

rangeToolButton.addEventListener("click", () => {
  if (chartSession.data === null) {
    return;
  }
  if (rangeSelection.isActive) {
    rangeSelection.cancel();
    return;
  }
  clearAllSelection();
  addMenu.close();
  drawingController.deactivate();
  rangeSelection.setActive(true);
});

addIndicatorButton.addEventListener("click", () => {
  if (addMenu.isOpen && addMenu.currentKind === "indicator") {
    addMenu.close();
    return;
  }
  addMenu.open("indicator");
});

addStrategyButton.addEventListener("click", () => {
  if (addMenu.isOpen && addMenu.currentKind === "strategy") {
    addMenu.close();
    return;
  }
  addMenu.open("strategy");
});

document.addEventListener("pointerdown", (event) => {
  if (!addMenu.isOpen) {
    return;
  }
  const target = event.target;
  if (!(target instanceof Node)) {
    return;
  }
  if (
    appElements.picker.root.contains(target) ||
    addIndicatorButton.contains(target) ||
    addStrategyButton.contains(target)
  ) {
    return;
  }
  addMenu.close();
});

panelRouter.bindTriggers(appElements.sideCloseButtons);
watchlistController.bindTriggers();

const shareCardDialog = new ShareCardDialog({
  ...shareCard,
  confirm: (request) => confirmDialog.open(request),
  submitPost: submitSocialPost,
  getMeta: () => {
    const instrument = chartSession.instrument;
    return {
      symbol: instrument?.symbol ?? "",
      market: instrument === null ? "" : marketLabel(instrument.market),
      marketCode: instrument?.market ?? "spot",
      interval: chartSession.interval,
    };
  },
  getCharts: (scope) => {
    const panes = scope === "all" ? workspace.visiblePanes() : [workspace.active];
    return panes.map((pane) => ({
      label: pane.interval,
      canvas: pane.view.takeScreenshot(),
    }));
  },
  getDraftContext: (): Omit<ContentDraftContext, "convergence"> => {
    const pane = workspace.active;
    const data = pane.data;
    const bars = data?.bars ?? [];
    const lastBar = bars[bars.length - 1];
    const instrument = pane.instrument;
    return {
      symbol: data?.symbol ?? instrument.symbol,
      market: marketLabel(data?.market ?? instrument.market),
      interval: data?.interval ?? pane.interval,
      lastPrice: lastBar?.close ?? 0,
      pricePrecision: inferPricePrecision(bars) ?? 2,
      pivots: (data?.pivots ?? []).map((pivot) => ({
        value: pivot.value,
        kind: pivot.kind,
        label: pivot.label,
        confirmed: pivot.confirmed,
      })),
      patterns: (data?.patterns ?? []).map((pattern) => ({
        name: pattern.name,
        direction: pattern.direction,
        status: pattern.status,
        score: pattern.score,
      })),
      trendShape: data?.trend_speed?.shape ?? null,
    };
  },
  getConvergence: async () => {
    const pane = workspace.active;
    const instrument = pane.instrument;
    const market = instrument.market;
    if (market === "coinm") {
      return null;
    }
    try {
      const candidates = await fetchConvergenceCandidates({
        activeOnly: true,
        sort: "time",
        limit: 200,
      });
      const match = candidates.find(
        (candidate) =>
          candidate.market === market &&
          candidate.symbol === instrument.symbol &&
          candidate.interval === pane.interval,
      );
      if (match === undefined) {
        return null;
      }
      return {
        upper: match.upper_price,
        lower: match.lower_price,
        barsToApex: match.bars_to_apex,
        level: match.level,
        breakoutStage: match.breakout_stage,
        direction: match.direction,
      };
    } catch {
      return null;
    }
  },
  isTrendMode: () => controller.mode === "trend",
  notify: (message) => feedback.showToast(message),
});

shareCardButton.addEventListener("click", () => shareCardDialog.open());

restorePrefs();
chartModeUi.applyTrendInputs(controller.params);
layoutMenu.update();
activatePane(workspace.active);
panelRouter.show("none");
chartModeUi.applyModeUi(controller.mode);
setAutoRefreshInterval(loadAutoRefreshInterval());
void strategyDesk.init();
void strategyDesk.refreshTrials();
if (!review.openFromHash()) {
  void controller.load();
}
