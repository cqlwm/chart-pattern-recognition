/** 图表下方的策略结果抽屉：概览（表现/回撤 + 所有指标）、交易清单、路径与研究记录。 */

import {
  buildBenchmarkRows,
  buildDetailRows,
  buildDirectionBars,
  buildDistributionRows,
  buildExcursionRows,
  buildGrowthRows,
  buildMarginRows,
  buildPeriodicalRows,
  buildStreakRows,
  buildSummaryCards,
  buildTimePatternRows,
  formatDuration,
  granularityLabel,
  PERIOD_GRANULARITIES,
  signedUsd,
  type BarSpec,
  type MetricRow,
  type Tone,
} from "./backtestMetrics";
import {
  renderBenchmarkChart,
  renderDistributionChart,
  renderExcursionChart,
  renderGrowthChart,
  renderMainChart,
  renderMarginChart,
  renderPeriodChart,
  renderStreakChart,
  renderTimePatternChart,
} from "./backtestCharts";
import {
  buildReportJson,
  buildTradesCsv,
  exportFileName,
} from "./backtestExport";
import { copyText } from "./clipboard";
import { displayAlias, marketLabel } from "./instrument";
import { percent, signedPercent, signedR } from "./numberFormat";
import { PathPanel } from "./pathPanel";
import { formatTradeReport, segmentLabel } from "./tradeReport";
import { buildTradeRows } from "./tradeRows";
import type {
  BacktestMetrics,
  BacktestPeriodGranularity,
  BacktestResponse,
  BacktestTrade,
  TrialRow,
} from "./types";

type ResultsTab = "overview" | "trades" | "analysis" | "path" | "research";
type PerfView = "performance" | "drawdown";
type PerfUnit = "$" | "%";
type MetricTab = "detail" | "periodical" | "benchmark" | "margin" | "growth";
type AnalysisTab = "distribution" | "streaks" | "time_patterns" | "excursions";
type DistributionMode = "all" | "long" | "short";
type TimePatternKind = "hour" | "weekday" | "month";

const usdFormatter = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

function formatUsd(value: number): string {
  return `${usdFormatter.format(Math.round(value))}U`;
}

export interface StrategyResultTab {
  id: string;
  name: string;
  color: string;
  running: boolean;
  error: string | null;
  run: BacktestResponse | null;
}

export interface StrategyResultsOptions {
  root: HTMLElement;
  name: HTMLElement;
  windowLabel: HTMLElement;
  statusBadge: HTMLElement;
  tabsHost: HTMLElement;
  status: HTMLElement;
  tabOverview: HTMLButtonElement;
  tabTrades: HTMLButtonElement;
  tabAnalysis: HTMLButtonElement;
  tabPath: HTMLButtonElement;
  tabResearch: HTMLButtonElement;
  overviewPane: HTMLElement;
  tradesPane: HTMLElement;
  analysisPane: HTMLElement;
  pathPane: HTMLElement;
  researchPane: HTMLElement;
  researchWarning: HTMLElement;
  researchRunFacts: HTMLElement;
  researchLedgerFacts: HTMLElement;
  researchProgress: HTMLElement;
  researchProgressFill: HTMLElement;
  researchProgressLabel: HTMLElement;
  researchSpec: HTMLElement;
  researchCopy: HTMLButtonElement;
  researchHistoryBody: HTMLTableSectionElement;
  researchHistoryEmpty: HTMLElement;
  researchHistoryCount: HTMLElement;
  expandButton: HTMLButtonElement;
  viewPerformance: HTMLButtonElement;
  viewDrawdown: HTMLButtonElement;
  unitUsd: HTMLButtonElement;
  unitPct: HTMLButtonElement;
  legendStrategy: HTMLInputElement;
  legendBenchmark: HTMLInputElement;
  legendMargin: HTMLInputElement;
  summaryHost: HTMLElement;
  mainChartTitle: HTMLElement;
  mainChartNote: HTMLElement;
  mainChartHost: HTMLElement;
  metricTabDetail: HTMLButtonElement;
  metricTabPeriodical: HTMLButtonElement;
  metricTabBenchmark: HTMLButtonElement;
  metricTabMargin: HTMLButtonElement;
  metricTabGrowth: HTMLButtonElement;
  metricPanelHost: HTMLElement;
  tradesHost: HTMLTableSectionElement;
  tradesEmpty: HTMLElement;
  exportCsv: HTMLButtonElement;
  exportJson: HTMLButtonElement;
  note: HTMLElement;
  closeButton: HTMLButtonElement;
  onSelectStrategy: (id: string) => void;
  onSelectTrade: (trade: BacktestTrade) => void;
  onClose: () => void;
}

const COPY_TRADE_LABEL = "复制";
const COPY_FEEDBACK_MS = 1400;

export class StrategyResultsView {
  private readonly options: StrategyResultsOptions;
  private tab: ResultsTab = "overview";
  private perfView: PerfView = "performance";
  private perfUnit: PerfUnit = "$";
  private legendStrategy = true;
  private legendBenchmark = true;
  private legendMargin = true;
  private metricTab: MetricTab = "detail";
  private periodGranularity: BacktestPeriodGranularity = "daily";
  private analysisTab: AnalysisTab = "distribution";
  private distributionMode: DistributionMode = "all";
  private timeKind: TimePatternKind = "hour";
  private expanded = false;
  private activeTradeRow: HTMLTableRowElement | null = null;
  private currentRun: BacktestResponse | null = null;
  private trials: TrialRow[] = [];
  private trialsError: string | null = null;
  private readonly pathPanel: PathPanel;
  private readonly copyTimers = new WeakMap<HTMLButtonElement, number>();

  constructor(options: StrategyResultsOptions) {
    this.options = options;
    this.pathPanel = new PathPanel(options.pathPane);
    this.options.closeButton.addEventListener("click", () => {
      this.hide();
      this.options.onClose();
    });
    this.options.tabOverview.addEventListener("click", () => this.setTab("overview"));
    this.options.tabTrades.addEventListener("click", () => this.setTab("trades"));
    this.options.tabAnalysis.addEventListener("click", () => this.setTab("analysis"));
    this.options.tabPath.addEventListener("click", () => this.setTab("path"));
    this.options.tabResearch.addEventListener("click", () => this.setTab("research"));
    this.options.researchCopy.addEventListener("click", () => {
      void this.copySpec();
    });
    this.options.expandButton.addEventListener("click", () => this.toggleExpand());
    this.options.exportCsv.addEventListener("click", () => this.exportTradesCsv());
    this.options.exportJson.addEventListener("click", () => this.exportReportJson());
    this.options.analysisPane.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof Element)) {
        return;
      }
      const analysisButton = target.closest("button[data-analysis-tab]");
      if (analysisButton instanceof HTMLButtonElement) {
        const value = analysisButton.dataset.analysisTab;
        if (
          value === "distribution" ||
          value === "streaks" ||
          value === "time_patterns" ||
          value === "excursions"
        ) {
          this.analysisTab = value;
          this.renderAnalysisPanel();
        }
        return;
      }
      const modeButton = target.closest("button[data-distribution-mode]");
      if (modeButton instanceof HTMLButtonElement) {
        const value = modeButton.dataset.distributionMode;
        if (value === "all" || value === "long" || value === "short") {
          this.distributionMode = value;
          this.renderAnalysisPanel();
        }
        return;
      }
      const kindButton = target.closest("button[data-time-kind]");
      if (kindButton instanceof HTMLButtonElement) {
        const value = kindButton.dataset.timeKind;
        if (value === "hour" || value === "weekday" || value === "month") {
          this.timeKind = value;
          this.renderAnalysisPanel();
        }
      }
    });
    this.options.viewPerformance.addEventListener("click", () => {
      this.setPerfView("performance");
    });
    this.options.viewDrawdown.addEventListener("click", () => {
      this.setPerfView("drawdown");
    });
    this.options.unitUsd.addEventListener("click", () => this.setPerfUnit("$"));
    this.options.unitPct.addEventListener("click", () => this.setPerfUnit("%"));
    this.options.legendStrategy.addEventListener("change", () => {
      this.legendStrategy = this.options.legendStrategy.checked;
      this.refreshMainChart();
    });
    this.options.legendBenchmark.addEventListener("change", () => {
      this.legendBenchmark = this.options.legendBenchmark.checked;
      this.refreshMainChart();
    });
    this.options.legendMargin.addEventListener("change", () => {
      this.legendMargin = this.options.legendMargin.checked;
      this.refreshMainChart();
    });
    this.options.metricTabDetail.addEventListener("click", () => {
      this.setMetricTab("detail");
    });
    this.options.metricTabPeriodical.addEventListener("click", () => {
      this.setMetricTab("periodical");
    });
    this.options.metricTabBenchmark.addEventListener("click", () => {
      this.setMetricTab("benchmark");
    });
    this.options.metricTabMargin.addEventListener("click", () => {
      this.setMetricTab("margin");
    });
    this.options.metricTabGrowth.addEventListener("click", () => {
      this.setMetricTab("growth");
    });
    this.options.metricPanelHost.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof Element)) {
        return;
      }
      const button = target.closest("button[data-granularity]");
      if (!(button instanceof HTMLButtonElement)) {
        return;
      }
      const granularity = button.dataset.granularity;
      if (
        granularity === "daily" ||
        granularity === "weekly" ||
        granularity === "quarterly" ||
        granularity === "yearly"
      ) {
        this.periodGranularity = granularity;
        this.renderMetricPanel();
      }
    });
  }

  get expandedState(): boolean {
    return this.expanded;
  }

  showRunning(tab: StrategyResultTab): void {
    this.options.root.hidden = false;
    this.currentRun = null;
    this.options.name.textContent = tab.name;
    this.options.windowLabel.textContent = "运行中…";
    this.options.status.hidden = false;
    this.options.status.className = "results-status";
    this.options.status.textContent = "正在运行回测，结果返回后自动刷新";
    this.setStatusBadge(null, tab);
    this.clearMetrics();
    this.pathPanel.clear();
    this.clearResearch("回测运行中，完成后显示研究记录");
    this.options.root.classList.remove("expanded");
    this.expanded = false;
    this.setTab("overview");
  }

  showError(tab: StrategyResultTab, message: string): void {
    this.options.root.hidden = false;
    this.currentRun = null;
    this.options.name.textContent = tab.name;
    this.options.windowLabel.textContent = "回测失败";
    this.options.status.hidden = false;
    this.options.status.className = "results-status error";
    this.options.status.textContent = message;
    this.setStatusBadge(null, tab);
    this.clearMetrics();
    this.pathPanel.clear();
    this.clearResearch("回测失败，暂无研究记录");
    this.setTab("overview");
  }

  show(tab: StrategyResultTab, run: BacktestResponse): void {
    this.options.root.hidden = false;
    this.currentRun = run;
    this.options.name.textContent = tab.name;
    this.options.windowLabel.textContent =
      `${displayAlias(run)} · ${marketLabel(run.market)} · ${run.interval} · ` +
      `${run.window.stats_start} → ${run.window.stats_end} · ${run.metrics.n} 笔` +
      (run.open_positions.length > 0
        ? ` · 未平 ${run.open_positions.length}`
        : "");
    this.options.status.hidden = true;
    this.options.status.textContent = "";
    this.options.status.className = "results-status";
    this.setStatusBadge(run, tab);
    this.renderResearch(run);
    this.renderRun(run);
  }

  /** 多策略时由外部传入完整 tab 列表与当前选中项。 */
  setTabs(tabs: StrategyResultTab[], activeId: string | null): void {
    this.renderTabs(tabs, activeId);
  }

  /** 台账历史由外部注入；研究页签只按当前策略族过滤。 */
  setTrials(records: TrialRow[], error: string | null): void {
    this.trials = records;
    this.trialsError = error;
    if (this.currentRun !== null) {
      this.renderResearch(this.currentRun);
    }
  }

  hide(): void {
    this.options.root.hidden = true;
    this.options.root.classList.remove("expanded");
    this.expanded = false;
    this.currentRun = null;
    this.pathPanel.clear();
  }

  private renderTabs(tabs: StrategyResultTab[], activeId: string | null): void {
    if (tabs.length <= 1) {
      this.options.tabsHost.replaceChildren();
      return;
    }
    const nodes = tabs.map((tab) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "strategy-tab";
      if (tab.id === activeId) {
        button.classList.add("active");
      }
      if (tab.error !== null) {
        button.classList.add("has-error");
      }
      const dot = document.createElement("span");
      dot.className = "strategy-tab-dot";
      dot.style.background = tab.color;
      button.append(dot, document.createTextNode(tab.name));
      button.addEventListener("click", () => {
        this.options.onSelectStrategy(tab.id);
      });
      return button;
    });
    this.options.tabsHost.replaceChildren(...nodes);
  }

  private renderRun(run: BacktestResponse): void {
    const summaryRows: MetricRow[] = buildSummaryCards(run);
    if (run.account !== null && run.account !== undefined) {
      summaryRows.push({
        label: "账户资金",
        value: formatUsd(run.account.final),
        hint: `每笔 ${run.account.risk_pct}% 风险 · 最低 ${formatUsd(run.account.low)} · 最高 ${formatUsd(run.account.high)}`,
        tone: sign(run.account.total_return),
      });
    }
    this.options.summaryHost.replaceChildren(
      ...summaryRows.map((row) => kpi(row.label, row.value, row.hint, row.tone)),
    );

    this.options.note.textContent = [
      run.trades_truncated ? "交易清单只显示最近 2000 笔" : "",
      run.open_positions.length > 0
        ? "未平仓按最后一根收盘估值并扣除往返成本"
        : "",
      ...run.warnings,
    ]
      .filter((line) => line !== "")
      .join(" ｜ ");

    this.refreshMainChart();
    this.renderMetricPanel();
    this.renderAnalysis(run);
    this.renderTrades(run);
    this.pathPanel.render(run);
    this.setTab(this.tab);
  }

  private renderAnalysis(run: BacktestResponse): void {
    this.currentRun = run;
    this.renderAnalysisPanel();
  }

  private renderAnalysisPanel(): void {
    const run = this.currentRun;
    const host = this.options.analysisPane;
    if (run === null) {
      host.replaceChildren();
      return;
    }
    const wrap = document.createElement("div");
    wrap.className = "analysis-panel";

    const tabs = document.createElement("div");
    tabs.className = "seg-control analysis-tabs";
    tabs.setAttribute("role", "tablist");
    tabs.setAttribute("aria-label", "交易分析");
    const tabDefs: ReadonlyArray<readonly [AnalysisTab, string]> = [
      ["distribution", "分布"],
      ["streaks", "连续"],
      ["time_patterns", "时间形态"],
      ["excursions", "波动幅度"],
    ];
    for (const [value, label] of tabDefs) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = this.analysisTab === value ? "seg-btn active" : "seg-btn";
      button.setAttribute("role", "tab");
      button.setAttribute("aria-selected", String(this.analysisTab === value));
      button.dataset.analysisTab = value;
      button.textContent = label;
      tabs.append(button);
    }
    wrap.append(tabs);

    const body = document.createElement("div");
    body.className = "metric-panel-body";
    if (this.analysisTab === "distribution") {
      this.renderDistributionTab(run, body);
    } else if (this.analysisTab === "streaks") {
      this.renderStreaksTab(run, body);
    } else if (this.analysisTab === "time_patterns") {
      this.renderTimePatternsTab(run, body);
    } else {
      this.renderExcursionsTab(run, body);
    }
    wrap.append(body);
    host.replaceChildren(wrap);
  }

  private renderDistributionTab(run: BacktestResponse, host: HTMLElement): void {
    host.append(metricGrid(buildDistributionRows(run)));
    const modes: ReadonlyArray<readonly [DistributionMode, string]> = [
      ["all", "全部"],
      ["long", "做多"],
      ["short", "做空"],
    ];
    const modeSwitch = document.createElement("div");
    modeSwitch.className = "seg-control metric-granularity";
    modeSwitch.setAttribute("role", "group");
    modeSwitch.setAttribute("aria-label", "收益分配范围");
    for (const [value, label] of modes) {
      const button = document.createElement("button");
      button.type = "button";
      button.className =
        this.distributionMode === value ? "seg-btn active" : "seg-btn";
      button.dataset.distributionMode = value;
      button.textContent = label;
      modeSwitch.append(button);
    }
    const chart = document.createElement("div");
    chart.className = "results-chart";
    renderChartHost(
      chart,
      renderDistributionChart(run, this.distributionMode),
      "当前回测没有收益分布",
    );
    host.append(
      sectionCard("收益分配", "单笔净收益分布 · 全部 / 做多 / 做空", [
        modeSwitch,
        chart,
      ]),
    );
  }

  private renderStreaksTab(run: BacktestResponse, host: HTMLElement): void {
    host.append(metricGrid(buildStreakRows(run)));
    const chart = document.createElement("div");
    chart.className = "results-chart";
    renderChartHost(chart, renderStreakChart(run), "当前回测没有连续段");
    host.append(sectionCard("连胜和连败", "按平仓时间顺序 · 净收益为 0 中断", [chart]));

    const streaks = run.analytics.trade_analysis.streaks;
    const briefs = document.createElement("div");
    briefs.className = "overview-grid overview-grid-even metric-panel-grid";
    briefs.append(
      tradeBriefCard("涨幅榜", streaks.best_trades),
      tradeBriefCard("跌幅榜", streaks.worst_trades),
    );
    host.append(briefs);
  }

  private renderTimePatternsTab(run: BacktestResponse, host: HTMLElement): void {
    host.append(metricGrid(buildTimePatternRows(run)));
    const kinds: ReadonlyArray<readonly [TimePatternKind, string]> = [
      ["hour", "小时"],
      ["weekday", "日"],
      ["month", "个月"],
    ];
    const kindSwitch = document.createElement("div");
    kindSwitch.className = "seg-control metric-granularity";
    kindSwitch.setAttribute("role", "group");
    kindSwitch.setAttribute("aria-label", "时间形态粒度");
    for (const [value, label] of kinds) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = this.timeKind === value ? "seg-btn active" : "seg-btn";
      button.dataset.timeKind = value;
      button.textContent = label;
      kindSwitch.append(button);
    }
    const chart = document.createElement("div");
    chart.className = "results-chart";
    renderChartHost(
      chart,
      renderTimePatternChart(run, this.timeKind),
      "当前回测没有时间形态数据",
    );
    host.append(
      sectionCard("结果按时间排序", "按入场时间（UTC）分组 · 净损益", [
        kindSwitch,
        chart,
      ]),
    );
  }

  private renderExcursionsTab(run: BacktestResponse, host: HTMLElement): void {
    host.append(metricGrid(buildExcursionRows(run)));
    const chart = document.createElement("div");
    chart.className = "results-chart";
    renderChartHost(
      chart,
      renderExcursionChart(run),
      "当前回测没有波动幅度数据",
    );
    host.append(
      sectionCard(
        "交易波动",
        "净利润 / 净亏损 / 有利波动 / 不利波动 · 逐笔明细见「路径」页签",
        [chart],
      ),
    );
  }

  private exportTradesCsv(): void {
    const run = this.currentRun;
    if (run === null) {
      return;
    }
    downloadText(
      exportFileName(run, "trades"),
      `\uFEFF${buildTradesCsv(run)}`,
      "text/csv;charset=utf-8",
    );
  }

  private exportReportJson(): void {
    const run = this.currentRun;
    if (run === null) {
      return;
    }
    downloadText(
      exportFileName(run, "report"),
      buildReportJson(run),
      "application/json;charset=utf-8",
    );
  }

  private refreshMainChart(): void {
    const run = this.currentRun;
    if (run === null) {
      return;
    }
    const drawdown = this.perfView === "drawdown";
    const account = run.analytics.account;
    this.options.mainChartTitle.textContent = drawdown ? "回撤" : "表现";
    this.options.mainChartNote.textContent = drawdown
      ? `最大回撤 ${signedPercent(account.max_drawdown_pct)} · ${signedUsd(account.max_drawdown)}`
      : `${signedPercent(run.metrics.total_net)} · ${run.metrics.n} 笔`;
    const svg = renderMainChart(run, {
      view: this.perfView,
      unit: this.perfUnit,
      showStrategy: this.legendStrategy,
      showBenchmark: this.legendBenchmark,
      showMargin: this.legendMargin,
    });
    renderChartHost(
      this.options.mainChartHost,
      svg,
      drawdown ? "样本不足，暂无回撤曲线" : "没有可显示的曲线",
    );
  }

  private setPerfView(view: PerfView): void {
    this.perfView = view;
    syncPressed(this.options.viewPerformance, view === "performance");
    syncPressed(this.options.viewDrawdown, view === "drawdown");
    this.refreshMainChart();
  }

  private setPerfUnit(unit: PerfUnit): void {
    this.perfUnit = unit;
    syncPressed(this.options.unitUsd, unit === "$");
    syncPressed(this.options.unitPct, unit === "%");
    this.refreshMainChart();
  }

  private setMetricTab(tab: MetricTab): void {
    this.metricTab = tab;
    syncSelected(this.options.metricTabDetail, tab === "detail");
    syncSelected(this.options.metricTabPeriodical, tab === "periodical");
    syncSelected(this.options.metricTabBenchmark, tab === "benchmark");
    syncSelected(this.options.metricTabMargin, tab === "margin");
    syncSelected(this.options.metricTabGrowth, tab === "growth");
    this.renderMetricPanel();
  }

  private renderMetricPanel(): void {
    const run = this.currentRun;
    if (run === null) {
      this.options.metricPanelHost.replaceChildren();
      return;
    }
    const content = document.createElement("div");
    content.className = "metric-panel-body";
    if (this.metricTab === "detail") {
      this.renderDetailPanel(run, content);
    } else if (this.metricTab === "periodical") {
      this.renderPeriodicalPanel(run, content);
    } else if (this.metricTab === "benchmark") {
      this.renderBenchmarkPanel(run, content);
    } else if (this.metricTab === "margin") {
      this.renderMarginPanel(run, content);
    } else {
      this.renderGrowthPanel(run, content);
    }
    this.options.metricPanelHost.replaceChildren(content);
  }

  private renderDetailPanel(run: BacktestResponse, host: HTMLElement): void {
    const metrics = run.metrics;
    const cost = metrics.fee_cost + metrics.slippage_cost;
    // 引擎口径 net = gross - round_trip：净损益 + 全部成本 = 未扣成本的价格毛收益。
    const priceGross = metrics.total_net + cost;
    const perTradeCost = metrics.n > 0 ? cost / metrics.n : 0;

    host.append(metricGrid(buildDetailRows(run)));

    const directionBars = document.createElement("div");
    directionBars.className = "bar-list";
    renderBars(directionBars, buildDirectionBars(run));
    const directionNote = document.createElement("p");
    directionNote.className = "overview-note";
    directionNote.textContent =
      metrics.n > 0
        ? sumEquation(metrics.net_long, metrics.net_short, metrics.total_net)
        : "";
    host.append(
      sectionCard("利润和亏损", "按方向 · 两侧 / 多头 / 空头", [
        directionBars,
        directionNote,
      ]),
    );

    const waterfallHost = document.createElement("div");
    waterfallHost.className = "bar-list";
    const costNote = document.createElement("p");
    costNote.className = "overview-note";
    this.renderAttribution(metrics, priceGross, perTradeCost, waterfallHost, costNote);

    const outcomeHost = document.createElement("div");
    outcomeHost.className = "bar-list";
    const outcomeNote = document.createElement("p");
    outcomeNote.className = "overview-note";
    this.renderOutcome(metrics, outcomeHost, outcomeNote);

    const grid = document.createElement("div");
    grid.className = "overview-grid overview-grid-even metric-panel-grid";
    grid.append(
      sectionCard("盈亏归因", "价格毛收益 − 手续费 − 滑点 = 净损益", [
        waterfallHost,
        costNote,
      ]),
      sectionCard("胜负结构", "单笔净额 · 已扣成本", [outcomeHost, outcomeNote]),
    );
    host.append(grid);
  }

  private renderPeriodicalPanel(run: BacktestResponse, host: HTMLElement): void {
    host.append(metricGrid(buildPeriodicalRows(run)));
    host.append(this.granularitySwitch());
    const granularity = this.periodGranularity;
    const chart = document.createElement("div");
    chart.className = "results-chart";
    renderChartHost(
      chart,
      renderPeriodChart(run, granularity),
      `${granularityLabel(granularity)}暂无周期成交`,
    );
    host.append(
      sectionCard(
        "每日盈亏",
        `${granularityLabel(granularity)} · 已实现利润 / 已实现亏损 / 有利波动 / 不利波动`,
        [chart],
      ),
    );
  }

  private renderBenchmarkPanel(run: BacktestResponse, host: HTMLElement): void {
    host.append(metricGrid(buildBenchmarkRows(run, this.periodGranularity)));
    host.append(this.granularitySwitch());
    const granularity = this.periodGranularity;
    const chart = document.createElement("div");
    chart.className = "results-chart";
    renderChartHost(
      chart,
      renderBenchmarkChart(run, granularity),
      `${granularityLabel(granularity)}暂无基准周期`,
    );
    host.append(
      sectionCard(
        "策略 vs 基准",
        `${granularityLabel(granularity)} · 策略损益 / 买入和持有损益`,
        [chart],
      ),
    );
  }

  private renderMarginPanel(run: BacktestResponse, host: HTMLElement): void {
    host.append(metricGrid(buildMarginRows(run)));
    const chart = document.createElement("div");
    chart.className = "results-chart";
    renderChartHost(chart, renderMarginChart(run), "保证金利用率数据不足");
    host.append(sectionCard("保证金利用率", "已用保证金 ÷ 权益 · 阈值 100%", [chart]));
  }

  private renderGrowthPanel(run: BacktestResponse, host: HTMLElement): void {
    host.append(metricGrid(buildGrowthRows(run)));
    const chart = document.createElement("div");
    chart.className = "results-chart";
    renderChartHost(chart, renderGrowthChart(run), "没有增长或回撤分段");
    host.append(
      sectionCard("增长与衰退交替出现", "上涨 / 回撤分段幅度（相对初始资金）", [
        chart,
      ]),
    );
  }

  private granularitySwitch(): HTMLElement {
    const wrap = document.createElement("div");
    wrap.className = "seg-control metric-granularity";
    wrap.setAttribute("role", "group");
    wrap.setAttribute("aria-label", "统计粒度");
    for (const granularity of PERIOD_GRANULARITIES) {
      const button = document.createElement("button");
      button.type = "button";
      button.className =
        this.periodGranularity === granularity ? "seg-btn active" : "seg-btn";
      button.dataset.granularity = granularity;
      button.textContent = granularityLabel(granularity);
      wrap.append(button);
    }
    return wrap;
  }

  private renderAttribution(
    metrics: BacktestMetrics,
    priceGross: number,
    perTradeCost: number,
    waterfallHost: HTMLElement,
    costNote: HTMLElement,
  ): void {
    const n = metrics.n;
    const rows: BarSpec[] = [
      {
        label: "价格毛收益",
        hint: "未扣成本",
        value: priceGross,
        display: signedPercent(priceGross),
        fill: "gross",
        tone: sign(priceGross),
      },
      {
        label: "− 手续费",
        hint: n > 0 ? `往返 ${percent(metrics.fee_cost / n)}` : "—",
        value: -metrics.fee_cost,
        display: percent(metrics.fee_cost),
        fill: "cost",
        tone: "negative",
      },
      {
        label: "− 滑点",
        hint: n > 0 ? `往返 ${percent(metrics.slippage_cost / n)}` : "—",
        value: -metrics.slippage_cost,
        display: percent(metrics.slippage_cost),
        fill: "cost",
        tone: "negative",
      },
      {
        label: "= 净损益",
        hint:
          n > 0
            ? `每笔 ${signedPercent(metrics.mean_net)}${metrics.total_r === null ? "" : ` · 合计 ${signedR(metrics.total_r)}`}`
            : "—",
        value: metrics.total_net,
        display: signedPercent(metrics.total_net),
        fill: metrics.total_net >= 0 ? "positive" : "negative",
        tone: sign(metrics.total_net),
        total: true,
      },
    ];
    renderBars(waterfallHost, rows);

    if (n === 0) {
      costNote.textContent = "当前窗口没有成交，暂无成本归因。";
      return;
    }
    const totalCost = metrics.fee_cost + metrics.slippage_cost;
    const share = priceGross > 0 ? totalCost / priceGross : null;
    const shareText =
      share === null
        ? "毛收益为负，成本进一步扩大亏损"
        : share > 1
          ? `成本是毛收益的 ${share.toFixed(1)} 倍`
          : `吞噬毛收益的 ${(share * 100).toFixed(1)}%`;
    costNote.textContent = [
      `成本合计 ${percent(totalCost)}`,
      `每笔往返 ${percent(perTradeCost)}`,
      shareText,
    ].join(" · ");
  }

  private renderOutcome(
    metrics: BacktestMetrics,
    outcomeHost: HTMLElement,
    outcomeNote: HTMLElement,
  ): void {
    const rows: BarSpec[] = [
      {
        label: "盈利单净额",
        hint: `${metrics.wins} 笔 · 均 ${signedPercent(metrics.avg_win)}`,
        value: metrics.gross_profit,
        display: signedPercent(metrics.gross_profit),
        fill: "positive",
        tone: "positive",
      },
      {
        label: "亏损单净额",
        hint: `${metrics.losses} 笔 · 均 ${signedPercent(-metrics.avg_loss)}`,
        value: -metrics.gross_loss,
        display: signedPercent(-metrics.gross_loss),
        fill: "negative",
        tone: "negative",
      },
    ];
    renderBars(outcomeHost, rows);
    outcomeNote.textContent =
      metrics.n > 0
        ? [
            `净额相抵 ${signedPercent(metrics.gross_profit)} − ${percent(metrics.gross_loss)} = ${signedPercent(metrics.total_net)}`,
            `单笔最大 ${signedPercent(metrics.largest_win)} / ${signedPercent(metrics.largest_loss)}`,
            `均持仓 ${metrics.avg_bars.toFixed(0)} 根`,
          ].join(" · ")
        : "";
  }

  private renderTrades(run: BacktestResponse): void {
    this.activeTradeRow = null;
    const rows = buildTradeRows(run);
    if (rows.length === 0) {
      this.options.tradesHost.replaceChildren();
      this.options.tradesEmpty.hidden = false;
      return;
    }
    this.options.tradesEmpty.hidden = true;

    const nodes = rows
      .reverse()
      .map(({ trade, number }) => {
        const row = document.createElement("tr");
        const isOpen = trade.exit_kind === "open";
        const isPseudo = isOpen && trade.number > run.metrics.n;
        const net = isOpen ? `浮 ${percent(trade.net)}` : percent(trade.net);
        const pnl = isPseudo ? "—" : signedUsd(trade.pnl_u);
        const cumulative = isPseudo ? "—" : signedPercent(trade.cumulative_net);
        const cells: Array<[string, string]> = [
          [String(number), ""],
          [trade.direction > 0 ? "做多" : "做空", ""],
          [formatTime(trade.entry_time), ""],
          [formatPrice(trade.entry), "num"],
          [isOpen ? "未平仓" : formatTime(trade.exit_time), ""],
          [isOpen ? "—" : formatPrice(trade.exit), "num"],
          [net, "num trade-net"],
          [pnl, "num trade-pnl"],
          [cumulative, "num trade-cumulative"],
          [percent(trade.mfe), "num"],
          [percent(trade.mae), "num"],
          [formatDuration(trade.duration_seconds), ""],
        ];
        cells.forEach(([text, className], cellIndex) => {
          const cell = document.createElement("td");
          cell.textContent = text;
          if (cellIndex === 1) {
            cell.className = `trade-direction ${trade.direction > 0 ? "long" : "short"}`;
          } else if (cellIndex === 6) {
            cell.className = `${className} ${trade.net >= 0 ? "positive" : "negative"}`;
          } else if (cellIndex === 7 && !isPseudo) {
            cell.className = `${className} ${trade.pnl_u >= 0 ? "positive" : "negative"}`;
          } else if (cellIndex === 8 && !isPseudo) {
            cell.className = `${className} ${trade.cumulative_net >= 0 ? "positive" : "negative"}`;
          } else if (className !== "") {
            cell.className = className;
          }
          row.append(cell);
        });

        const copyCell = document.createElement("td");
        copyCell.className = "trade-copy-cell";
        const copyButton = document.createElement("button");
        copyButton.type = "button";
        copyButton.className = "trade-copy-btn";
        copyButton.textContent = COPY_TRADE_LABEL;
        copyButton.title = "复制这笔交易的完整信息";
        copyButton.setAttribute("aria-label", `复制第 ${number} 笔交易的完整信息`);
        copyButton.addEventListener("click", (event) => {
          event.stopPropagation();
          void this.copyTrade(run, trade, number, copyButton);
        });
        copyCell.append(copyButton);
        row.append(copyCell);

        row.addEventListener("click", () => {
          this.activeTradeRow?.classList.remove("active");
          row.classList.add("active");
          this.activeTradeRow = row;
          this.options.onSelectTrade(trade);
        });
        return row;
      });

    this.options.tradesHost.replaceChildren(...nodes);
  }

  private setTab(tab: ResultsTab): void {
    this.tab = tab;
    const overview = tab === "overview";
    const trades = tab === "trades";
    const analysis = tab === "analysis";
    const path = tab === "path";
    const research = tab === "research";
    this.options.overviewPane.hidden = !overview;
    this.options.tradesPane.hidden = !trades;
    this.options.analysisPane.hidden = !analysis;
    this.options.pathPane.hidden = !path;
    this.options.researchPane.hidden = !research;
    this.options.tabOverview.classList.toggle("active", overview);
    this.options.tabTrades.classList.toggle("active", trades);
    this.options.tabAnalysis.classList.toggle("active", analysis);
    this.options.tabPath.classList.toggle("active", path);
    this.options.tabResearch.classList.toggle("active", research);
    this.options.tabOverview.setAttribute("aria-selected", String(overview));
    this.options.tabTrades.setAttribute("aria-selected", String(trades));
    this.options.tabAnalysis.setAttribute("aria-selected", String(analysis));
    this.options.tabPath.setAttribute("aria-selected", String(path));
    this.options.tabResearch.setAttribute("aria-selected", String(research));
  }

  private setStatusBadge(
    run: BacktestResponse | null,
    tab: StrategyResultTab | null = null,
  ): void {
    const badge = this.options.statusBadge;
    if (run === null) {
      if (tab?.error !== null && tab?.error !== undefined) {
        badge.hidden = false;
        badge.className = "research-badge error";
        badge.textContent = "回测失败";
        return;
      }
      if (tab?.running === true) {
        badge.hidden = false;
        badge.className = "research-badge running";
        badge.textContent = "运行中";
        return;
      }
      badge.hidden = true;
      return;
    }

    badge.hidden = false;
    if (run.ledger.recorded) {
      badge.className = "research-badge recorded";
      badge.textContent = "已记录";
    } else if (run.ledger.holdout_consumed) {
      badge.className = "research-badge consumed";
      badge.textContent = "Holdout 已消费";
    } else if (run.ledger.attempts >= run.ledger.budget) {
      badge.className = "research-badge exhausted";
      badge.textContent = "预算用尽";
    } else {
      badge.className = "research-badge exploratory";
      badge.textContent = "探索回测";
    }
  }

  private renderResearch(run: BacktestResponse): void {
    const ledger = run.ledger;
    this.options.researchRunFacts.replaceChildren();
    addResearchFact(this.options.researchRunFacts, "口径", segmentLabel(run.segment));
    addResearchFact(
      this.options.researchRunFacts,
      "标的 / 周期",
      `${displayAlias(run)} · ${marketLabel(run.market)} · ${run.interval}`,
    );
    addResearchFact(
      this.options.researchRunFacts,
      "统计窗口",
      `${run.window.stats_start} → ${run.window.stats_end} · ${run.window.bars} 根`,
    );
    addResearchFact(
      this.options.researchRunFacts,
      "参数",
      formatParams(run.params),
    );

    this.options.researchSpec.textContent = ledger.spec_hash.slice(0, 8);
    this.options.researchSpec.title = ledger.spec_hash;

    this.options.researchLedgerFacts.replaceChildren();
    addResearchFact(this.options.researchLedgerFacts, "策略族", ledger.family);
    addResearchFact(
      this.options.researchLedgerFacts,
      "Holdout 尝试",
      `${ledger.attempts} / ${ledger.budget}`,
    );
    addResearchFact(
      this.options.researchLedgerFacts,
      "Holdout 状态",
      ledger.recorded
        ? "已消费（本次已记录）"
        : ledger.holdout_consumed
          ? "已消费"
          : "未消费",
    );
    addResearchFact(
      this.options.researchLedgerFacts,
      "本次记录",
      ledger.trial_id ?? "—",
    );

    const ratio = ledger.budget > 0 ? ledger.attempts / ledger.budget : 0;
    this.options.researchProgress.hidden = ledger.budget <= 0;
    this.options.researchProgressFill.style.width = `${Math.min(100, ratio * 100).toFixed(1)}%`;
    this.options.researchProgressLabel.textContent = `${ledger.attempts} / ${ledger.budget}`;

    this.renderResearchWarning(run);
    this.renderResearchHistory(run);
  }

  private renderResearchWarning(run: BacktestResponse): void {
    const ledger = run.ledger;
    let message: string | null = null;
    let tone = "warning";

    if (run.segment === "full") {
      message =
        "full 区间包含 Holdout，结果仅用于观察，不计入正式研究记录。要形成证据，请把统计口径改为 Holdout 并运行一次。";
    } else if (run.segment === "train") {
      message =
        "train 区间不含 Holdout，适合调参；要形成证据，请用 Holdout 运行一次。";
      tone = "info";
    } else if (ledger.recorded) {
      message = "本次 Holdout 已写入研究记录；同一规格不能重复运行。";
      tone = "success";
    } else if (ledger.holdout_consumed) {
      message = "该规格的 Holdout 已被消费，不能再次运行。";
    } else if (ledger.attempts >= ledger.budget) {
      message = "本族 Holdout 尝试预算已用尽，需要换族或扩大语料。";
      tone = "error";
    }

    if (message === null) {
      this.options.researchWarning.hidden = true;
      this.options.researchWarning.textContent = "";
      return;
    }
    this.options.researchWarning.hidden = false;
    this.options.researchWarning.className = `research-warning ${tone}`;
    this.options.researchWarning.textContent = message;
  }

  private renderResearchHistory(run: BacktestResponse): void {
    const ledger = run.ledger;
    this.options.researchHistoryBody.replaceChildren();

    if (this.trialsError !== null) {
      this.options.researchHistoryCount.textContent = "—";
      this.options.researchHistoryEmpty.hidden = false;
      this.options.researchHistoryEmpty.textContent =
        `研究记录加载失败：${this.trialsError}`;
      return;
    }

    const records = this.trials
      .filter((record) => record.family === ledger.family)
      .sort((left, right) => right.recorded_at.localeCompare(left.recorded_at));

    this.options.researchHistoryCount.textContent = `${records.length} 条`;
    if (records.length === 0) {
      this.options.researchHistoryEmpty.hidden = false;
      this.options.researchHistoryEmpty.textContent = "本族还没有正式 Holdout 记录";
      return;
    }

    this.options.researchHistoryEmpty.hidden = true;
    const rows = records.map((record) => {
      const row = document.createElement("tr");
      if (record.trial_id === ledger.trial_id) {
        row.classList.add("is-current");
      }
      const cells: Array<[string, string]> = [
        [formatShortTime(record.recorded_at), ""],
        [record.spec_hash.slice(0, 8), "mono"],
        [`${record.data_start} → ${record.data_end}`, "mono"],
        [String(record.n), "num"],
        [formatMetric(record.mean), "num"],
        [`[${formatMetric(record.ci_low)}, ${formatMetric(record.ci_high)}]`, "num"],
        [record.tier, "research-tier"],
        [formatTrialScope(record.note), "mono"],
      ];
      for (const [text, className] of cells) {
        const cell = document.createElement("td");
        cell.textContent = text;
        if (className !== "") {
          cell.className = className;
        }
        row.append(cell);
      }
      return row;
    });
    this.options.researchHistoryBody.replaceChildren(...rows);
  }

  private clearResearch(message: string): void {
    this.options.researchRunFacts.replaceChildren();
    this.options.researchLedgerFacts.replaceChildren();
    this.options.researchProgress.hidden = true;
    this.options.researchProgressFill.style.width = "0%";
    this.options.researchProgressLabel.textContent = "";
    this.options.researchWarning.hidden = true;
    this.options.researchWarning.textContent = "";
    this.options.researchSpec.textContent = "—";
    this.options.researchSpec.title = "";
    this.options.researchHistoryBody.replaceChildren();
    this.options.researchHistoryCount.textContent = "";
    this.options.researchHistoryEmpty.hidden = false;
    this.options.researchHistoryEmpty.textContent = message;
  }

  private async copyTrade(
    run: BacktestResponse,
    trade: BacktestTrade,
    number: number,
    button: HTMLButtonElement,
  ): Promise<void> {
    const pending = this.copyTimers.get(button);
    if (pending !== undefined) {
      window.clearTimeout(pending);
    }
    button.disabled = true;
    button.classList.remove("copied");
    try {
      await copyText(formatTradeReport(run, trade, number));
      button.textContent = "已复制";
      button.classList.add("copied");
    } catch {
      button.textContent = "复制失败";
    } finally {
      button.disabled = false;
      const timer = window.setTimeout(() => {
        button.textContent = COPY_TRADE_LABEL;
        button.classList.remove("copied");
        this.copyTimers.delete(button);
      }, COPY_FEEDBACK_MS);
      this.copyTimers.set(button, timer);
    }
  }

  private async copySpec(): Promise<void> {
    const run = this.currentRun;
    if (run === null) {
      return;
    }
    const button = this.options.researchCopy;
    const original = button.textContent;
    try {
      await navigator.clipboard.writeText(run.ledger.spec_hash);
      button.textContent = "已复制";
    } catch {
      button.textContent = "复制失败";
    }
    window.setTimeout(() => {
      button.textContent = original;
    }, 1400);
  }

  private toggleExpand(): void {
    this.expanded = !this.expanded;
    this.options.root.classList.toggle("expanded", this.expanded);
    this.options.expandButton.setAttribute("aria-pressed", String(this.expanded));
  }

  private clearMetrics(): void {
    this.options.summaryHost.replaceChildren();
    this.options.mainChartTitle.textContent = "表现";
    this.options.mainChartNote.textContent = "";
    this.options.mainChartHost.replaceChildren();
    this.options.metricPanelHost.replaceChildren();
    this.options.analysisPane.replaceChildren();
    this.options.tradesHost.replaceChildren();
    this.options.tradesEmpty.hidden = true;
    this.options.note.textContent = "";
  }
}

function tradeBriefCard(
  title: string,
  items: readonly { number: number; entry_time: number; direction: number; net: number; pnl_u: number }[],
): HTMLElement {
  const list = document.createElement("ul");
  list.className = "trade-brief-list";
  if (items.length === 0) {
    const empty = document.createElement("li");
    empty.className = "trade-brief-empty";
    empty.textContent = "暂无成交";
    list.append(empty);
  } else {
    for (const item of items) {
      const row = document.createElement("li");
      row.className = "trade-brief-row";
      const number = document.createElement("span");
      number.className = "trade-brief-number";
      number.textContent = `#${item.number}`;
      const direction = document.createElement("span");
      direction.className =
        item.direction > 0 ? "trade-brief-long" : "trade-brief-short";
      direction.textContent = item.direction > 0 ? "做多" : "做空";
      const time = document.createElement("span");
      time.className = "trade-brief-time";
      time.textContent = formatTime(item.entry_time);
      const net = document.createElement("span");
      net.className = `trade-brief-net ${item.net >= 0 ? "positive" : "negative"}`;
      net.textContent = signedPercent(item.net);
      const pnl = document.createElement("span");
      pnl.className = "trade-brief-pnl";
      pnl.textContent = signedUsd(item.pnl_u);
      row.append(number, direction, time, net, pnl);
      list.append(row);
    }
  }
  return sectionCard(title, "按净收益排序", [list]);
}

function downloadText(filename: string, text: string, mime: string): void {
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.style.display = "none";
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

function syncPressed(button: HTMLButtonElement, active: boolean): void {
  button.classList.toggle("active", active);
  button.setAttribute("aria-pressed", String(active));
}

function syncSelected(button: HTMLButtonElement, active: boolean): void {
  button.classList.toggle("active", active);
  button.setAttribute("aria-selected", String(active));
}

function metricGrid(rows: MetricRow[]): HTMLElement {
  const grid = document.createElement("div");
  grid.className = "metric-grid";
  grid.append(...rows.map((row) => kpi(row.label, row.value, row.hint, row.tone)));
  return grid;
}

function sectionCard(
  title: string,
  hint: string,
  body: HTMLElement[],
): HTMLElement {
  const card = document.createElement("section");
  card.className = "overview-card";
  const head = document.createElement("header");
  head.className = "overview-card-head";
  const heading = document.createElement("h3");
  heading.textContent = title;
  const note = document.createElement("span");
  note.textContent = hint;
  head.append(heading, note);
  card.append(head, ...body);
  return card;
}

function renderChartHost(
  host: HTMLElement,
  svg: string | null,
  emptyText: string,
): void {
  host.replaceChildren();
  if (svg === null) {
    const empty = document.createElement("div");
    empty.className = "results-equity-empty";
    empty.textContent = emptyText;
    host.append(empty);
    return;
  }
  host.innerHTML = svg;
}

function kpi(label: string, value: string, hint: string, tone: Tone): HTMLElement {
  const wrapper = document.createElement("div");
  if (tone !== null) {
    wrapper.className = tone;
  }
  const term = document.createElement("span");
  term.className = "kpi-label";
  term.textContent = label;
  const detail = document.createElement("strong");
  detail.className = "kpi-value";
  detail.textContent = value;
  const note = document.createElement("p");
  note.className = "kpi-hint";
  note.textContent = hint;
  wrapper.append(term, detail, note);
  return wrapper;
}

function renderBars(host: HTMLElement, rows: BarSpec[]): void {
  const scale = Math.max(...rows.map((row) => Math.abs(row.value)), 1e-9);
  host.replaceChildren(...rows.map((row) => barRow(row, scale)));
}

function barRow(spec: BarSpec, scale: number): HTMLElement {
  const row = document.createElement("div");
  row.className = spec.total === true ? "bar-row is-total" : "bar-row";

  const label = document.createElement("div");
  label.className = "bar-label";
  const name = document.createElement("strong");
  name.textContent = spec.label;
  const hint = document.createElement("small");
  hint.textContent = spec.hint;
  label.append(name, hint);

  const track = document.createElement("div");
  track.className = "bar-track";
  const fill = document.createElement("span");
  const width = Math.min(50, Math.max(0.8, (Math.abs(spec.value) / scale) * 50));
  fill.className = `bar-fill ${spec.fill}`;
  fill.style.width = `${width.toFixed(2)}%`;
  fill.style.left =
    spec.value >= 0 ? "50%" : `${(50 - width).toFixed(2)}%`;
  track.append(fill);

  const value = document.createElement("span");
  value.className = "bar-value";
  if (spec.fill === "cost") {
    value.classList.add("cost");
  } else if (spec.tone !== null) {
    value.classList.add(spec.tone);
  }
  value.textContent = spec.display;

  row.append(label, track, value);
  return row;
}

function addResearchFact(host: HTMLElement, label: string, value: string): void {
  const term = document.createElement("dt");
  term.textContent = label;
  const detail = document.createElement("dd");
  detail.textContent = value;
  host.append(term, detail);
}

function formatParams(params: Record<string, number>): string {
  const entries = Object.entries(params).sort(([left], [right]) =>
    left.localeCompare(right),
  );
  if (entries.length === 0) {
    return "默认参数";
  }
  return entries
    .map(([name, value]) => `${name} ${Number.isInteger(value) ? value : value.toFixed(2)}`)
    .join(" · ");
}

function formatShortTime(value: string): string {
  return value.replace("T", " ").slice(0, 16);
}

function formatTrialScope(note: string | null): string {
  if (note === null) {
    return "—";
  }
  const parts = note.split("/");
  if (parts.length >= 3 && parts[0] === "holdout") {
    return `${parts[1]} · ${parts[2]}`;
  }
  return note;
}

function formatMetric(value: number): string {
  return value.toFixed(3);
}

function sumEquation(left: number, right: number, total: number): string {
  const operator = right >= 0 ? "+" : "-";
  return `${signedPercent(left)} ${operator} ${percent(Math.abs(right))} = ${signedPercent(total)}`;
}

function formatPrice(value: number): string {
  if (value >= 1000) {
    return value.toFixed(2);
  }
  return value.toFixed(4).replace(/0+$/, "").replace(/\.$/, "");
}

function formatTime(seconds: number): string {
  const date = new Date(seconds * 1000);
  const pad = (part: number): string => String(part).padStart(2, "0");
  return `${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}`;
}

function sign(value: number): Tone {
  if (value > 0) return "positive";
  if (value < 0) return "negative";
  return null;
}
