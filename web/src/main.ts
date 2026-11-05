import "./style.css";

import { fetchAnalysis, fetchChart } from "./api";
import { BacktestPanel } from "./backtestPanel";
import { ChartView } from "./chart";
import {
  createChartViewStateStore,
  loadPrefs,
  savePrefs,
} from "./prefs";
import type {
  AnalysisResponse,
  BacktestTrade,
  ChartResponse,
  GuidanceAction,
  LevelKind,
  LevelSource,
  Market,
  Pattern,
  RangeLocation,
  RangeShape,
  StructureState,
  TrendSide,
  VolBand,
} from "./types";

const LIMIT = 1000;
/** 点击窗口外交易时，向其入场前多加载的上下文根数。 */
const CONTEXT_BARS = 300;

const INTERVAL_SECONDS: Record<string, number> = {
  "1m": 60,
  "5m": 300,
  "15m": 900,
  "1h": 3600,
  "4h": 14400,
  "1d": 86400,
};

function intervalSeconds(interval: string): number {
  return INTERVAL_SECONDS[interval] ?? 3600;
}

const MARKET_LABELS: Record<Market, string> = {
  spot: "现货",
  futures: "合约",
};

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

function requireElement<T extends Element>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (element === null) {
    throw new Error(`页面缺少元素：${selector}`);
  }
  return element;
}

const form = requireElement<HTMLFormElement>("#controls");
const symbolInput = requireElement<HTMLInputElement>("#symbol");
const intervalSelect = requireElement<HTMLSelectElement>("#interval");
const submitButton = requireElement<HTMLButtonElement>("#load");
const chartContainer = requireElement<HTMLDivElement>("#chart");
const legend = requireElement<HTMLDivElement>("#legend");
const jumpLatest = requireElement<HTMLButtonElement>("#jump-latest");
const status = requireElement<HTMLDivElement>("#status");
const errorBox = requireElement<HTMLDivElement>("#error");
const patternSearch = requireElement<HTMLInputElement>("#pattern-search");
const patternList = requireElement<HTMLUListElement>("#pattern-list");
const patternCount = requireElement<HTMLSpanElement>("#pattern-count");
const patternEmpty = requireElement<HTMLParagraphElement>("#pattern-empty");
const side = requireElement<HTMLElement>("#side");
const panelAnalysis = requireElement<HTMLElement>("#panel-analysis");
const panelPatterns = requireElement<HTMLElement>("#panel-patterns");
const panelBacktest = requireElement<HTMLElement>("#panel-backtest");
const railBacktest = requireElement<HTMLButtonElement>("#rail-backtest");
const railAnalysis = requireElement<HTMLButtonElement>("#rail-analysis");
const railPatterns = requireElement<HTMLButtonElement>("#rail-patterns");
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
const strategySelect = requireElement<HTMLSelectElement>("#strategy-select");
const strategyDesc = requireElement<HTMLParagraphElement>("#strategy-desc");
const strategyParams = requireElement<HTMLDivElement>("#strategy-params");
const rangeSelect = requireElement<HTMLSelectElement>("#range-select");
const rangeCustom = requireElement<HTMLDivElement>("#range-custom");
const rangeStart = requireElement<HTMLInputElement>("#range-start");
const rangeEnd = requireElement<HTMLInputElement>("#range-end");
const segmentSelect = requireElement<HTMLSelectElement>("#segment-select");
const backtestLedger = requireElement<HTMLParagraphElement>("#backtest-ledger");
const runBacktestButton = requireElement<HTMLButtonElement>("#run-backtest");
const backtestError = requireElement<HTMLParagraphElement>("#backtest-error");
const backtestResults = requireElement<HTMLElement>("#backtest-results");
const resultsWindow = requireElement<HTMLElement>("#results-window");
const resultsClose = requireElement<HTMLButtonElement>("#results-close");
const resultsTabOverview = requireElement<HTMLButtonElement>("#results-tab-overview");
const resultsTabTrades = requireElement<HTMLButtonElement>("#results-tab-trades");
const resultsOverview = requireElement<HTMLElement>("#results-overview");
const resultsTrades = requireElement<HTMLElement>("#results-trades");
const resultsExpand = requireElement<HTMLButtonElement>("#results-expand");
const backtestMetrics = requireElement<HTMLDListElement>("#backtest-metrics");
const backtestBreakdown = requireElement<HTMLDListElement>("#backtest-breakdown");
const backtestDirections = requireElement<HTMLDListElement>("#backtest-directions");
const backtestEquity = requireElement<HTMLDivElement>("#backtest-equity");
const backtestTrades = requireElement<HTMLTableSectionElement>("#backtest-trades");
const backtestTradesEmpty = requireElement<HTMLElement>("#backtest-trades-empty");
const backtestNote = requireElement<HTMLParagraphElement>("#backtest-note");

const view = new ChartView({
  container: chartContainer,
  legend,
  jumpLatest,
  viewStore: createChartViewStateStore(),
});

const backtestPanel = new BacktestPanel({
  strategySelect,
  strategyDesc,
  paramHost: strategyParams,
  rangeSelect,
  rangeCustom,
  rangeStart,
  rangeEnd,
  segmentSelect,
  ledgerLine: backtestLedger,
  runButton: runBacktestButton,
  errorBox: backtestError,
  results: backtestResults,
  resultsWindow,
  resultsClose,
  tabOverview: resultsTabOverview,
  tabTrades: resultsTabTrades,
  overviewPane: resultsOverview,
  tradesPane: resultsTrades,
  expandButton: resultsExpand,
  metricsHost: backtestMetrics,
  breakdownHost: backtestBreakdown,
  directionsHost: backtestDirections,
  equityHost: backtestEquity,
  tradesHost: backtestTrades,
  tradesEmpty: backtestTradesEmpty,
  note: backtestNote,
  onRun: (run) => {
    view.showStrategyTrades(run.trades);
  },
  onClear: () => {
    view.clearStrategyTrades();
  },
  onSelectTrade: (trade) => {
    void focusTrade(trade);
  },
});

let patterns: Pattern[] = [];
let activeId: string | null = null;
/** 当前图表已加载的标的与周期；补齐历史请求以此为准，避免拿到改了输入但未加载的值。 */
let currentSymbol = "";
let currentInterval = "";
/** 连续点击交易或重新加载图表时，丢弃过期的补齐结果。 */
let focusSeq = 0;

/** 恢复上次选择的交易对与周期；周期不在下拉选项内时保持默认。 */
function restorePrefs(): void {
  const prefs = loadPrefs();
  if (prefs === null) {
    return;
  }
  symbolInput.value = prefs.symbol;
  const intervals = Array.from(
    intervalSelect.options,
    (option) => option.value,
  );
  if (intervals.includes(prefs.interval)) {
    intervalSelect.value = prefs.interval;
  }
}

function setLoading(loading: boolean): void {
  submitButton.disabled = loading;
  submitButton.textContent = loading ? "加载中…" : "加载";
}

function showError(message: string): void {
  errorBox.textContent = message;
  errorBox.hidden = false;
}

function formatRange(seconds: number): string {
  const iso = new Date(seconds * 1000).toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)}`;
}

function createPatternItem(pattern: Pattern): HTMLLIElement {
  const item = document.createElement("li");

  const button = document.createElement("button");
  button.type = "button";
  button.className = "pattern-item";
  button.dataset.id = pattern.id;
  if (pattern.id === activeId) {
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
    activeId = pattern.id;
    for (const element of patternList.querySelectorAll<HTMLButtonElement>(
      ".pattern-item",
    )) {
      element.classList.toggle("active", element.dataset.id === activeId);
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
    activeId !== null &&
    filtered.every((pattern) => pattern.id !== activeId)
  ) {
    activeId = null;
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

function renderPatterns(next: Pattern[]): void {
  patterns = next;
  activeId = null;
  applyFilter();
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
  return seconds === null ? "as_of —" : `as_of ${formatRange(seconds)} UTC`;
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
    meta.textContent =
      `${SOURCE_LABELS[level.source]} · ${formatAtr(level.distance_atr)}`;
    item.append(title, meta);
    analysisLevels.append(item);
  }
}

function renderReasons(
  reasons: AnalysisResponse["guidance"]["reasons"],
): void {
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

type SidePanel = "analysis" | "patterns" | "backtest" | "none";

let sidePanel: SidePanel = "analysis";

/** 右侧图标栏：同一时刻只开一个面板，再次点击当前图标即收起。 */
function setSidePanel(next: SidePanel): void {
  sidePanel = next;
  panelAnalysis.hidden = next !== "analysis";
  panelPatterns.hidden = next !== "patterns";
  panelBacktest.hidden = next !== "backtest";
  side.hidden = next === "none";
  railAnalysis.classList.toggle("active", next === "analysis");
  railPatterns.classList.toggle("active", next === "patterns");
  railBacktest.classList.toggle("active", next === "backtest");
  railAnalysis.setAttribute("aria-expanded", String(next === "analysis"));
  railPatterns.setAttribute("aria-expanded", String(next === "patterns"));
  railBacktest.setAttribute("aria-expanded", String(next === "backtest"));
  if (next === "backtest") {
    backtestPanel.refresh();
  }
}

function toggleSidePanel(target: Exclude<SidePanel, "none">): void {
  setSidePanel(sidePanel === target ? "none" : target);
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

async function load(): Promise<void> {
  const symbol = symbolInput.value.trim().toUpperCase();
  symbolInput.value = symbol;
  if (!/^[A-Z0-9]{5,20}$/.test(symbol)) {
    showError("交易对只能包含字母和数字，长度 5-20，例如 BTCUSDT");
    return;
  }

  savePrefs({ symbol, interval: intervalSelect.value });
  focusSeq += 1;
  setLoading(true);
  errorBox.hidden = true;
  const query = {
    symbol,
    interval: intervalSelect.value,
    limit: LIMIT,
  };
  try {
    const [chartResult, analysisResult] = await Promise.allSettled([
      fetchChart(query),
      fetchAnalysis(query),
    ]);

    if (analysisResult.status === "fulfilled") {
      renderAnalysis(analysisResult.value);
    } else {
      renderAnalysisError(errorMessage(analysisResult.reason));
    }

    if (chartResult.status === "rejected") {
      throw chartResult.reason;
    }

    const data: ChartResponse = chartResult.value;
    applyChart(data);
    backtestPanel.setContext(
      data.symbol,
      data.interval,
      data.bars.map((bar) => bar.time),
    );
  } catch (error) {
    status.textContent = "";
    showError(errorMessage(error));
  } finally {
    setLoading(false);
  }
}

/** 渲染图表数据与依赖它的形态清单、状态行；普通加载与补齐历史共用。 */
function applyChart(data: ChartResponse): void {
  view.render(data);
  currentSymbol = data.symbol;
  currentInterval = data.interval;
  renderPatterns(data.patterns);
  status.textContent =
    `${data.symbol} · ${data.interval} · ${MARKET_LABELS[data.market]} · ` +
    `${data.bars.length} 根 K 线 · ${data.pivots.length} 个折点 · ` +
    `${data.patterns.length} 个形态`;
}

/**
 * 点击交易清单：交易在当前窗口内直接聚焦；在窗口外时先按
 * `[入场前 CONTEXT_BARS 根, 最新]` 补齐历史 K 线，再重放买卖点并聚焦。
 */
async function focusTrade(trade: BacktestTrade): Promise<void> {
  const first = view.firstBarTime();
  const last = view.lastBarTime();
  const target = Math.min(trade.entry_time, trade.exit_time);
  if (first === null || last === null || target >= first) {
    view.focusTrade(trade);
    return;
  }

  const symbol = currentSymbol;
  const interval = currentInterval;
  const start = target - CONTEXT_BARS * intervalSeconds(interval);
  const seq = ++focusSeq;
  try {
    const data = await fetchChart({ symbol, interval, limit: LIMIT, start });
    if (seq !== focusSeq || data.symbol !== symbol || data.interval !== interval) {
      return;
    }
    applyChart(data);
    backtestPanel.extendContext(data.bars.map((bar) => bar.time));
    const run = backtestPanel.lastRun;
    if (run !== null) {
      view.showStrategyTrades(run.trades);
    }
    if (view.hasBarTime(trade.entry_time)) {
      view.focusTrade(trade);
    } else {
      showError(
        `已加载 ${data.bars.length} 根 K 线仍无法覆盖该笔交易，` +
          "可能超出交易所可提供的历史",
      );
    }
  } catch (error) {
    if (seq !== focusSeq) {
      return;
    }
    showError(errorMessage(error));
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  void load();
});
intervalSelect.addEventListener("change", () => {
  void load();
});
patternSearch.addEventListener("input", () => {
  applyFilter();
});
railAnalysis.addEventListener("click", () => {
  toggleSidePanel("analysis");
});
railPatterns.addEventListener("click", () => {
  toggleSidePanel("patterns");
});
railBacktest.addEventListener("click", () => {
  toggleSidePanel("backtest");
});

restorePrefs();
void backtestPanel.init();
void load();
