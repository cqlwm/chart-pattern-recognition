import "./style.css";

import {
  fetchAnalysis,
  fetchChart,
  fetchTrendBars,
  type ChartQuery,
  type TrendBarsQuery,
} from "./api";
import { AddMenu } from "./addMenu";
import { fetchStrategies, runBacktest } from "./backtestApi";
import type { StrategyOverlay } from "./chart";
import { ChartWorkspace, type ChartPane } from "./chartWorkspace";
import { earlierHistoryStart, historyExtends } from "./chartSync";
import { ConfirmDialog } from "./confirmDialog";
import { DrawingController } from "./drawingController";
import { FloatingChartWindow } from "./floatingChart";
import { buildIndicatorRenderPlan } from "./indicatorRender";
import type { IndicatorReadoutValue } from "./indicatorReadouts";
import {
  canAddIndicatorInstance,
  createIndicatorInstance,
  instanceDisplayName,
  migrateLegacyIndicatorStates,
  parseStoredIndicatorInstances,
  restoreIndicatorInstances,
  sanitizeIndicatorParams,
  serializeIndicatorInstances,
  type IndicatorInstance,
} from "./indicatorInstances";
import {
  buildStudiesRequest,
  collectStudySpecs,
  indexStudyDatasets,
  studiesIdentityMatches,
  studiesWindowMatches,
  studyKey,
} from "./indicatorStudies";
import {
  INDICATORS,
  STRATEGY_COLORS,
  getIndicator,
  indicatorParamSummary,
  type IndicatorDef,
} from "./indicators";
import {
  displayAlias,
  instrumentKey,
  marketLabel,
  parseAlias,
  sameInstrument,
  type Instrument,
} from "./instrument";
import { isLayoutId } from "./layout";
import {
  createChartViewStateStore,
  createDrawingStateStore,
  DEFAULT_TREND_PARAMS,
  drawingScopeKey,
  loadAutoRefresh,
  loadChartMode,
  loadDrawingMagnet,
  loadIndicatorStorage,
  loadPatternMinScore,
  loadPrefs,
  loadStrategyWorkspace,
  loadTrendParams,
  loadWatchlist,
  loadWorkspaceState,
  MAX_WATCHLIST,
  saveAutoRefresh,
  saveChartMode,
  saveDrawingMagnet,
  saveIndicatorInstances,
  savePatternMinScore,
  savePrefs,
  saveStrategyWorkspace,
  saveTrendParams,
  saveWatchlist,
  type ChartMode,
  type TrendParams,
} from "./prefs";
import {
  RangeSelectionController,
  type RangeSelection,
} from "./rangeSelection";
import { fetchTrials } from "./researchApi";
import { ReviewController } from "./review";
import { SelectionOverlay } from "./selectionOverlay";
import { fetchStudies } from "./studiesApi";
import {
  chartFrameKey,
  chartScopeKey,
  createStudyWorkspace,
} from "./studyWorkspace";
import {
  BARS_OPTIONS,
  DEFAULT_FEE_PERCENT,
  DEFAULT_SLIPPAGE_PERCENT,
  MAX_COST_PERCENT,
  SettingsDialog,
} from "./settingsDialog";
import { StrategyResultsView, type StrategyResultTab } from "./strategyResults";
import { TimeframeMenu } from "./timeframeMenu";
import { MAX_RANGE_BARS, INTERVALS, intervalSeconds, type Interval } from "./timeframes";
import { enhanceSelects, observeThemedSelects } from "./themedSelect";
import { TradingPanel } from "./tradingPanel";
import { ReplayPanel } from "./replayPanel";
import { sliceChartForReplay } from "./replayChart";
import { TrendChartView } from "./trendChart";
import { formatZigzagStructure } from "./zigzagStructure";
import { defaultWorkspaceState } from "./workspaceState";
import type {
  AnalysisResponse,
  BacktestRequest,
  BacktestResponse,
  BacktestSegment,
  BacktestTrade,
  ChartResponse,
  GuidanceAction,
  LevelKind,
  LevelSource,
  Pattern,
  RangeLocation,
  RangeShape,
  StrategyRow,
  StructureState,
  TrendBarsResponse,
  TrendShape,
  TrendSpeed,
  TrialRow,
  TrendSide,
  VolBand,
} from "./types";

const LIMIT = 1000;
/** 点击窗口外交易时，向其入场前多加载的上下文根数。 */
const CONTEXT_BARS = 300;
const DEFAULT_STRATEGY_BARS = 5000;
/** 自动刷新间隔：每 30 秒拉一次最新 K 线。 */
const AUTO_REFRESH_INTERVAL_MS = 30_000;

const DIRECTION_LABELS: Record<Pattern["direction"], string> = {
  bullish: "看涨",
  bearish: "看跌",
  neutral: "中性",
};

const STATUS_LABELS: Record<Pattern["status"], string> = {
  confirmed: "已确认",
  forming: "形成中",
};

const FORMING_TITLES: Record<
  NonNullable<Pattern["forming_reason"]>,
  string
> = {
  unconfirmed_vertex: "末个折点尚未确认，形态可能变化",
  no_breakout: "结构已完成，等待突破确认",
};

const ACTION_LABELS: Record<GuidanceAction, string> = {
  no_trade: "不交易",
  watch: "观察",
  trade: "交易",
};

const STATE_LABELS: Record<StructureState, string> = {
  uptrend: "上升结构",
  downtrend: "下降结构",
  range: "区间",
  unknown: "结构不足",
};

const VOL_LABELS: Record<VolBand, string> = {
  low: "低波动",
  mid: "中波动",
  high: "高波动",
  na: "波动未知",
};

const TREND_LABELS: Record<TrendSide, string> = {
  above: "EMA200 上方",
  below: "EMA200 下方",
  na: "EMA 未就绪",
};

const SHAPE_LABELS: Record<RangeShape, string> = {
  expanding: "扩散",
  contracting: "收敛",
  box: "箱体",
  mixed: "混合",
  none: "—",
};

const TREND_SHAPE_LABELS: Record<TrendShape, string> = {
  uptrend: "上升趋势",
  downtrend: "下降趋势",
  converging: "收敛",
  expanding: "扩散",
  mixed: "混合 / 震荡",
};

const LOCATION_LABELS: Record<RangeLocation, string> = {
  na: "—",
  inside: "区间内",
  upper_edge: "上沿",
  lower_edge: "下沿",
  breakout_up: "上破",
  breakout_down: "下破",
};

const LEVEL_LABELS: Record<LevelKind, string> = {
  support: "支撑",
  resistance: "阻力",
};

const SOURCE_LABELS: Record<LevelSource, string> = {
  pivot: "折点",
  alpha: "AlphaTrend",
};

const PRICE_FORMAT = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 2,
});

const ICONS = {
  eye: '<svg viewBox="0 0 18 18" aria-hidden="true"><path d="M2.5 9s2.4-4.2 6.5-4.2S15.5 9 15.5 9s-2.4 4.2-6.5 4.2S2.5 9 2.5 9Z"/><circle cx="9" cy="9" r="2.1"/></svg>',
  eyeOff:
    '<svg viewBox="0 0 18 18" aria-hidden="true"><path d="M2.5 9s2.4-4.2 6.5-4.2S15.5 9 15.5 9s-2.4 4.2-6.5 4.2S2.5 9 2.5 9Z"/><circle cx="9" cy="9" r="2.1"/><path d="m3 15 12-12" class="strike"/></svg>',
  gear: '<svg viewBox="0 0 18 18" aria-hidden="true"><circle cx="9" cy="9" r="2.5"/><path d="M9 2.6v1.6M9 13.8v1.6M2.6 9h1.6M13.8 9h1.6M4.5 4.5l1.1 1.1M12.4 12.4l1.1 1.1M13.5 4.5l-1.1 1.1M5.6 12.4l-1.1 1.1"/></svg>',
  trash:
    '<svg viewBox="0 0 18 18" aria-hidden="true"><path d="M3.5 5h11M7 5V3.6h4V5M5 5l.6 9.4h6.8L13 5"/><path d="M7.5 7.5v4.5M10.5 7.5v4.5"/></svg>',
} as const;

type IconName = keyof typeof ICONS;

interface ActiveStrategy {
  row: StrategyRow;
  color: string;
  params: Record<string, number>;
  bars: number;
  segment: BacktestSegment;
  feePercent: number;
  slippagePercent: number;
  visible: boolean;
  running: boolean;
  error: string | null;
  run: BacktestResponse | null;
  seq: number;
}

function requireElement<T extends Element>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (element === null) {
    throw new Error(`页面缺少元素：${selector}`);
  }
  return element;
}

const form = requireElement<HTMLFormElement>("#controls");
const symbolInput = requireElement<HTMLInputElement>("#symbol");
const intervalSelect = requireElement<HTMLSelectElement>("#interval-select");
const submitButton = requireElement<HTMLButtonElement>("#load");
const chartGrid = requireElement<HTMLDivElement>("#chart-grid");
const chartHeader = requireElement<HTMLDivElement>("#chart-header");
const trendContainer = requireElement<HTMLDivElement>("#trend-chart");
const trendReadout = requireElement<HTMLDivElement>("#trend-readout");
const chartSymbol = requireElement<HTMLSpanElement>("#chart-symbol");
const chartInterval = requireElement<HTMLSpanElement>("#chart-interval");
const chartMarket = requireElement<HTMLSpanElement>("#chart-market");
const chartModeBadge = requireElement<HTMLElement>("#chart-mode");
const viewSwitch = requireElement<HTMLElement>("#view-switch");
const layoutToggle = requireElement<HTMLButtonElement>("#layout-toggle");
const layoutMenu = requireElement<HTMLElement>("#layout-menu");
const layoutButtons = Array.from(
  layoutMenu.querySelectorAll<HTMLButtonElement>("[data-layout]"),
);
const syncCrosshairToggle =
  requireElement<HTMLInputElement>("#sync-crosshair");
const syncTimeToggle = requireElement<HTMLInputElement>("#sync-time");
const trendControls = requireElement<HTMLElement>("#trend-controls");
const trendPeriodInput = requireElement<HTMLInputElement>("#trend-period");
const trendMultipleInput = requireElement<HTMLInputElement>("#trend-multiple");
const trendIncompleteToggle =
  requireElement<HTMLInputElement>("#trend-incomplete");
const indicatorValueHosts = new Map<string, HTMLElement>();
const trendJumpLatest = requireElement<HTMLButtonElement>("#trend-jump-latest");
const statusText = requireElement<HTMLSpanElement>("#status-text");
const statusWrap = requireElement<HTMLDivElement>("#status");
const errorBox = requireElement<HTMLDivElement>("#error");
const toast = requireElement<HTMLDivElement>("#toast");
const patternSearch = requireElement<HTMLInputElement>("#pattern-search");
const patternList = requireElement<HTMLUListElement>("#pattern-list");
const patternCount = requireElement<HTMLSpanElement>("#pattern-count");
const patternEmpty = requireElement<HTMLParagraphElement>("#pattern-empty");
const patternStrictness = requireElement<HTMLInputElement>("#pattern-strictness");
const patternStrictnessValue = requireElement<HTMLElement>(
  "#pattern-strictness-value",
);
const side = requireElement<HTMLElement>("#side");
const panelWatchlist = requireElement<HTMLElement>("#panel-watchlist");
const panelAnalysis = requireElement<HTMLElement>("#panel-analysis");
const panelSpeed = requireElement<HTMLElement>("#panel-speed");
const panelPatterns = requireElement<HTMLElement>("#panel-patterns");
const panelTrading = requireElement<HTMLElement>("#panel-trading");
const panelReplay = requireElement<HTMLElement>("#panel-replay");
const railWatchlist = requireElement<HTMLButtonElement>("#rail-watchlist");
const railAnalysis = requireElement<HTMLButtonElement>("#rail-analysis");
const railSpeed = requireElement<HTMLButtonElement>("#rail-speed");
const railPatterns = requireElement<HTMLButtonElement>("#rail-patterns");
const railTrading = requireElement<HTMLButtonElement>("#rail-trading");
const railReplay = requireElement<HTMLButtonElement>("#rail-replay");
const tradingToggle = requireElement<HTMLButtonElement>("#trading-toggle");
const watchlistCount = requireElement<HTMLElement>("#watchlist-count");
const watchlistHead = requireElement<HTMLElement>("#watchlist-head");
const watchlistList = requireElement<HTMLUListElement>("#watchlist-list");
const watchlistEmpty = requireElement<HTMLElement>("#watchlist-empty");
const watchlistAdd = requireElement<HTMLButtonElement>("#watchlist-add");
const watchlistRefresh = requireElement<HTMLButtonElement>("#watchlist-refresh");
const speedShape = requireElement<HTMLElement>("#speed-shape");
const speedRange = requireElement<HTMLElement>("#speed-range");
const speedFacts = requireElement<HTMLElement>("#speed-facts");
const speedEmpty = requireElement<HTMLElement>("#speed-empty");
const addIndicatorButton = requireElement<HTMLButtonElement>("#add-indicator");
const addStrategyButton = requireElement<HTMLButtonElement>("#add-strategy");
const autoRefreshLabel = requireElement<HTMLElement>("#auto-refresh");
const autoRefreshToggle =
  requireElement<HTMLInputElement>("#auto-refresh-toggle");
const rangeToolButton = requireElement<HTMLButtonElement>("#range-tool");
const rangeHint = requireElement<HTMLElement>("#range-hint");
const rangeCapture = requireElement<HTMLElement>("#range-capture");
const rangeSelectionEl = requireElement<HTMLElement>("#range-selection");
const drawingToolbar = requireElement<HTMLElement>("#drawing-toolbar");
const drawingCapture = requireElement<HTMLElement>("#drawing-capture");
const drawingHint = requireElement<HTMLElement>("#drawing-hint");
const drawingVisibility = requireElement<HTMLElement>("#drawing-visibility");
const confirmRoot = requireElement<HTMLElement>("#confirm-modal");
const confirmTitle = requireElement<HTMLElement>("#confirm-title");
const confirmDesc = requireElement<HTMLElement>("#confirm-desc");
const confirmOk = requireElement<HTMLButtonElement>("#confirm-ok");
const confirmCancel = requireElement<HTMLButtonElement>("#confirm-cancel");
const confirmBackdrop = requireElement<HTMLElement>("#confirm-backdrop");
const pickerRoot = requireElement<HTMLElement>("#picker");
const timeframeMenuRoot = requireElement<HTMLElement>("#timeframe-menu");
const timeframeSummary = requireElement<HTMLElement>("#timeframe-summary");
const timeframeList = requireElement<HTMLElement>("#timeframe-list");
const timeframeHint = requireElement<HTMLElement>("#timeframe-hint");
const timeframeClose = requireElement<HTMLButtonElement>("#timeframe-close");
const timeframeCopy = requireElement<HTMLButtonElement>("#timeframe-copy");
const floatingRoot = requireElement<HTMLElement>("#floating-chart");
const floatingHead = requireElement<HTMLElement>("#floating-head");
const floatingSymbol = requireElement<HTMLElement>("#floating-symbol");
const floatingIntervalEl = requireElement<HTMLElement>("#floating-interval");
const floatingRange = requireElement<HTMLElement>("#floating-range");
const floatingChartHost = requireElement<HTMLElement>("#floating-chart-canvas");
const floatingStatus = requireElement<HTMLElement>("#floating-status");
const floatingIntervalSelect =
  requireElement<HTMLSelectElement>("#floating-interval-select");
const floatingParentToggle =
  requireElement<HTMLInputElement>("#floating-parent-toggle");
const floatingParentLabel = requireElement<HTMLElement>("#floating-parent-label");
const floatingClose = requireElement<HTMLButtonElement>("#floating-close");
const floatingCount = requireElement<HTMLElement>("#floating-count");
const resultRoot = requireElement<HTMLElement>("#strategy-results");
const resultName = requireElement<HTMLElement>("#results-name");
const resultWindow = requireElement<HTMLElement>("#results-window");
const resultTabsHost = requireElement<HTMLElement>("#results-strategy-tabs");
const resultStatus = requireElement<HTMLElement>("#results-status");
const resultStatusBadge = requireElement<HTMLElement>("#results-status-badge");
const resultTabOverview = requireElement<HTMLButtonElement>("#results-tab-overview");
const resultTabTrades = requireElement<HTMLButtonElement>("#results-tab-trades");
const resultTabResearch = requireElement<HTMLButtonElement>("#results-tab-research");
const resultOverview = requireElement<HTMLElement>("#results-overview");
const resultTrades = requireElement<HTMLElement>("#results-trades");
const resultResearch = requireElement<HTMLElement>("#results-research");
const researchWarning = requireElement<HTMLElement>("#research-warning");
const researchRunFacts = requireElement<HTMLElement>("#research-run-facts");
const researchLedgerFacts = requireElement<HTMLElement>("#research-ledger-facts");
const researchProgress = requireElement<HTMLElement>("#research-progress");
const researchProgressFill = requireElement<HTMLElement>("#research-progress-fill");
const researchProgressLabel = requireElement<HTMLElement>("#research-progress-label");
const researchSpec = requireElement<HTMLElement>("#research-spec");
const researchCopy = requireElement<HTMLButtonElement>("#research-copy");
const researchHistoryBody = requireElement<HTMLTableSectionElement>("#research-history-body");
const researchHistoryEmpty = requireElement<HTMLElement>("#research-history-empty");
const researchHistoryCount = requireElement<HTMLElement>("#research-history-count");
const resultExpand = requireElement<HTMLButtonElement>("#results-expand");
const backtestMetrics = requireElement<HTMLElement>("#backtest-metrics");
const backtestWaterfall = requireElement<HTMLElement>("#backtest-waterfall");
const backtestCostNote = requireElement<HTMLElement>("#backtest-cost-note");
const backtestOutcome = requireElement<HTMLElement>("#backtest-outcome");
const backtestOutcomeNote = requireElement<HTMLElement>("#backtest-outcome-note");
const backtestDirections = requireElement<HTMLElement>("#backtest-directions");
const backtestDirectionsNote = requireElement<HTMLElement>("#backtest-directions-note");
const backtestEquity = requireElement<HTMLElement>("#backtest-equity");
const backtestEquityNote = requireElement<HTMLElement>("#backtest-equity-note");
const backtestTrades = requireElement<HTMLTableSectionElement>("#backtest-trades");
const backtestTradesEmpty = requireElement<HTMLElement>("#backtest-trades-empty");
const backtestNote = requireElement<HTMLElement>("#backtest-note");
const resultClose = requireElement<HTMLButtonElement>("#results-close");
const settingsRoot = requireElement<HTMLElement>("#settings-modal");
const settingsKind = requireElement<HTMLElement>("#settings-kind");
const settingsTitle = requireElement<HTMLElement>("#settings-title");
const settingsDesc = requireElement<HTMLElement>("#settings-desc");
const settingsBody = requireElement<HTMLElement>("#settings-body");
const settingsReset = requireElement<HTMLButtonElement>("#settings-reset");
const settingsCancel = requireElement<HTMLButtonElement>("#settings-cancel");
const settingsClose = requireElement<HTMLButtonElement>("#settings-close");
const settingsApply = requireElement<HTMLButtonElement>("#settings-apply");
const analysisAction = requireElement<HTMLDivElement>("#analysis-action");
const analysisAsOf = requireElement<HTMLDivElement>("#analysis-asof");
const analysisSummary = requireElement<HTMLDListElement>("#analysis-summary");
const analysisQuality = requireElement<HTMLDivElement>("#analysis-quality");
const analysisLevels = requireElement<HTMLUListElement>("#analysis-levels");
const analysisLevelsEmpty = requireElement<HTMLParagraphElement>(
  "#analysis-levels-empty",
);
const analysisReasons = requireElement<HTMLUListElement>("#analysis-reasons");
const analysisScenarios = requireElement<HTMLUListElement>("#analysis-scenarios");
const analysisScenariosEmpty = requireElement<HTMLParagraphElement>(
  "#analysis-scenarios-empty",
);
const analysisDisclaimer = requireElement<HTMLParagraphElement>(
  "#analysis-disclaimer",
);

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
let activePane: ChartPane;
let view: ChartPane["view"];
workspace = new ChartWorkspace(
  {
    grid: chartGrid,
    viewStore: createChartViewStateStore(),
    notify: showToast,
    onReadouts: (pane, values) => {
      if (pane.id === workspace.active.id) {
        applyIndicatorReadouts(values);
      }
    },
    onPaneCreate: (pane) => {
      void loadPane(pane, { analysis: false, rerun: false });
    },
    onLoadMore: (pane) => {
      void loadMoreHistory(pane);
    },
    onIntervalChange: (pane, interval) =>
      handlePaneIntervalChange(pane, interval),
    onActiveChange: (pane) => activatePane(pane),
    sharedOverlays: {
      rangeSelection: rangeSelectionEl,
      rangeCapture,
      drawingCapture,
    },
  },
  loadWorkspaceState() ?? defaultWorkspaceState(initialInstrument, initialInterval),
);
activePane = workspace.active;
view = activePane.view;

const results = new StrategyResultsView({
  root: resultRoot,
  name: resultName,
  windowLabel: resultWindow,
  statusBadge: resultStatusBadge,
  tabsHost: resultTabsHost,
  status: resultStatus,
  tabOverview: resultTabOverview,
  tabTrades: resultTabTrades,
  tabResearch: resultTabResearch,
  overviewPane: resultOverview,
  tradesPane: resultTrades,
  researchPane: resultResearch,
  researchWarning,
  researchRunFacts,
  researchLedgerFacts,
  researchProgress,
  researchProgressFill,
  researchProgressLabel,
  researchSpec,
  researchCopy,
  researchHistoryBody,
  researchHistoryEmpty,
  researchHistoryCount,
  expandButton: resultExpand,
  metricsHost: backtestMetrics,
  waterfallHost: backtestWaterfall,
  costNote: backtestCostNote,
  outcomeHost: backtestOutcome,
  outcomeNote: backtestOutcomeNote,
  directionsHost: backtestDirections,
  directionsNote: backtestDirectionsNote,
  equityHost: backtestEquity,
  equityNote: backtestEquityNote,
  tradesHost: backtestTrades,
  tradesEmpty: backtestTradesEmpty,
  note: backtestNote,
  closeButton: resultClose,
  onSelectStrategy: (id) => {
    selectedStrategyId = id;
    updateWorkspace();
  },
  onSelectTrade: (trade) => {
    void focusTrade(trade);
  },
  onClose: () => {
    selectedStrategyId = null;
    updateWorkspace();
  },
});

const settings = new SettingsDialog({
  root: settingsRoot,
  kind: settingsKind,
  title: settingsTitle,
  desc: settingsDesc,
  body: settingsBody,
  reset: settingsReset,
  cancel: settingsCancel,
  close: settingsClose,
  apply: settingsApply,
});

let strategies: StrategyRow[] = [];
let indicatorInstances: IndicatorInstance[] = restoreIndicatorInstancesFromStorage();
const activeStrategies: ActiveStrategy[] = [];

/**
 * 策略目录来自后端；在目录返回前不写 localStorage，避免用空列表覆盖上次保存的配置。
 * 指标目录是静态的，可以同步恢复。
 */
let strategiesRestored = false;
let selectedStrategyId: string | null = null;
let trialRecords: TrialRow[] = [];
let trialsError: string | null = null;

let currentInstrument: Instrument | null = null;
let currentInterval = "1h";
let currentData: ChartResponse | null = null;
currentInstrument = activePane.instrument;
currentInterval = activePane.interval;
currentData = activePane.data;
let chartMode: ChartMode = loadChartMode();
let trendParams: TrendParams = loadTrendParams();
let trendView: TrendChartView | null = null;
let currentTrendData: TrendBarsResponse | null = null;
let trendRequestSeq = 0;
let trendDebounce: number | null = null;
let pendingSelection: RangeSelection | null = null;
let focusSeq = 0;
let toastTimer: number | null = null;
let reviewActive = false;
let loading = false;
let autoRefreshEnabled = false;
let autoRefreshTimer: number | null = null;
let autoRefreshRunning = false;

const addMenu = new AddMenu({
  root: pickerRoot,
  tabIndicator: requireElement<HTMLButtonElement>("#picker-tab-indicator"),
  tabStrategy: requireElement<HTMLButtonElement>("#picker-tab-strategy"),
  search: requireElement<HTMLInputElement>("#picker-search"),
  list: requireElement<HTMLUListElement>("#picker-list"),
  empty: requireElement<HTMLParagraphElement>("#picker-empty"),
  close: requireElement<HTMLButtonElement>("#picker-close"),
  isActive: (kind, id) => {
    if (kind === "indicator") {
      const def = getIndicator(id);
      return def === null || !canAddIndicatorInstance(def, indicatorInstances);
    }
    return activeStrategies.some((item) => item.row.id === id);
  },
  onAddIndicator: (indicator) => {
    addIndicator(indicator);
  },
  onAddStrategy: (strategy) => {
    addStrategy(strategy);
  },
});

const selectionOverlay = new SelectionOverlay({
  root: rangeSelectionEl,
  timeToX: (time) => view.timeToX(time),
  priceToY: (price) => view.priceToY(price),
  barSpacing: () => view.barSpacing(),
  subscribe: (callback) => view.subscribeLayout(callback),
});

const rangeSelection = new RangeSelectionController({
  container: chartGrid,
  capture: rangeCapture,
  hint: rangeHint,
  getBars: () => currentData?.bars ?? [],
  getInterval: () => currentInterval,
  logicalAtX: (x) => view.logicalAtX(x),
  priceAtY: (y) => view.priceAtY(y),
  setInteractionEnabled: (enabled) => view.setInteractionEnabled(enabled),
  setRect: (from, to, top, bottom) => {
    const bars = currentData?.bars ?? [];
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
    if (pendingSelection === null || currentData === null) {
      return "";
    }
    return formatZigzagStructure(
      currentData.symbol,
      currentData.interval,
      pendingSelection,
      currentData.pivots,
      view.pricePrecision(),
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
  currentInstrument: () => currentInstrument,
  onOverlay: (overlay) => view.setTradingOverlay(overlay),
  confirm: (request) => confirmDialog.open(request),
});
tradingPanel.mount();
const replayPanel = new ReplayPanel(panelReplay, {
  scope: () =>
    currentInstrument === null || currentData === null
      ? null
      : {
          instrument: currentInstrument,
          interval: currentInterval,
          data: currentData,
        },
  onFrame: (data, frame) => {
    view.setReplayPinned(true);
    view.render(sliceChartForReplay(data, frame.index));
  },
  onEnd: () => {
    const pane = activePane;
    const data = pane.data;
    if (data === null) {
      return;
    }
    pane.view.render(data);
    applyIndicatorsToPane(pane);
    if (pane.query !== null) {
      void syncPaneStudies(pane, data, pane.query);
    }
  },
  onActiveChange: (active) => {
    if (!active) {
      view.setReplayPinned(false);
      scheduleAutoRefresh();
    }
    appRoot.classList.toggle("replay-active", active);
  },
});
void replayPanel.mount();
let drawingScope: string | null = null;
const drawingController = new DrawingController({
  chartHost: workspace.active.chartHost,
  capture: drawingCapture,
  toolbar: drawingToolbar,
  hint: drawingHint,
  visibilityPanel: drawingVisibility,
  viewport: {
    timeToX: (time) => view.timeToXExtrapolated(time),
    timeAtX: (x) => view.timeAtXExtrapolated(x),
    priceToY: (price) => view.priceToY(price),
    priceAtY: (y) => view.priceAtY(y),
    pricePrecision: () => view.pricePrecision(),
    snapPoint: (x, y) => view.snapDrawingPoint(x, y),
    plotWidth: () => view.plotWidth(),
    plotHeight: () => view.plotHeight(),
    setInteractionEnabled: (enabled) => view.setInteractionEnabled(enabled),
    setDrawings: (state) => view.setDrawings(state),
    setDrawingsVisible: (visible) => view.setDrawingsVisible(visible),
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

type SidePanel =
  | "analysis"
  | "patterns"
  | "watchlist"
  | "speed"
  | "trading"
  | "replay"
  | "none";

let sidePanel: SidePanel = "none";
let patterns: Pattern[] = [];
let activePatternId: string | null = null;
let patternMinScore = loadPatternMinScore();

const appRoot = requireElement<HTMLElement>("#app");
let preReviewPrefs: (Instrument & { interval: string }) | null = null;

const review = new ReviewController({
  workspace: requireElement<HTMLElement>(".workspace"),
  chartView: view,
  renderChart: (data, query) =>
    applyPaneChart(workspace.active, data, false, query),
  enter: () => {
    reviewActive = true;
    preReviewPrefs =
      currentInstrument === null
        ? null
        : { ...currentInstrument, interval: currentInterval };
    appRoot.classList.add("review-active");
    workspace.setFocused(true);
    setSidePanel("none");
    results.hide();
    addMenu.close();
    if (rangeSelection.isActive) {
      rangeSelection.cancel();
    }
    drawingController.deactivate();
  },
  exit: () => {
    reviewActive = false;
    appRoot.classList.remove("review-active");
    workspace.setFocused(false);
    if (preReviewPrefs !== null) {
      symbolInput.value = displayAlias(preReviewPrefs);
      setActiveInterval(preReviewPrefs.interval);
    } else {
      setActiveInterval("1h");
    }
    void load();
  },
  notify: showToast,
  patternMinScore: () => patternMinScore,
  isDrawingActive: () =>
    drawingController.isDrawingMode() || rangeSelection.isActive,
});

/** 自选列表行情：价格与 24h 涨跌幅，单位均为小数。 */
interface WatchQuote {
  price: number;
  change: number;
}

const WATCH_QUOTE_TTL_MS = 60_000;
const WATCH_QUOTE_INTERVAL = "1h";
const WATCH_QUOTE_BARS = 50;
const WATCH_QUOTE_CONCURRENCY = 4;

const watchlist = loadWatchlist();
let watchQuoteSeq = 0;
const watchQuoteCache = new Map<string, { quote: WatchQuote; at: number }>();
const watchQuoteCells = new Map<
  string,
  { price: HTMLElement; change: HTMLElement }
>();

function setLoading(next: boolean): void {
  loading = next;
  submitButton.disabled = next;
  submitButton.textContent = next ? "加载中…" : "加载";
  rangeToolButton.disabled = next || currentData === null;
  if (next) {
    statusText.textContent = "加载中…";
    statusWrap.classList.add("busy");
    statusWrap.classList.remove("error");
  }
}

function setStatus(text: string, error = false): void {
  statusText.textContent = text;
  statusWrap.classList.toggle("error", error);
  statusWrap.classList.remove("busy");
}

function showError(message: string): void {
  errorBox.textContent = message;
  errorBox.hidden = false;
}

function hideError(): void {
  errorBox.hidden = true;
  errorBox.textContent = "";
}

function showToast(message: string): void {
  toast.textContent = message;
  toast.hidden = false;
  if (toastTimer !== null) {
    window.clearTimeout(toastTimer);
  }
  toastTimer = window.setTimeout(() => {
    toast.hidden = true;
    toastTimer = null;
  }, 4200);
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

interface ParamDefinition {
  name: string;
  kind: "int" | "float" | "bool";
  default: number;
  min: number;
  max: number;
}

/** 用当前参数目录校正缓存值：缺失/非法回默认，越界夹到范围内，int 取整。 */
function mergeParamValues(
  defs: readonly ParamDefinition[],
  values: Record<string, number>,
): Record<string, number> {
  const merged: Record<string, number> = {};
  for (const def of defs) {
    const raw = values[def.name];
    const base =
      typeof raw === "number" && Number.isFinite(raw) ? raw : def.default;
    const clamped = Math.min(def.max, Math.max(def.min, base));
    merged[def.name] = def.kind === "int" ? Math.round(clamped) : clamped;
  }
  return merged;
}

/** v2 优先；没有 v2 时懒迁移 v1，写成功后再删旧 key。 */
function restoreIndicatorInstancesFromStorage(): IndicatorInstance[] {
  const storage = loadIndicatorStorage();
  if (storage.current !== null) {
    const parsed = parseStoredIndicatorInstances(storage.current);
    if (parsed !== null) {
      return restoreIndicatorInstances(parsed);
    }
  }
  if (storage.legacy !== null) {
    const migrated = migrateLegacyIndicatorStates(storage.legacy, INDICATORS);
    if (migrated !== null) {
      saveIndicatorInstances(migrated);
      return restoreIndicatorInstances(migrated);
    }
  }
  return restoreIndicatorInstances(null);
}

function persistIndicators(): void {
  saveIndicatorInstances(serializeIndicatorInstances(indicatorInstances));
}

function clampPercentValue(value: number, fallback: number): number {
  if (!Number.isFinite(value)) {
    return fallback;
  }
  return Math.min(MAX_COST_PERCENT, Math.max(0, value));
}

/**
 * 策略目录就绪后恢复工作区；只恢复仍存在的策略，参数按当前目录校正。
 * 回测结果不落盘，恢复后由 rerunStrategies 按当前行情重跑。
 */
function restoreActiveStrategies(): void {
  if (strategiesRestored) {
    return;
  }
  strategiesRestored = true;
  const stored = loadStrategyWorkspace();
  if (stored === null) {
    return;
  }
  const seen = new Set<string>();
  for (const item of stored.strategies) {
    const row = strategies.find((candidate) => candidate.id === item.id);
    if (row === undefined || seen.has(row.id)) {
      continue;
    }
    seen.add(row.id);
    activeStrategies.push({
      row,
      color: item.color,
      params: mergeParamValues(row.params, item.params),
      bars: BARS_OPTIONS.includes(item.bars) ? item.bars : DEFAULT_STRATEGY_BARS,
      segment: item.segment,
      feePercent: clampPercentValue(item.feePercent, DEFAULT_FEE_PERCENT),
      slippagePercent: clampPercentValue(
        item.slippagePercent,
        DEFAULT_SLIPPAGE_PERCENT,
      ),
      visible: item.visible,
      running: false,
      error: null,
      run: null,
      seq: 0,
    });
  }
  const selectedExists = activeStrategies.some(
    (item) => item.row.id === stored.selectedId,
  );
  if (stored.selectedId === null) {
    // 用户主动关闭了结果抽屉：保留「不选中」，刷新后不重新弹出。
    selectedStrategyId = null;
  } else {
    selectedStrategyId = selectedExists
      ? stored.selectedId
      : (activeStrategies[0]?.row.id ?? null);
  }
  updateWorkspace();
  if (activeStrategies.length > 0 && currentData !== null && !reviewActive) {
    rerunStrategies();
  }
}

function persistStrategies(): void {
  if (!strategiesRestored) {
    return;
  }
  saveStrategyWorkspace({
    selectedId: selectedStrategyId,
    strategies: activeStrategies.map((strategy) => ({
      id: strategy.row.id,
      color: strategy.color,
      params: strategy.params,
      bars: strategy.bars,
      segment: strategy.segment,
      feePercent: strategy.feePercent,
      slippagePercent: strategy.slippagePercent,
      visible: strategy.visible,
    })),
  });
}

function formatPrice(value: number): string {
  return PRICE_FORMAT.format(value);
}

function formatAtr(value: number | null): string {
  if (value === null) {
    return "ATR —";
  }
  const sign = value >= 0 ? "+" : "";
  return `${sign}${value.toFixed(2)} ATR`;
}

function formatAsOf(seconds: number | null): string {
  if (seconds === null) {
    return "as_of —";
  }
  const iso = new Date(seconds * 1000).toISOString();
  return `as_of ${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
}

function formatPercent(value: number): string {
  return `${(value * 100).toFixed(2)}%`;
}

function appendSummaryRow(label: string, value: string): void {
  const term = document.createElement("dt");
  term.textContent = label;
  const detail = document.createElement("dd");
  detail.textContent = value;
  analysisSummary.append(term, detail);
}

function renderQuality(snapshot: AnalysisResponse["snapshot"]): void {
  const quality = snapshot.quality;
  const missing: string[] = [];
  if (!quality.warmup_ok) {
    missing.push("历史不足");
  }
  if (!quality.atr_ready) {
    missing.push("ATR 未就绪");
  }
  if (!quality.ema_ready) {
    missing.push("EMA200 未就绪");
  }
  analysisQuality.classList.toggle("warn", missing.length > 0);
  analysisQuality.textContent =
    missing.length === 0
      ? `数据就绪：${quality.bars} 根 K 线`
      : `数据警告：${missing.join(" · ")}`;
}

function renderLevels(snapshot: AnalysisResponse["snapshot"]): void {
  analysisLevels.replaceChildren();
  analysisLevelsEmpty.hidden = snapshot.levels.length > 0;
  for (const level of snapshot.levels) {
    const item = document.createElement("li");
    const title = document.createElement("span");
    title.className = "level-title";
    title.textContent = `${LEVEL_LABELS[level.kind]} ${formatPrice(level.price)}`;
    const meta = document.createElement("span");
    meta.className = "level-meta";
    meta.textContent = `${SOURCE_LABELS[level.source]} · ${formatAtr(level.distance_atr)}`;
    item.append(title, meta);
    analysisLevels.append(item);
  }
}

function renderReasons(reasons: AnalysisResponse["guidance"]["reasons"]): void {
  analysisReasons.replaceChildren();
  for (const reason of reasons) {
    const item = document.createElement("li");
    item.textContent = reason.message;
    item.title = reason.code;
    analysisReasons.append(item);
  }
}

function renderScenarios(
  scenarios: AnalysisResponse["guidance"]["scenarios"],
): void {
  analysisScenarios.replaceChildren();
  analysisScenariosEmpty.hidden = scenarios.length > 0;
  for (const scenario of scenarios) {
    const item = document.createElement("li");
    const title = document.createElement("span");
    title.textContent = scenario.label;
    const meta = document.createElement("span");
    meta.className = "level-meta";
    meta.textContent =
      scenario.invalidation_price === null
        ? "无明确失效位"
        : `失效 ${formatPrice(scenario.invalidation_price)}`;
    item.append(title, meta);
    analysisScenarios.append(item);
  }
}

function renderAnalysis(data: AnalysisResponse): void {
  const snapshot = data.snapshot;
  const guidance = data.guidance;
  analysisAction.textContent = ACTION_LABELS[guidance.action];
  analysisAction.className = `decision-action ${guidance.action}`;
  analysisAsOf.textContent = formatAsOf(snapshot.as_of_time);

  analysisSummary.replaceChildren();
  appendSummaryRow("结构", STATE_LABELS[snapshot.structure.state]);
  const range = snapshot.structure.range;
  appendSummaryRow("区间形态", range ? SHAPE_LABELS[range.shape] : "—");
  appendSummaryRow("区间位置", range ? LOCATION_LABELS[range.location] : "—");
  if (range !== null && range.width_atr !== null) {
    appendSummaryRow(
      "区间宽度",
      `${range.width_atr.toFixed(2)} ATR · 上${range.upper_touches}/下${range.lower_touches}`,
    );
  }
  appendSummaryRow("波动", VOL_LABELS[snapshot.regime.vol]);
  appendSummaryRow("趋势位置", TREND_LABELS[snapshot.regime.trend]);
  appendSummaryRow("现价", formatPrice(snapshot.last_price));
  appendSummaryRow("已确认形态", `${snapshot.patterns.length} 个`);

  renderQuality(snapshot);
  renderLevels(snapshot);
  renderReasons(guidance.reasons);
  renderScenarios(guidance.scenarios);
  analysisDisclaimer.textContent = guidance.disclaimer;
}

function renderAnalysisError(message: string): void {
  analysisAction.textContent = "分析不可用";
  analysisAction.className = "decision-action";
  analysisAsOf.textContent = "";
  analysisSummary.replaceChildren();
  analysisQuality.textContent = message;
  analysisQuality.classList.add("warn");
  analysisLevels.replaceChildren();
  analysisLevelsEmpty.hidden = false;
  analysisReasons.replaceChildren();
  const item = document.createElement("li");
  item.textContent = message;
  analysisReasons.append(item);
  analysisScenarios.replaceChildren();
  analysisScenariosEmpty.hidden = false;
  analysisDisclaimer.textContent = "";
}

function createPatternItem(pattern: Pattern): HTMLLIElement {
  const item = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "pattern-item";
  button.dataset["id"] = pattern.id;
  if (pattern.id === activePatternId) {
    button.classList.add("active");
  }

  const top = document.createElement("span");
  top.className = "pattern-row";
  const name = document.createElement("span");
  name.className = "pattern-name";
  name.textContent = pattern.name;
  const direction = document.createElement("span");
  direction.className = `badge ${pattern.direction}`;
  direction.textContent = DIRECTION_LABELS[pattern.direction];
  const statusBadge = document.createElement("span");
  statusBadge.className = `badge ${pattern.status}`;
  statusBadge.textContent = STATUS_LABELS[pattern.status];
  if (pattern.forming_reason !== null) {
    statusBadge.title = FORMING_TITLES[pattern.forming_reason];
  }
  top.append(name, direction, statusBadge);

  const meta = document.createElement("span");
  meta.className = "pattern-meta";
  meta.textContent =
    `${formatRange(pattern.start_time)} → ${formatRange(pattern.end_time)}` +
    ` · 匹配 ${pattern.score.toFixed(2)}`;

  button.append(top, meta);
  button.addEventListener("click", () => {
    activePatternId = pattern.id;
    for (const element of patternList.querySelectorAll<HTMLButtonElement>(
      ".pattern-item",
    )) {
      element.classList.toggle("active", element.dataset["id"] === activePatternId);
    }
    view.focusPattern(pattern);
  });
  item.append(button);
  return item;
}

function applyFilter(): void {
  const query = patternSearch.value.trim().toLowerCase();
  const filtered = patterns.filter(
    (pattern) =>
      pattern.name.toLowerCase().includes(query) ||
      pattern.kind.includes(query),
  );
  patternCount.textContent =
    patterns.length === 0 ? "" : `${filtered.length}/${patterns.length}`;
  patternList.replaceChildren();

  if (
    activePatternId !== null &&
    filtered.every((pattern) => pattern.id !== activePatternId)
  ) {
    activePatternId = null;
    view.clearPattern();
  }

  if (filtered.length === 0) {
    patternEmpty.hidden = false;
    patternEmpty.textContent =
      patterns.length === 0 ? "当前周期未识别到形态" : "没有匹配的形态";
    return;
  }

  patternEmpty.hidden = true;
  const fragment = document.createDocumentFragment();
  for (const pattern of filtered) {
    fragment.append(createPatternItem(pattern));
  }
  patternList.append(fragment);
}

/** 形态清单随数据重绘；同一标的同周期刷新时，选中的形态仍在结果里就保持高亮。 */
function renderPatterns(next: Pattern[], preserveSelection: boolean): void {
  patterns = next;
  const active =
    !preserveSelection || activePatternId === null
      ? null
      : (next.find((pattern) => pattern.id === activePatternId) ?? null);
  activePatternId = active?.id ?? null;
  if (active !== null) {
    view.focusPattern(active);
  } else {
    view.clearPattern();
  }
  applyFilter();
}

function formatSignedPct(value: number, digits = 2): string {
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(digits)}%`;
}

function appendSpeedRow(label: string, value: string): void {
  const term = document.createElement("dt");
  term.textContent = label;
  const detail = document.createElement("dd");
  detail.textContent = value;
  speedFacts.append(term, detail);
}

function renderTrendSpeed(speed: TrendSpeed | null): void {
  speedFacts.replaceChildren();
  if (speed === null) {
    speedShape.textContent = "样本不足";
    speedShape.className = "speed-shape";
    speedRange.textContent = "";
    speedEmpty.hidden = false;
    speedEmpty.textContent = "至少需要 6 个已确认 zigzag 折点";
    return;
  }

  speedEmpty.hidden = true;
  speedShape.textContent = TREND_SHAPE_LABELS[speed.shape];
  speedShape.className = `speed-shape ${speed.shape}`;
  speedRange.textContent =
    `${formatRange(speed.start_time)} → ${formatRange(speed.end_time)}` +
    ` · ${speed.span_bars} 根`;

  appendSpeedRow(
    "高点速度",
    `${formatSignedPct(speed.high_speed_pct, 3)}/根 · 累计 ${formatSignedPct(speed.high_change_pct)}`,
  );
  appendSpeedRow(
    "低点速度",
    `${formatSignedPct(speed.low_speed_pct, 3)}/根 · 累计 ${formatSignedPct(speed.low_change_pct)}`,
  );
  if (speed.width_speed_pct === null || speed.width_change_pct === null) {
    appendSpeedRow("宽度变化", "—");
  } else {
    const direction =
      speed.width_change_pct < 0
        ? "收窄"
        : speed.width_change_pct > 0
          ? "扩张"
          : "持平";
    appendSpeedRow(
      "宽度变化",
      `${direction} ${Math.abs(speed.width_change_pct).toFixed(2)}%（首末） · ` +
        `${formatSignedPct(speed.width_speed_pct, 3)}/根`,
    );
  }
  appendSpeedRow("样本", `${speed.high_count} 高 · ${speed.low_count} 低`);
  appendSpeedRow(
    "拟合 R²",
    `高 ${speed.high_r2 === null ? "—" : speed.high_r2.toFixed(2)}` +
      ` · 低 ${speed.low_r2 === null ? "—" : speed.low_r2.toFixed(2)}`,
  );
}

function formatRange(seconds: number): string {
  const iso = new Date(seconds * 1000).toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)}`;
}

function setSidePanel(next: SidePanel): void {
  sidePanel = next;
  side.hidden = next === "none";
  side.classList.toggle("watchlist-active", next === "watchlist");
  side.classList.toggle("trading-active", next === "trading");
  side.classList.toggle("replay-active", next === "replay");
  appRoot.classList.toggle("replay-panel-open", next === "replay");
  panelWatchlist.hidden = next !== "watchlist";
  panelAnalysis.hidden = next !== "analysis";
  panelSpeed.hidden = next !== "speed";
  panelPatterns.hidden = next !== "patterns";
  panelTrading.hidden = next !== "trading";
  panelReplay.hidden = next !== "replay";
  railWatchlist.classList.toggle("active", next === "watchlist");
  railAnalysis.classList.toggle("active", next === "analysis");
  railSpeed.classList.toggle("active", next === "speed");
  railPatterns.classList.toggle("active", next === "patterns");
  railTrading.classList.toggle("active", next === "trading");
  railReplay.classList.toggle("active", next === "replay");
  tradingToggle.classList.toggle("active", next === "trading");
  railWatchlist.setAttribute("aria-expanded", String(next === "watchlist"));
  railAnalysis.setAttribute("aria-expanded", String(next === "analysis"));
  railSpeed.setAttribute("aria-expanded", String(next === "speed"));
  railPatterns.setAttribute("aria-expanded", String(next === "patterns"));
  railTrading.setAttribute("aria-expanded", String(next === "trading"));
  railReplay.setAttribute("aria-expanded", String(next === "replay"));
  view.setTrendSpeedVisible(next === "speed");
  if (next === "watchlist") {
    renderWatchlist();
    void refreshWatchlistQuotes();
  }
  if (next === "patterns") {
    applyFilter();
  }
  if (next === "trading") {
    tradingPanel.start();
  } else {
    tradingPanel.stop();
  }
  if (next !== "replay") {
    void replayPanel.abort();
  }
}

function toggleSidePanel(target: Exclude<SidePanel, "none">): void {
  setSidePanel(sidePanel === target ? "none" : target);
}

function currentKey(): string | null {
  return currentInstrument === null ? null : instrumentKey(currentInstrument);
}

function isWatched(instrument: Instrument): boolean {
  return watchlist.some((item) => sameInstrument(item, instrument));
}

function renderWatchlist(): void {
  watchQuoteCells.clear();
  watchlistList.replaceChildren();
  watchlistCount.textContent =
    watchlist.length === 0 ? "" : `${watchlist.length} 个品种`;
  watchlistHead.hidden = watchlist.length === 0;
  watchlistEmpty.hidden = watchlist.length !== 0;
  const inList = currentInstrument !== null && isWatched(currentInstrument);
  watchlistAdd.disabled = currentInstrument === null || inList;
  watchlistAdd.textContent = inList ? "已添加" : "+ 当前";

  const fragment = document.createDocumentFragment();
  for (const item of watchlist) {
    fragment.append(watchlistRow(item));
  }
  watchlistList.append(fragment);
}

function watchlistRow(instrument: Instrument): HTMLLIElement {
  const key = instrumentKey(instrument);
  const alias = displayAlias(instrument);
  const item = document.createElement("li");
  item.className = "watchlist-item";
  item.dataset["instrument"] = key;
  if (currentInstrument !== null && sameInstrument(instrument, currentInstrument)) {
    item.classList.add("active");
  }

  const row = document.createElement("button");
  row.type = "button";
  row.className = "watchlist-row";
  row.title = `切换到 ${alias}（${marketLabel(instrument.market)}）`;
  row.addEventListener("click", () => {
    if (currentInstrument !== null && sameInstrument(instrument, currentInstrument)) {
      return;
    }
    symbolInput.value = alias;
    void load();
  });

  const name = document.createElement("span");
  name.className = "watchlist-name";
  const symbol = document.createElement("span");
  symbol.className = "watchlist-symbol";
  symbol.textContent = alias;
  const tag = document.createElement("span");
  tag.className = `watchlist-market ${instrument.market}`;
  tag.textContent = instrument.market === "spot" ? "现货" : "永续";
  name.append(symbol, tag);

  const price = document.createElement("span");
  price.className = "watchlist-price";
  price.textContent = "—";

  const change = document.createElement("span");
  change.className = "watchlist-change";
  change.textContent = "—";

  watchQuoteCells.set(key, { price, change });
  row.append(name, price, change);

  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "watchlist-remove";
  remove.title = `从自选移除 ${alias}`;
  remove.setAttribute("aria-label", `从自选移除 ${alias}`);
  remove.textContent = "×";
  remove.addEventListener("click", () => {
    removeFromWatchlist(instrument);
  });

  item.append(row, remove);

  const cached = watchQuoteCache.get(key);
  if (cached !== undefined) {
    applyWatchQuote(key, cached.quote);
  }
  return item;
}

function updateWatchlistActive(): void {
  const key = currentKey();
  for (const item of watchlistList.querySelectorAll<HTMLElement>(
    ".watchlist-item",
  )) {
    item.classList.toggle(
      "active",
      key !== null && item.dataset["instrument"] === key,
    );
  }
  const inList = currentInstrument !== null && isWatched(currentInstrument);
  watchlistAdd.disabled = currentInstrument === null || inList;
  watchlistAdd.textContent = inList ? "已添加" : "+ 当前";
}

function addCurrentToWatchlist(): void {
  const instrument = currentInstrument;
  if (instrument === null) {
    showToast("请先加载一个交易对");
    return;
  }
  if (isWatched(instrument)) {
    showToast(`${displayAlias(instrument)} 已在自选列表`);
    return;
  }
  if (watchlist.length >= MAX_WATCHLIST) {
    showToast(`自选列表最多 ${MAX_WATCHLIST} 个品种`);
    return;
  }
  watchlist.push(instrument);
  saveWatchlist(watchlist);
  renderWatchlist();
  void refreshWatchlistQuotes();
}

function removeFromWatchlist(instrument: Instrument): void {
  const index = watchlist.findIndex((item) => sameInstrument(item, instrument));
  if (index < 0) {
    return;
  }
  watchlist.splice(index, 1);
  saveWatchlist(watchlist);
  renderWatchlist();
}

function applyWatchQuote(key: string, quote: WatchQuote | null): void {
  const cells = watchQuoteCells.get(key);
  if (cells === undefined) {
    return;
  }
  if (quote === null) {
    cells.price.textContent = "—";
    cells.price.classList.remove("positive", "negative");
    cells.change.textContent = "—";
    cells.change.classList.remove("positive", "negative");
    return;
  }
  cells.price.textContent = formatQuotePrice(quote.price);
  cells.change.textContent = `${quote.change >= 0 ? "+" : ""}${(quote.change * 100).toFixed(2)}%`;
  cells.change.classList.toggle("positive", quote.change > 0);
  cells.change.classList.toggle("negative", quote.change < 0);
}

function formatQuotePrice(value: number): string {
  const digits = value >= 1000 ? 2 : value >= 1 ? 3 : value >= 0.01 ? 4 : 6;
  return value.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: digits,
  });
}

function quoteFromChart(data: ChartResponse): WatchQuote | null {
  const bars = data.bars;
  const last = bars.at(-1);
  if (last === undefined) {
    return null;
  }
  const reference = bars.at(-25) ?? bars[0];
  const base = reference?.close ?? last.close;
  if (base <= 0) {
    return null;
  }
  return { price: last.close, change: last.close / base - 1 };
}

async function refreshWatchlistQuotes(force = false): Promise<void> {
  const seq = ++watchQuoteSeq;
  const items = [...watchlist];
  if (items.length === 0) {
    watchlistCount.textContent = "";
    return;
  }
  watchlistRefresh.disabled = true;
  watchlistCount.textContent = "行情刷新中…";
  try {
    for (
      let index = 0;
      index < items.length;
      index += WATCH_QUOTE_CONCURRENCY
    ) {
      const chunk = items.slice(index, index + WATCH_QUOTE_CONCURRENCY);
      await Promise.all(
        chunk.map(async (instrument) => {
          const key = instrumentKey(instrument);
          if (seq !== watchQuoteSeq || !isWatched(instrument)) {
            return;
          }
          const cached = watchQuoteCache.get(key);
          if (
            !force &&
            cached !== undefined &&
            Date.now() - cached.at < WATCH_QUOTE_TTL_MS
          ) {
            applyWatchQuote(key, cached.quote);
            return;
          }
          try {
            const data = await fetchChart({
              market: instrument.market,
              symbol: instrument.symbol,
              interval: WATCH_QUOTE_INTERVAL,
              limit: WATCH_QUOTE_BARS,
            });
            if (
              data.market !== instrument.market ||
              data.symbol !== instrument.symbol
            ) {
              throw new Error(
                `行情身份不一致：请求 ${instrument.market}:${instrument.symbol}，返回 ${data.market}:${data.symbol}`,
              );
            }
            const quote = quoteFromChart(data);
            if (quote !== null) {
              watchQuoteCache.set(key, { quote, at: Date.now() });
            }
            if (seq === watchQuoteSeq && isWatched(instrument)) {
              applyWatchQuote(key, quote);
            }
          } catch {
            if (seq === watchQuoteSeq && isWatched(instrument)) {
              applyWatchQuote(key, null);
            }
          }
        }),
      );
    }
  } finally {
    if (seq === watchQuoteSeq) {
      watchlistRefresh.disabled = false;
      watchlistCount.textContent =
        watchlist.length === 0 ? "" : `${watchlist.length} 个品种`;
    }
  }
}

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
  const endX = view.coordinateAtTime(selection.endTime) ?? anchor.width - 80;
  timeframeMenu.open({
    selection,
    currentInterval,
    anchor,
    endX,
    maxBars: MAX_RANGE_BARS,
    priceDigits: view.pricePrecision(),
  });
}

function openFloatingChart(interval: string): void {
  const selection = pendingSelection;
  const data = currentData;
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
  const endX = view.coordinateAtTime(selection.endTime) ?? anchor.width - 80;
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
  currentInterval = interval;
  intervalSelect.value = interval;
}

function getTrendView(): TrendChartView {
  if (trendView === null) {
    trendView = new TrendChartView({
      container: trendContainer,
      readout: trendReadout,
      jumpLatest: trendJumpLatest,
    });
  }
  return trendView;
}

function trendQueryFor(
  instrument: Instrument,
  interval: string,
): TrendBarsQuery {
  return {
    market: instrument.market,
    symbol: instrument.symbol,
    interval,
    limit: LIMIT,
    atrPeriod: trendParams.period,
    atrMultiple: trendParams.multiple,
  };
}

function trendScopeMatches(
  data: TrendBarsResponse | null,
  instrument: Instrument,
  interval: string,
): data is TrendBarsResponse {
  return (
    data !== null &&
    data.market === instrument.market &&
    data.symbol === instrument.symbol &&
    data.interval === interval &&
    data.atr_period === trendParams.period &&
    Math.abs(data.atr_multiple - trendParams.multiple) < 1e-9
  );
}

function syncTrendHeader(data: TrendBarsResponse): void {
  chartSymbol.textContent = displayAlias(data);
  chartInterval.textContent = data.interval;
  chartMarket.textContent = marketLabel(data.market);
  const completed = data.bars.filter((bar) => bar.is_complete).length;
  if (data.bars.length === 0) {
    setStatus(`预热中 · 前 ${data.warmup_bars} 根`);
  } else {
    setStatus(`${data.bars.length} 段 · ${completed} 完成`);
  }
  if (data.stale) {
    setStatus("缓存数据", true);
    showError(data.warning ?? "行情源不可用，当前显示缓存数据。");
  } else {
    hideError();
  }
}

function syncTimeHeader(data: ChartResponse): void {
  setStatus(
    `${data.bars.length} 根 · ${data.pivots.length} 折点 · ${data.patterns.length} 形态`,
  );
  if (data.stale) {
    setStatus("缓存数据", true);
    showError(data.warning ?? "行情源不可用，当前显示缓存数据。");
  } else {
    hideError();
  }
}

function renderTrend(data: TrendBarsResponse, resetView: boolean): void {
  if (chartMode !== "trend") {
    return;
  }
  const view = getTrendView();
  view.setVisible(true);
  view.render(data, trendParams.showIncomplete, resetView);
}

async function loadTrend(
  instrument: Instrument,
  interval: string,
  resetView: boolean,
): Promise<void> {
  const sequence = ++trendRequestSeq;
  const data = await fetchTrendBars(trendQueryFor(instrument, interval));
  if (sequence !== trendRequestSeq || chartMode !== "trend") {
    return;
  }
  if (data.market !== instrument.market || data.symbol !== instrument.symbol) {
    throw new Error(
      `行情身份不一致：请求 ${instrument.market}:${instrument.symbol}，` +
        `返回 ${data.market}:${data.symbol}`,
    );
  }
  currentTrendData = data;
  currentInstrument = { market: data.market, symbol: data.symbol };
  tradingPanel.instrumentChanged();
  currentInterval = data.interval;
  syncTrendHeader(data);
  renderTrend(data, resetView);
}

function reloadTrend(resetView: boolean): void {
  const instrument = handleSymbol();
  if (instrument === null) {
    return;
  }
  setLoading(true);
  hideError();
  void loadTrend(instrument, currentInterval, resetView)
    .catch((error) => {
      setStatus("加载失败", true);
      showError(errorMessage(error));
    })
    .finally(() => {
      setLoading(false);
      scheduleAutoRefresh();
    });
}

function applyTrendInputs(): void {
  trendPeriodInput.value = String(trendParams.period);
  trendMultipleInput.value = String(trendParams.multiple);
  trendIncompleteToggle.checked = trendParams.showIncomplete;
}

function applyModeUi(): void {
  const trend = chartMode === "trend";
  document.body.classList.toggle("trend-mode", trend);
  trendControls.hidden = !trend;
  chartModeBadge.hidden = !trend;
  chartHeader.hidden = !trend;
  chartGrid.hidden = trend;
  trendContainer.hidden = !trend;
  trendReadout.hidden = !trend;
  if (!trend) {
    trendJumpLatest.hidden = true;
  }
  for (const button of viewSwitch.querySelectorAll<HTMLButtonElement>("button")) {
    button.classList.toggle("active", button.dataset["view"] === chartMode);
  }
  for (const pane of workspace.visiblePanes()) {
    pane.view.setInteractionEnabled(!trend);
  }
  drawingController.setEnabled(!trend);
  if (trend) {
    setLayoutMenuOpen(false);
    rangeSelection.cancel();
    clearAllSelection();
    addMenu.close();
    results.hide();
    setSidePanel("none");
    getTrendView().setVisible(true);
  } else {
    requestAnimationFrame(() => {
      for (const pane of workspace.visiblePanes()) {
        pane.view.refreshLayout();
      }
    });
  }
}

function switchChartMode(mode: ChartMode): void {
  if (mode === chartMode || reviewActive) {
    return;
  }
  const instrument = handleSymbol();
  if (instrument === null) {
    return;
  }

  chartMode = mode;
  saveChartMode(mode);
  if (trendDebounce !== null) {
    window.clearTimeout(trendDebounce);
    trendDebounce = null;
  }
  if (mode === "time") {
    trendRequestSeq += 1;
  }
  applyModeUi();

  if (mode === "trend") {
    if (trendScopeMatches(currentTrendData, instrument, currentInterval)) {
      syncTrendHeader(currentTrendData);
      renderTrend(currentTrendData, false);
      return;
    }
    reloadTrend(true);
    return;
  }

  const matches =
    currentData !== null &&
    currentData.market === instrument.market &&
    currentData.symbol === instrument.symbol &&
    currentData.interval === currentInterval;
  if (matches && currentData !== null) {
    syncTimeHeader(currentData);
    requestAnimationFrame(() => {
      for (const pane of workspace.visiblePanes()) {
        pane.view.refreshLayout();
      }
    });
    if (workspace.visiblePanes().some((pane) => pane.data === null)) {
      void load();
    } else {
      // 趋势模式下自动刷新只更新趋势图；切回时间图时静默补一次最新行情。
      void refreshChart();
    }
  } else {
    void load();
  }
}

function updateTrendParams(): void {
  const periodRaw = Number(trendPeriodInput.value);
  const multipleRaw = Number(trendMultipleInput.value);
  const next: TrendParams = {
    period: Number.isFinite(periodRaw)
      ? Math.min(200, Math.max(2, Math.round(periodRaw)))
      : DEFAULT_TREND_PARAMS.period,
    multiple: Number.isFinite(multipleRaw)
      ? Math.min(10, Math.max(0.1, multipleRaw))
      : DEFAULT_TREND_PARAMS.multiple,
    showIncomplete: trendIncompleteToggle.checked,
  };
  const recompute =
    next.period !== trendParams.period ||
    Math.abs(next.multiple - trendParams.multiple) >= 1e-9;
  trendParams = next;
  saveTrendParams(next);
  applyTrendInputs();

  if (chartMode !== "trend") {
    return;
  }
  if (!recompute) {
    if (currentTrendData !== null) {
      renderTrend(currentTrendData, false);
    }
    return;
  }

  currentTrendData = null;
  if (trendDebounce !== null) {
    window.clearTimeout(trendDebounce);
  }
  trendDebounce = window.setTimeout(() => {
    trendDebounce = null;
    reloadTrend(true);
  }, 300);
}

function restorePrefs(): void {
  syncTopbarFromActive();
}

function handleSymbol(): Instrument | null {
  const parsed = parseAlias(symbolInput.value);
  if (!parsed.ok) {
    showError(parsed.message);
    return null;
  }
  symbolInput.value = parsed.value.alias;
  return { market: parsed.value.market, symbol: parsed.value.symbol };
}

interface LoadPaneOptions {
  analysis?: boolean;
  rerun?: boolean;
}

async function load(): Promise<void> {
  void replayPanel.abort();
  const instrument = handleSymbol();
  if (instrument === null) {
    return;
  }

  clearAllSelection();
  savePrefs({ ...instrument, interval: currentInterval });
  focusSeq += 1;

  if (chartMode === "trend") {
    setLoading(true);
    hideError();
    workspace.setInstrument(instrument);
    currentInstrument = instrument;
    try {
      await loadTrend(instrument, currentInterval, true);
    } catch (error) {
      setStatus("加载失败", true);
      showError(errorMessage(error));
    } finally {
      setLoading(false);
      scheduleAutoRefresh();
    }
    return;
  }

  setLoading(true);
  hideError();
  workspace.setInstrument(instrument);
  currentInstrument = instrument;
  syncTopbarFromActive();

  try {
    await Promise.all(
      workspace.visiblePanes().map((pane) =>
        loadPane(pane, {
          analysis: pane.id === workspace.active.id,
          rerun: pane.id === workspace.active.id,
        }),
      ),
    );
  } finally {
    setLoading(false);
    // 手动加载后重新计时，避免刚加载完又被自动刷新拉一次。
    scheduleAutoRefresh();
  }
}

async function loadActivePane(): Promise<void> {
  setLoading(true);
  hideError();
  try {
    await loadPane(workspace.active, { analysis: true, rerun: true });
  } finally {
    setLoading(false);
    scheduleAutoRefresh();
  }
}

/** 加载单个面板；非活动面板只更新自己的状态，不写活动面板全局态。 */
async function loadPane(
  pane: ChartPane,
  options: LoadPaneOptions = {},
): Promise<void> {
  if (chartMode === "trend") {
    return;
  }
  const instrument = pane.instrument;
  const interval = pane.interval;
  const query: ChartQuery = {
    market: instrument.market,
    symbol: instrument.symbol,
    interval,
    limit: LIMIT,
    patternMinScore,
  };
  const seq = ++pane.seq;
  pane.loading = true;
  pane.loadingMore = false;
  pane.historyExhausted = false;
  pane.updateLoadMore();
  if (pane.data !== null && pane.data.interval !== interval) {
    pane.analysisSeq += 1;
    pane.analysis = null;
    pane.analysisError = null;
  }

  try {
    const [chartResult, analysisResult] = await Promise.allSettled([
      fetchChart(query),
      options.analysis === true ? fetchAnalysis(query) : Promise.resolve(null),
    ]);
    if (seq !== pane.seq || chartMode !== "time") {
      return;
    }

    if (analysisResult.status === "fulfilled" && analysisResult.value !== null) {
      pane.analysisSeq += 1;
      pane.analysis = analysisResult.value;
      pane.analysisError = null;
      if (pane.id === workspace.active.id) {
        renderAnalysis(analysisResult.value);
      }
    } else if (analysisResult.status === "rejected") {
      pane.analysisSeq += 1;
      pane.analysis = null;
      pane.analysisError = errorMessage(analysisResult.reason);
      if (pane.id === workspace.active.id) {
        renderAnalysisError(pane.analysisError);
      }
    }

    if (chartResult.status === "rejected") {
      throw chartResult.reason;
    }
    const data = chartResult.value;
    if (
      data.market !== instrument.market ||
      data.symbol !== instrument.symbol ||
      data.interval !== interval
    ) {
      throw new Error(
        `行情身份不一致：请求 ${instrument.market}:${instrument.symbol} ${interval}，` +
          `返回 ${data.market}:${data.symbol} ${data.interval}`,
      );
    }

    pane.refreshWindow = null;
    applyPaneChart(pane, data, options.rerun === true, query);
  } catch (error) {
    if (seq !== pane.seq) {
      return;
    }
    if (pane.id === workspace.active.id) {
      setStatus("加载失败", true);
      showError(errorMessage(error));
    } else {
      pane.readoutEl.textContent = "加载失败";
    }
  } finally {
    if (seq === pane.seq) {
      pane.loading = false;
      pane.updateLoadMore();
    }
  }
}

/** 面板周期切换：先由工作区更新配置，再决定重载单面板还是整图趋势。 */
function handlePaneIntervalChange(
  pane: ChartPane,
  interval: string,
): boolean {
  if (reviewActive) {
    return false;
  }
  currentInterval = interval;
  if (pane.id === workspace.active.id) {
    intervalSelect.value = interval;
    savePrefs({ ...pane.instrument, interval });
  }
  if (chartMode === "trend") {
    if (pane.id === workspace.active.id) {
      reloadTrend(true);
    }
    return true;
  }
  if (pane.id === workspace.active.id) {
    void loadActivePane();
  } else {
    void loadPane(pane, { analysis: false, rerun: false });
  }
  return true;
}

function syncTopbarFromActive(): void {
  symbolInput.value = displayAlias(workspace.active.instrument);
  intervalSelect.value = workspace.active.interval;
}

/** 只刷新图表与形态清单，不重跑策略；用于调整形态严格度。 */
async function reloadPatterns(): Promise<void> {
  await Promise.all(
    workspace
      .visiblePanes()
      .filter((pane) => pane.data !== null)
      .map((pane) => reloadPanePatterns(pane)),
  );
}

async function reloadPanePatterns(pane: ChartPane): Promise<void> {
  const data = pane.data;
  if (data === null) {
    return;
  }
  const seq = pane.seq;
  const query: ChartQuery = {
    market: data.market,
    symbol: data.symbol,
    interval: data.interval,
    limit: LIMIT,
    start: data.bars[0]?.time,
    patternMinScore,
  };
  try {
    const next = await fetchChart(query);
    if (pane.seq !== seq || pane.data !== data) {
      return;
    }
    applyPaneChart(pane, next, false, query);
  } catch (error) {
    showToast(errorMessage(error));
  }
}

/** 左下角「加载更多」：每次向前扩一页 1000 根，保留当前视野。 */
async function loadMoreHistory(pane: ChartPane): Promise<void> {
  const data = pane.data;
  const first = data?.bars[0];
  if (
    data === null ||
    first === undefined ||
    pane.loading ||
    pane.loadingMore ||
    pane.historyExhausted ||
    chartMode !== "time"
  ) {
    return;
  }

  const start = earlierHistoryStart(
    first.time,
    intervalSeconds(data.interval),
  );
  const query: ChartQuery = {
    market: data.market,
    symbol: data.symbol,
    interval: data.interval,
    limit: LIMIT,
    start,
    patternMinScore,
  };
  const seq = pane.seq;
  pane.loadingMore = true;
  pane.updateLoadMore();

  try {
    const next = await fetchChart(query);
    if (pane.seq !== seq || pane.data !== data || chartMode !== "time") {
      return;
    }
    if (
      next.market !== data.market ||
      next.symbol !== data.symbol ||
      next.interval !== data.interval
    ) {
      throw new Error(
        `行情身份不一致：请求 ${data.market}:${data.symbol} ${data.interval}，` +
          `返回 ${next.market}:${next.symbol} ${next.interval}`,
      );
    }
    if (!historyExtends(first.time, next.bars[0]?.time)) {
      pane.historyExhausted = true;
      showToast("已到该周期可提供的最早历史");
      return;
    }
    pane.refreshWindow = null;
    applyPaneChart(pane, next, false, query);
  } catch (error) {
    if (pane.seq === seq) {
      showToast(`加载更多失败：${errorMessage(error)}`);
    }
  } finally {
    if (pane.seq === seq) {
      pane.loadingMore = false;
      pane.updateLoadMore();
    }
  }
}

/** 自动刷新只在图表就绪、且没有进行中的交互时执行，避免打断绘图/框选或与手动加载打架。 */
function canAutoRefresh(): boolean {
  const hasData =
    chartMode === "trend" ? currentTrendData !== null : currentData !== null;
  return (
    autoRefreshEnabled &&
    hasData &&
    !loading &&
    !autoRefreshRunning &&
    !reviewActive &&
    !document.hidden &&
    !workspace.visiblePanes().some((pane) => pane.loading) &&
    !rangeSelection.isActive &&
    !drawingController.isDrawingMode() &&
    !replayPanel.active
  );
}

function scheduleAutoRefresh(): void {
  if (autoRefreshTimer !== null) {
    window.clearTimeout(autoRefreshTimer);
    autoRefreshTimer = null;
  }
  if (!autoRefreshEnabled) {
    return;
  }
  autoRefreshTimer = window.setTimeout(() => {
    autoRefreshTimer = null;
    void runAutoRefresh();
  }, AUTO_REFRESH_INTERVAL_MS);
}

async function runAutoRefresh(): Promise<void> {
  try {
    if (!canAutoRefresh()) {
      return;
    }
    autoRefreshRunning = true;
    try {
      if (chartMode === "trend") {
        await refreshTrend();
      } else {
        await Promise.all(workspace.visiblePanes().map(refreshPane));
      }
    } finally {
      autoRefreshRunning = false;
    }
  } finally {
    scheduleAutoRefresh();
  }
}

/**
 * 把当前窗口向右延伸到最新并原地重绘：首次以首根 K 线为起点，之后复用同一个起点，
 * 避免后端对齐余量让窗口逐轮变长。
 * 不重跑策略回测，也不刷新分析面板：自动刷新只负责 K 线本身。
 */
async function refreshTrend(): Promise<void> {
  const data = currentTrendData;
  if (data === null) {
    return;
  }
  const instrument: Instrument = { market: data.market, symbol: data.symbol };
  const next = await fetchTrendBars(trendQueryFor(instrument, data.interval));
  if (currentTrendData !== data || chartMode !== "trend") {
    return;
  }
  if (
    next.market !== data.market ||
    next.symbol !== data.symbol ||
    next.interval !== data.interval
  ) {
    return;
  }
  currentTrendData = next;
  syncTrendHeader(next);
  renderTrend(next, false);
}

async function refreshChart(): Promise<void> {
  if (chartMode === "trend") {
    autoRefreshRunning = true;
    try {
      await refreshTrend();
    } finally {
      autoRefreshRunning = false;
    }
    return;
  }
  autoRefreshRunning = true;
  try {
    await refreshPane(workspace.active);
  } finally {
    autoRefreshRunning = false;
  }
}

async function refreshPane(pane: ChartPane): Promise<void> {
  const data = pane.data;
  if (data === null) {
    return;
  }
  const seq = pane.seq;
  const start =
    pane.refreshWindow !== null && pane.refreshWindow.data === data
      ? pane.refreshWindow.start
      : data.bars[0]?.time;
  if (start === undefined) {
    return;
  }
  try {
    const query: ChartQuery = {
      market: data.market,
      symbol: data.symbol,
      interval: data.interval,
      limit: LIMIT,
      start,
      patternMinScore,
    };
    const next = await fetchChart(query);
    // 请求期间手动加载/切换标的/切换周期/收缩布局都会替换面板，此时丢弃这次结果。
    if (pane.seq !== seq || pane.data !== data) {
      return;
    }
    if (chartMode !== "time") {
      return;
    }
    if (
      next.market !== data.market ||
      next.symbol !== data.symbol ||
      next.interval !== data.interval
    ) {
      return;
    }
    applyPaneChart(pane, next, false, query);
    pane.refreshWindow = { start, data: next };
  } catch {
    // 后台轮询失败保持静默：下一轮继续重试，不打断正在看图的用户
  }
}

function setAutoRefresh(enabled: boolean): void {
  autoRefreshEnabled = enabled;
  autoRefreshToggle.checked = enabled;
  autoRefreshLabel.classList.toggle("on", enabled);
  saveAutoRefresh(enabled);
  scheduleAutoRefresh();
}

/** 渲染单个面板与依赖它的指标；只有活动面板才刷新侧栏、策略与状态栏。 */
function applyPaneChart(
  pane: ChartPane,
  data: ChartResponse,
  rerun: boolean,
  query: ChartQuery,
): void {
  const nextScopeKey = chartScopeKey(query);
  if (
    pane.query === null ||
    chartScopeKey(pane.query) !== nextScopeKey
  ) {
    pane.studyAbort?.abort();
    pane.studyAbort = null;
    pane.studyWorkspace = createStudyWorkspace();
  }
  pane.query = query;
  if (
    currentTrendData !== null &&
    (currentTrendData.market !== data.market ||
      currentTrendData.symbol !== data.symbol ||
      currentTrendData.interval !== data.interval)
  ) {
    currentTrendData = null;
  }
  const sameScope =
    pane.data !== null &&
    pane.data.market === data.market &&
    pane.data.symbol === data.symbol &&
    pane.data.interval === data.interval;

  pane.view.render(data);
  pane.data = data;
  pane.instrument = { market: data.market, symbol: data.symbol };
  pane.interval = data.interval;
  pane.updateHeader();
  pane.updateLoadMore();
  if (pane.id === workspace.active.id) {
    activePane = pane;
    view = pane.view;
    currentData = data;
    currentInstrument = pane.instrument;
    currentInterval = data.interval;
    syncTopbarFromActive();
  }
  applyIndicatorsToPane(pane);
  void syncPaneStudies(pane, data, query);

  if (pane.id !== workspace.active.id) {
    renderDrawingsOnPane(pane);
    return;
  }

  savePrefs({ ...pane.instrument, interval: data.interval });
  drawingController.setEnabled(chartMode === "time");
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
  updateWatchlistActive();
  syncTimeHeader(data);
  renderPatterns(data.patterns, sameScope);
  renderTrendSpeed(data.trend_speed);
  if (reviewActive) {
    results.hide();
    renderLegend();
  } else {
    updateWorkspace();
  }
  if (rerun) {
    rerunStrategies();
  }
}

/** 活动面板切换：同步全局别名、重挂绘图控制器并刷新侧栏。 */
function activatePane(pane: ChartPane): void {
  activePane = pane;
  view = pane.view;
  currentData = pane.data;
  currentInterval = pane.interval;
  currentInstrument = pane.instrument;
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
  view.setInteractionEnabled(chartMode === "time");
  rangeToolButton.disabled = currentData === null;
  tradingPanel.instrumentChanged();
  updateWatchlistActive();

  for (const other of workspace.visiblePanes()) {
    if (other.id !== pane.id) {
      other.view.setStrategyOverlays([]);
      other.view.setTradingOverlay(null);
      other.view.setReviewOverlay(null);
    }
  }

  if (pane.data !== null) {
    syncTimeHeader(pane.data);
    renderPatterns(pane.data.patterns, true);
    renderTrendSpeed(pane.data.trend_speed);
    renderLegend();
    if (reviewActive) {
      results.hide();
    } else {
      updateWorkspace();
    }
    rerunStrategies();
  } else {
    setStatus("加载中…");
    renderPatterns([], false);
    renderTrendSpeed(null);
    renderLegend();
    results.hide();
  }
  void ensurePaneAnalysis(pane);
  requestAnimationFrame(() => pane.view.refreshLayout());
}

/** 活动面板缺少分析时补拉；非活动面板不阻塞加载。 */
async function ensurePaneAnalysis(pane: ChartPane): Promise<void> {
  if (pane.data === null) {
    return;
  }
  if (pane.analysis !== null) {
    if (pane.id === workspace.active.id) {
      renderAnalysis(pane.analysis);
    }
    return;
  }
  if (pane.analysisError !== null) {
    if (pane.id === workspace.active.id) {
      renderAnalysisError(pane.analysisError);
    }
    return;
  }
  const seq = ++pane.analysisSeq;
  const query: ChartQuery = {
    market: pane.data.market,
    symbol: pane.data.symbol,
    interval: pane.data.interval,
    limit: LIMIT,
    patternMinScore,
  };
  try {
    const analysis = await fetchAnalysis(query);
    if (seq !== pane.analysisSeq) {
      return;
    }
    pane.analysis = analysis;
    pane.analysisError = null;
    if (pane.id === workspace.active.id) {
      renderAnalysis(analysis);
    }
  } catch (error) {
    if (seq !== pane.analysisSeq) {
      return;
    }
    pane.analysis = null;
    pane.analysisError = errorMessage(error);
    if (pane.id === workspace.active.id) {
      renderAnalysisError(pane.analysisError);
    }
  }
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

function rerunStrategies(): void {
  for (const strategy of activeStrategies) {
    if (strategy.segment === "holdout") {
      strategy.seq += 1;
      strategy.running = false;
      strategy.error = "Holdout 不自动重跑，请在设置中手动运行";
      strategy.run = null;
      updateWorkspace();
      continue;
    }
    void runStrategy(strategy);
  }
}

async function runStrategy(strategy: ActiveStrategy): Promise<void> {
  const data = currentData;
  if (data === null) {
    return;
  }
  if (!strategy.row.intervals.includes(data.interval)) {
    strategy.running = false;
    strategy.error = `${strategy.row.name} 不支持 ${data.interval}`;
    strategy.run = null;
    updateWorkspace();
    return;
  }

  const seq = ++strategy.seq;
  strategy.running = true;
  strategy.error = null;
  strategy.run = null;
  updateWorkspace();

  const body: BacktestRequest = {
    strategy_id: strategy.row.id,
    market: data.market,
    symbol: data.symbol,
    interval: data.interval,
    params: strategy.params,
    bars: strategy.bars,
    segment: strategy.segment,
    marker_start: data.bars[0]?.time ?? null,
    marker_end: data.bars.at(-1)?.time ?? null,
    acknowledge_holdout: strategy.segment === "holdout",
    fee: strategy.feePercent / 100,
    slippage: strategy.slippagePercent / 100,
  };

  try {
    const run = await runBacktest(body);
    if (seq !== strategy.seq) {
      return;
    }
    strategy.run = run;
    if (run.ledger.recorded) {
      void refreshTrials();
    }
  } catch (error) {
    if (seq !== strategy.seq) {
      return;
    }
    strategy.error = errorMessage(error);
    strategy.run = null;
  } finally {
    if (seq === strategy.seq) {
      strategy.running = false;
      updateWorkspace();
    }
  }
}

function addStrategy(row: StrategyRow): void {
  if (reviewActive) {
    showToast("复盘模式暂不支持策略回测，请退出后运行");
    return;
  }
  if (activeStrategies.some((item) => item.row.id === row.id)) {
    return;
  }
  if (currentData === null) {
    showToast("图表尚未加载完成，请稍后再添加策略");
    return;
  }
  if (!row.intervals.includes(currentData.interval)) {
    showToast(`${row.name} 不支持 ${currentData.interval} 周期`);
    return;
  }
  const used = new Set(activeStrategies.map((item) => item.color));
  const color =
    STRATEGY_COLORS.find((candidate) => !used.has(candidate)) ??
    STRATEGY_COLORS[activeStrategies.length % STRATEGY_COLORS.length] ??
    "#38bdf8";
  const strategy: ActiveStrategy = {
    row,
    color,
    params: Object.fromEntries(
      row.params.map((param) => [param.name, param.default]),
    ),
    bars: DEFAULT_STRATEGY_BARS,
    segment: "full",
    feePercent: DEFAULT_FEE_PERCENT,
    slippagePercent: DEFAULT_SLIPPAGE_PERCENT,
    visible: true,
    running: false,
    error: null,
    run: null,
    seq: 0,
  };
  activeStrategies.push(strategy);
  selectedStrategyId = row.id;
  updateWorkspace();
  void runStrategy(strategy);
}

function removeStrategy(id: string): void {
  const index = activeStrategies.findIndex((item) => item.row.id === id);
  if (index < 0) {
    return;
  }
  const removed = activeStrategies[index];
  if (removed !== undefined) {
    removed.seq += 1;
  }
  activeStrategies.splice(index, 1);
  if (selectedStrategyId === id) {
    selectedStrategyId = activeStrategies[0]?.row.id ?? null;
  }
  updateWorkspace();
}

function addIndicator(def: IndicatorDef): void {
  const instance = createIndicatorInstance(def, indicatorInstances);
  if (instance === null) {
    return;
  }
  indicatorInstances.push(instance);
  persistIndicators();
  applyIndicatorsEverywhere();
  renderLegend();
  syncStudiesEverywhere();
}

function removeIndicator(instanceId: string): void {
  const index = indicatorInstances.findIndex(
    (item) => item.instanceId === instanceId,
  );
  if (index < 0) {
    return;
  }
  indicatorInstances.splice(index, 1);
  persistIndicators();
  applyIndicatorsEverywhere();
  renderLegend();
  syncStudiesEverywhere();
}

function toggleIndicator(instanceId: string): void {
  const instance = indicatorInstances.find(
    (item) => item.instanceId === instanceId,
  );
  if (instance === undefined) {
    return;
  }
  instance.visible = !instance.visible;
  persistIndicators();
  applyIndicatorsEverywhere();
  renderLegend();
}

function applyIndicatorsEverywhere(): void {
  for (const pane of workspace.visiblePanes()) {
    applyIndicatorsToPane(pane);
  }
}

function applyIndicatorsToPane(pane: ChartPane): void {
  const data = pane.data;
  if (data === null) {
    pane.view.syncOverlays("ind:", []);
    pane.view.syncMarkerContributions("ind:", []);
    pane.view.setSmcVisible(false);
    pane.view.setSessionVisible(false, true);
    pane.view.setStructureHealth([], false);
    pane.view.setVolume(false, [], null);
    return;
  }
  const plan = buildIndicatorRenderPlan(
    indicatorInstances,
    pane.studyWorkspace.datasets,
    data.bars,
  );
  pane.view.syncOverlays("ind:", plan.overlays);
  pane.view.syncMarkerContributions("ind:", plan.markers);
  pane.view.setSmcVisible(plan.smcVisible);
  pane.view.setSessionVisible(plan.session.visible, plan.session.showAsiaRange);
  pane.view.setStructureHealth(
    plan.structureHealth.points,
    plan.structureHealth.visible,
  );
  pane.view.setVolume(
    plan.volume.visible,
    plan.volume.bars,
    plan.volume.instanceId,
  );
}

function syncStudiesEverywhere(): void {
  for (const pane of workspace.visiblePanes()) {
    void syncPaneStudies(pane, pane.data, pane.query);
  }
}

/** 批量拉取单个面板当前窗口的指标 study；显示参数变化不会走到这里。 */
async function syncPaneStudies(
  pane: ChartPane,
  data: ChartResponse | null,
  query: ChartQuery | null,
): Promise<void> {
  if (data === null || query === null) {
    pane.studyAbort?.abort();
    pane.studyAbort = null;
    pane.studyWorkspace = createStudyWorkspace();
    applyIndicatorsToPane(pane);
    if (pane.id === workspace.active.id) {
      renderLegend();
    }
    return;
  }

  const specs = collectStudySpecs(indicatorInstances);
  if (specs.length === 0) {
    pane.studyAbort?.abort();
    pane.studyAbort = null;
    pane.studyWorkspace = createStudyWorkspace();
    applyIndicatorsToPane(pane);
    if (pane.id === workspace.active.id) {
      renderLegend();
    }
    return;
  }

  const request = buildStudiesRequest(query, indicatorInstances);
  if (request === null) {
    return;
  }
  const scopeKey = chartScopeKey(query);
  const frameKey = chartFrameKey(data);
  if (
    pane.studyWorkspace.scopeKey !== null &&
    pane.studyWorkspace.scopeKey !== scopeKey
  ) {
    pane.studyAbort?.abort();
    pane.studyAbort = null;
    pane.studyWorkspace = createStudyWorkspace();
  }

  const complete =
    pane.studyWorkspace.scopeKey === scopeKey &&
    pane.studyWorkspace.frameKey === frameKey &&
    pane.studyWorkspace.error === null &&
    specs.every((spec) =>
      pane.studyWorkspace.datasets.has(
        studyKey(spec.kind, spec.period, spec.atrMultiple),
      ),
    );
  if (complete) {
    return;
  }

  pane.studyAbort?.abort();
  const controller = new AbortController();
  pane.studyAbort = controller;
  const seq = pane.studyWorkspace.seq + 1;
  pane.studyWorkspace = {
    ...pane.studyWorkspace,
    scopeKey,
    frameKey,
    loading: true,
    error: null,
    seq,
  };
  if (pane.id === workspace.active.id) {
    renderLegend();
  }

  try {
    const response = await fetchStudies(request, controller.signal);
    if (seq !== pane.studyWorkspace.seq || pane.data !== data) {
      return;
    }
    if (
      !studiesIdentityMatches(response, data) ||
      !studiesWindowMatches(response.window, data.bars)
    ) {
      throw new Error("指标窗口与行情窗口不一致，请重新加载");
    }
    pane.studyWorkspace = {
      scopeKey,
      frameKey,
      datasets: indexStudyDatasets(response.datasets),
      loading: false,
      error: null,
      seq,
    };
    applyIndicatorsToPane(pane);
    if (pane.id === workspace.active.id) {
      renderLegend();
    }
  } catch (error) {
    if (controller.signal.aborted || seq !== pane.studyWorkspace.seq) {
      return;
    }
    pane.studyWorkspace = {
      ...pane.studyWorkspace,
      loading: false,
      error: errorMessage(error),
    };
    applyIndicatorsToPane(pane);
    if (pane.id === workspace.active.id) {
      renderLegend();
      if (!autoRefreshRunning) {
        showToast(`指标计算失败：${errorMessage(error)}`);
      }
    }
  }
}

function renderLegend(): void {
  const rows: HTMLElement[] = [];
  indicatorValueHosts.clear();
  const active = activePane;

  for (const instance of indicatorInstances) {
    const name = instanceDisplayName(
      instance.def,
      indicatorInstances,
      instance.instanceId,
    );
    const study = instance.def.source === "study";
    const status =
      study && active.studyWorkspace.loading
        ? " · 计算中"
        : study && active.studyWorkspace.error !== null
          ? " · 计算失败"
          : "";
    const { row, valueHost } = legendRow({
      key: `indicator:${instance.instanceId}`,
      color: instance.def.color,
      name,
      meta: indicatorParamSummary(instance.def, instance.params) + status,
      visible: instance.visible,
      active: false,
      warning: study && active.studyWorkspace.error !== null,
      onMain: () => openIndicatorSettings(instance),
      onToggle: () => toggleIndicator(instance.instanceId),
      onSettings: () => openIndicatorSettings(instance),
      onRemove: () => removeIndicator(instance.instanceId),
    });
    indicatorValueHosts.set(instance.instanceId, valueHost);
    rows.push(row);
  }

  for (const strategy of activeStrategies) {
    if (reviewActive) {
      continue;
    }
    const meta = strategy.running
      ? "运行中…"
      : strategy.error !== null
        ? "回测失败"
        : strategy.run !== null
          ? `${formatPercent(strategy.run.metrics.total_net)} · ${strategy.run.metrics.n} 笔`
          : "等待运行";
    const { row } = legendRow({
      key: `strategy:${strategy.row.id}`,
      color: strategy.color,
      name: strategy.row.name,
      meta,
      visible: strategy.visible,
      active: strategy.row.id === selectedStrategyId,
      warning: strategy.error !== null,
      onMain: () => {
        selectedStrategyId = strategy.row.id;
        updateWorkspace();
      },
      onToggle: () => {
        strategy.visible = !strategy.visible;
        updateWorkspace();
      },
      onSettings: () => openStrategySettings(strategy),
      onRemove: () => removeStrategy(strategy.row.id),
    });
    rows.push(row);
  }

  if (rows.length === 0) {
    const empty = document.createElement("div");
    empty.className = "legend-empty";
    empty.textContent = "从右上角添加指标或策略";
    active.legendEl.replaceChildren(empty);
    active.view.refreshReadouts();
  } else {
    active.legendEl.replaceChildren(...rows);
    active.view.refreshReadouts();
  }

  for (const pane of workspace.visiblePanes()) {
    if (pane.id !== active.id) {
      pane.legendEl.replaceChildren();
    }
  }
}

/** 把 ChartView 推送的实时读数写回各指标实例对应的图例行。 */
function applyIndicatorReadouts(
  values: ReadonlyMap<string, readonly IndicatorReadoutValue[]>,
): void {
  for (const [instanceId, host] of indicatorValueHosts) {
    const entries = values.get(instanceId) ?? [];
    if (entries.length === 0) {
      host.textContent = "";
      host.hidden = true;
      continue;
    }
    host.textContent = entries
      .map((entry) =>
        entry.label === "" ? entry.text : `${entry.label} ${entry.text}`,
      )
      .join(" · ");
    host.hidden = false;
  }
}

function legendRow(config: {
  key: string;
  color: string;
  name: string;
  meta: string;
  visible: boolean;
  active: boolean;
  warning?: boolean;
  onMain: () => void;
  onToggle: () => void;
  onSettings: () => void;
  onRemove: () => void;
}): { row: HTMLElement; valueHost: HTMLElement } {
  const row = document.createElement("div");
  row.className = "legend-row";
  if (!config.visible) {
    row.classList.add("is-hidden");
  }
  if (config.active) {
    row.classList.add("is-active");
  }
  if (config.warning === true) {
    row.classList.add("has-warning");
  }

  const main = document.createElement("button");
  main.type = "button";
  main.className = "legend-main";
  const dot = document.createElement("span");
  dot.className = "legend-dot";
  dot.style.background = config.color;
  dot.style.color = config.color;
  const name = document.createElement("span");
  name.className = "legend-name";
  name.textContent = config.name;
  const meta = document.createElement("span");
  meta.className = "legend-meta";
  meta.textContent = config.meta;
  const valueHost = document.createElement("span");
  valueHost.className = "legend-value";
  valueHost.hidden = true;
  main.append(dot, name, meta, valueHost);
  main.addEventListener("click", config.onMain);

  const actions = document.createElement("div");
  actions.className = "legend-actions";
  actions.append(
    iconButton(config.visible ? "eye" : "eyeOff", config.visible ? "隐藏" : "显示", config.onToggle),
    iconButton("gear", "设置", config.onSettings),
    iconButton("trash", "移除", config.onRemove),
  );

  row.append(main, actions);
  return { row, valueHost };
}

function iconButton(
  icon: IconName,
  title: string,
  onClick: () => void,
): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "legend-icon";
  button.title = title;
  button.setAttribute("aria-label", title);
  button.innerHTML = ICONS[icon];
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    onClick();
  });
  return button;
}

function openIndicatorSettings(instance: IndicatorInstance): void {
  settings.open({
    kind: "indicator",
    title: instanceDisplayName(
      instance.def,
      indicatorInstances,
      instance.instanceId,
    ),
    description: instance.def.description,
    params: instance.def.params,
    values: instance.params,
    onSubmit: (values) => {
      instance.params = sanitizeIndicatorParams(instance.def, values);
      persistIndicators();
      applyIndicatorsEverywhere();
      renderLegend();
      syncStudiesEverywhere();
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
    },
    defaultExtra: {
      bars: DEFAULT_STRATEGY_BARS,
      segment: "full",
      feePercent: DEFAULT_FEE_PERCENT,
      slippagePercent: DEFAULT_SLIPPAGE_PERCENT,
    },
    onSubmit: (values, extra) => {
      const segment = extra.segment ?? "full";
      if (
        segment === "holdout" &&
        !window.confirm("Holdout 只能消费一次，确认继续？")
      ) {
        return;
      }
      strategy.params = values;
      strategy.bars = extra.bars ?? DEFAULT_STRATEGY_BARS;
      strategy.segment = segment;
      strategy.feePercent = extra.feePercent ?? DEFAULT_FEE_PERCENT;
      strategy.slippagePercent =
        extra.slippagePercent ?? DEFAULT_SLIPPAGE_PERCENT;
      persistStrategies();
      void runStrategy(strategy);
    },
  });
}

function resultTab(strategy: ActiveStrategy): StrategyResultTab {
  return {
    id: strategy.row.id,
    name: strategy.row.name,
    color: strategy.color,
    running: strategy.running,
    error: strategy.error,
    run: strategy.run,
  };
}

function updateWorkspace(): void {
  if (reviewActive) {
    results.hide();
    return;
  }
  persistStrategies();
  renderLegend();
  const overlays: StrategyOverlay[] = activeStrategies.map((strategy) => ({
    key: strategy.row.id,
    color: strategy.color,
    trades: strategy.run?.trades ?? [],
    openPositions: strategy.run?.open_positions ?? [],
    visible: strategy.visible,
  }));
  for (const pane of workspace.visiblePanes()) {
    pane.view.setStrategyOverlays(
      pane.id === workspace.active.id ? overlays : [],
    );
  }

  const tabs = activeStrategies.map(resultTab);
  results.setTabs(tabs, selectedStrategyId);
  const selected =
    activeStrategies.find((item) => item.row.id === selectedStrategyId) ?? null;
  if (selected === null) {
    results.hide();
    return;
  }
  const tab = resultTab(selected);
  if (selected.running) {
    results.showRunning(tab);
  } else if (selected.error !== null) {
    results.showError(tab, selected.error);
  } else if (selected.run !== null) {
    results.show(tab, selected.run);
  } else {
    results.hide();
  }
}

async function focusTrade(trade: BacktestTrade): Promise<void> {
  const selected = activeStrategies.find(
    (item) => item.row.id === selectedStrategyId,
  );
  if (selected === undefined) {
    return;
  }
  if (!selected.visible) {
    selected.visible = true;
    updateWorkspace();
  }

  const first = view.firstBarTime();
  const last = view.lastBarTime();
  const target = trade.entry_time;
  if (first === null || last === null || target >= first) {
    view.focusTrade(trade);
    return;
  }

  const instrument = currentInstrument;
  if (instrument === null) {
    return;
  }
  const interval = currentInterval;
  const start = target - CONTEXT_BARS * intervalSeconds(interval);
  const seq = ++focusSeq;
  try {
    const query: ChartQuery = {
      market: instrument.market,
      symbol: instrument.symbol,
      interval,
      limit: LIMIT,
      start,
    };
    const data = await fetchChart(query);
    if (
      seq !== focusSeq ||
      data.market !== instrument.market ||
      data.symbol !== instrument.symbol ||
      data.interval !== interval
    ) {
      return;
    }
    applyPaneChart(workspace.active, data, false, query);
    if (view.hasBarTime(trade.entry_time)) {
      view.focusTrade(trade);
    } else {
      showError(
        `已加载 ${data.bars.length} 根 K 线仍无法覆盖该笔交易，可能超出交易所可提供的历史`,
      );
    }
  } catch (error) {
    if (seq !== focusSeq) {
      return;
    }
    showError(errorMessage(error));
  }
}

async function initStrategies(): Promise<void> {
  try {
    const payload = await fetchStrategies();
    strategies = payload.strategies;
    addMenu.setStrategies(strategies);
    restoreActiveStrategies();
  } catch (error) {
    addMenu.setStrategyError(errorMessage(error));
  }
}

async function refreshTrials(): Promise<void> {
  try {
    const payload = await fetchTrials();
    trialRecords = payload.records;
    trialsError = null;
  } catch (error) {
    trialsError = errorMessage(error);
  }
  results.setTrials(trialRecords, trialsError);
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (reviewActive) {
    return;
  }
  void load();
});

for (const interval of INTERVALS) {
  const option = document.createElement("option");
  option.value = interval;
  option.textContent = interval;
  intervalSelect.append(option);
}

intervalSelect.addEventListener("change", () => {
  if (reviewActive) {
    intervalSelect.value = workspace.active.interval;
    return;
  }
  const interval = intervalSelect.value;
  if (interval === workspace.active.interval) {
    return;
  }
  workspace.setPaneInterval(workspace.active.id, interval, true);
});

function setLayoutMenuOpen(open: boolean): void {
  layoutMenu.hidden = !open;
  layoutToggle.classList.toggle("active", open);
  layoutToggle.setAttribute("aria-expanded", String(open));
}

function updateLayoutUi(): void {
  for (const button of layoutButtons) {
    button.classList.toggle(
      "active",
      button.dataset["layout"] === workspace.currentLayout,
    );
  }
  const sync = workspace.syncState;
  syncCrosshairToggle.checked = sync.crosshair;
  syncTimeToggle.checked = sync.timeRange;
}

layoutToggle.addEventListener("click", () => {
  setLayoutMenuOpen(layoutMenu.hasAttribute("hidden"));
});

for (const button of layoutButtons) {
  button.addEventListener("click", () => {
    if (reviewActive) {
      setLayoutMenuOpen(false);
      return;
    }
    const layout = button.dataset["layout"];
    if (layout !== undefined && isLayoutId(layout)) {
      workspace.setLayout(layout);
      updateLayoutUi();
    }
    setLayoutMenuOpen(false);
  });
}

syncCrosshairToggle.addEventListener("change", () => {
  workspace.setSync({ crosshair: syncCrosshairToggle.checked });
});

syncTimeToggle.addEventListener("change", () => {
  workspace.setSync({ timeRange: syncTimeToggle.checked });
});

document.addEventListener("pointerdown", (event) => {
  if (layoutMenu.hidden) {
    return;
  }
  const target = event.target;
  if (
    target instanceof Node &&
    (layoutMenu.contains(target) || layoutToggle.contains(target))
  ) {
    return;
  }
  setLayoutMenuOpen(false);
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !layoutMenu.hidden) {
    setLayoutMenuOpen(false);
  }
});

for (const button of viewSwitch.querySelectorAll<HTMLButtonElement>("button")) {
  button.addEventListener("click", () => {
    const mode = button.dataset["view"];
    if (mode === "time" || mode === "trend") {
      switchChartMode(mode);
    }
  });
}

for (const input of [trendPeriodInput, trendMultipleInput]) {
  input.addEventListener("change", updateTrendParams);
}
trendIncompleteToggle.addEventListener("change", updateTrendParams);

rangeToolButton.addEventListener("click", () => {
  if (currentData === null) {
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
    pickerRoot.contains(target) ||
    addIndicatorButton.contains(target) ||
    addStrategyButton.contains(target)
  ) {
    return;
  }
  addMenu.close();
});

railWatchlist.addEventListener("click", () => toggleSidePanel("watchlist"));
railAnalysis.addEventListener("click", () => toggleSidePanel("analysis"));
railSpeed.addEventListener("click", () => toggleSidePanel("speed"));
railPatterns.addEventListener("click", () => toggleSidePanel("patterns"));
railTrading.addEventListener("click", () => toggleSidePanel("trading"));
railReplay.addEventListener("click", () => toggleSidePanel("replay"));
tradingToggle.addEventListener("click", () => toggleSidePanel("trading"));
watchlistAdd.addEventListener("click", addCurrentToWatchlist);
watchlistRefresh.addEventListener("click", () => {
  void refreshWatchlistQuotes(true);
});
for (const button of document.querySelectorAll<HTMLButtonElement>(".side-close")) {
  button.addEventListener("click", () => setSidePanel("none"));
}
patternSearch.addEventListener("input", () => applyFilter());
patternStrictness.value = String(Math.round(patternMinScore * 100));
patternStrictnessValue.textContent = `${patternStrictness.value}%`;
patternStrictness.addEventListener("input", () => {
  patternStrictnessValue.textContent = `${patternStrictness.value}%`;
});
patternStrictness.addEventListener("change", () => {
  patternMinScore = Number(patternStrictness.value) / 100;
  savePatternMinScore(patternMinScore);
  void reloadPatterns();
});

autoRefreshToggle.addEventListener("change", () => {
  setAutoRefresh(autoRefreshToggle.checked);
});

restorePrefs();
applyTrendInputs();
updateLayoutUi();
activatePane(workspace.active);
setSidePanel("none");
applyModeUi();
setAutoRefresh(loadAutoRefresh());
void initStrategies();
void refreshTrials();
if (!review.openFromHash()) {
  void load();
}
